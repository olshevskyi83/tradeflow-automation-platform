"""Structured header and line-item extraction from page text and spreadsheets."""

import re
import statistics
from dataclasses import dataclass, field

from backend.app.documents.normalization import (
    NormalizationError,
    normalize_currency,
    normalize_date,
    normalize_decimal,
    normalize_hs_code,
    normalize_sku,
    normalize_text,
    normalize_uom,
)
from backend.app.documents.profiles import ParserProfile
from backend.app.documents.spreadsheet import SpreadsheetOutcome
from backend.app.documents.text import PageText

MULTI_SPACE = re.compile(r"\s{2,}|\t")
SEPARATORS = " :#=.-–—\t"
NUMERIC = re.compile(r"^-?[\d.,]+$")
DATE_FIELDS = {"document_date"}
CURRENCY_FIELDS = {"currency"}
DECIMAL_FIELDS = {
    "subtotal",
    "freight_charges",
    "insurance_charges",
    "discount",
    "other_charges",
    "total_amount",
    "total_packages",
    "total_gross_weight",
    "total_net_weight",
}
LINE_DECIMALS = {
    "quantity",
    "unit_price",
    "line_amount",
    "package_quantity",
    "gross_weight",
    "net_weight",
}
HEADER_TO_LINE = {
    "currency": "currency_code",
    "country_of_origin": "country_of_origin",
}
STOP_WORDS = {
    "subtotal",
    "sub total",
    "net amount",
    "total",
    "grand total",
    "balance due",
    "total amount",
    "freight",
    "insurance",
    "discount",
    "other charges",
    "additional charges",
    "gesamtbetrag",
    "summe",
    "zwischensumme",
    "total packages",
    "total gross weight",
    "total net weight",
    "synthetic demonstration",
    "notes",
    "terms",
}


@dataclass
class Value:
    field_name: str
    raw: str
    value: str | None
    page: int
    bbox: dict | None = None
    confidence: float | None = None


@dataclass
class LineItem:
    line_number: int
    values: dict[str, str | None]
    raw: dict[str, str]
    page: int
    bbox: dict | None = None


@dataclass
class StructuredResult:
    header: dict[str, Value] = field(default_factory=dict)
    lines: list[LineItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    text: str = ""


@dataclass
class Line:
    page: int
    y: float
    cells: list[str]
    xs: list[float]
    text: str


def build_lines(pages: list[PageText]) -> list[Line]:
    """Group positioned blocks into visual lines and cluster cells by horizontal gaps."""
    lines: list[Line] = []
    for page in pages:
        if not page.blocks:
            for raw in (page.text or "").splitlines():
                stripped = raw.strip()
                if stripped:
                    cells = [cell for cell in MULTI_SPACE.split(stripped) if cell]
                    lines.append(
                        Line(
                            page=page.page_number,
                            y=0.0,
                            cells=cells or [stripped],
                            xs=[float(index) for index in range(len(cells) or 1)],
                            text=stripped,
                        )
                    )
            continue
        ordered = sorted(page.blocks, key=lambda block: (round(block.y, 1), block.x))
        current: list = []
        current_y: float | None = None
        tolerance = max(4.0, (page.height or 1000) * 0.008)
        for block in ordered:
            if current and current_y is not None and abs(block.y - current_y) <= tolerance:
                current.append(block)
                continue
            if current:
                lines.append(_cluster(page.page_number, current, page.width))
            current = [block]
            current_y = block.y
        if current:
            lines.append(_cluster(page.page_number, current, page.width))
    return lines


def _cluster(page_number: int, blocks: list, page_width: float | None) -> Line:
    blocks = sorted(blocks, key=lambda block: block.x)
    heights = [block.height for block in blocks if block.height]
    median_height = statistics.median(heights) if heights else 0.0
    gaps = [
        later.x - (earlier.x + max(earlier.width, 1.0))
        for earlier, later in zip(blocks, blocks[1:], strict=False)
    ]
    positive_gaps = [gap for gap in gaps if gap > 0]
    if len(positive_gaps) >= 2 and median_height:
        gap_limit = max(2.0, min(1.1 * statistics.median(positive_gaps), 0.5 * median_height))
    elif median_height:
        gap_limit = max(2.0, 0.4 * median_height)
    else:
        gap_limit = max(3.0, (page_width or 600) * 0.006)
    cells: list[str] = []
    xs: list[float] = []
    last_right: float | None = None
    for block in blocks:
        right = block.x + max(block.width, 1.0)
        if last_right is not None and cells and block.x - last_right <= gap_limit:
            cells[-1] = f"{cells[-1]} {block.text}"
        else:
            cells.append(block.text)
            xs.append(block.x)
        last_right = right
    return Line(
        page=page_number,
        y=blocks[0].y,
        cells=cells,
        xs=xs,
        text="  ".join(cells),
    )


def _normalize_field(field_name: str, raw: str) -> str | None:
    try:
        if field_name in DATE_FIELDS:
            value = normalize_date(raw)
            return value.isoformat() if value else None
        if field_name in CURRENCY_FIELDS:
            return normalize_currency(raw)
        if field_name in DECIMAL_FIELDS:
            value = normalize_decimal(raw)
            return format(value, "f") if value is not None else None
        if field_name == "country_of_origin":
            text = normalize_text(raw, 40)
            if not text:
                return None
            upper = text.upper()
            if len(upper) == 2 and upper.isalpha():
                return upper
            known = {
                "CHINA": "CN",
                "GERMANY": "DE",
                "HONG KONG": "HK",
                "USA": "US",
                "UNITED STATES": "US",
                "VIETNAM": "VN",
                "INDIA": "IN",
                "TURKEY": "TR",
            }
            return known.get(upper, upper[:2])
        if field_name in {"total_packages", "total_gross_weight", "total_net_weight"}:
            value = normalize_decimal(raw)
            return format(value, "f") if value is not None else None
        return normalize_text(raw, 500)
    except NormalizationError:
        return None


def _alias_hits(text: str, aliases: tuple[str, ...]) -> tuple[str, int] | None:
    """Return the longest alias present as a whole phrase, with its start index."""
    lowered = text.lower()
    best: tuple[str, int] | None = None
    for alias in sorted(aliases, key=len, reverse=True):
        pattern = re.compile(r"(?<![a-z0-9])" + re.escape(alias.lower()) + r"(?![a-z0-9])")
        match = pattern.search(lowered)
        if match and (best is None or len(alias) > len(best[0])):
            best = (alias, match.start())
            break
    return best


def _cell_is_label(cell: str, profile: ParserProfile) -> bool:
    """True when the whole cell is a known field label (value stored in the next cell)."""
    lowered = " ".join(cell.lower().strip(" -–—.:#=").split())
    if not lowered:
        return False
    for aliases in profile.aliases.values():
        if any(lowered == alias for alias in aliases):
            return True
    return False


def _split_pairs(line: Line, profile: ParserProfile) -> list[tuple[str, str]]:
    """Pair labels with values, supporting inline and separate-cell layouts."""
    pairs: list[tuple[str, str]] = []
    cells = line.cells
    index = 0
    while index < len(cells):
        segment = cells[index].strip()
        if not segment:
            index += 1
            continue
        trailing = re.search(r"[:#=]\s*$", segment)
        if trailing and index + 1 < len(cells):
            label = segment[: trailing.start()].strip(" -–—.")
            value = cells[index + 1].strip()
            if label and value:
                pairs.append((label, value))
                index += 2
                continue
        inline = re.search(r"[:;#=]\s*", segment)
        if inline:
            label = segment[: inline.start()].strip(" -–—.")
            value = segment[inline.end() :].strip()
            if label and value:
                pairs.append((label, value))
                index += 1
                continue
            if label and index + 1 < len(cells):
                pairs.append((label, cells[index + 1].strip()))
                index += 2
                continue
        if index + 1 < len(cells) and _cell_is_label(segment, profile):
            pairs.append((segment.strip(" -–—."), cells[index + 1].strip()))
            index += 2
            continue
        parts = MULTI_SPACE.split(segment, maxsplit=1)
        if len(parts) == 2 and parts[1].strip():
            pairs.append((parts[0].strip(" -–—."), parts[1].strip()))
        index += 1
    return pairs


def extract_header(lines: list[Line], profile: ParserProfile) -> dict[str, Value]:
    header: dict[str, Value] = {}
    for line in lines:
        pairs = _split_pairs(line, profile) or [(line.text, "")]
        for label, value in pairs:
            for field_name, aliases in profile.aliases.items():
                if field_name in header:
                    continue
                hit = _alias_hits(label, aliases)
                if not hit:
                    continue
                raw = value or ""
                if not raw:
                    remainder = label[hit[1] + len(hit[0]) :].strip(SEPARATORS)
                    raw = remainder
                if not raw:
                    continue
                normalized = _normalize_field(field_name, raw)
                header[field_name] = Value(
                    field_name=field_name,
                    raw=raw,
                    value=normalized,
                    page=line.page,
                    bbox={"x": line.xs[0] if line.xs else 0.0, "y": line.y},
                )
                break
    return header


def _match_columns(line: Line, profile: ParserProfile) -> dict[str, float]:
    columns: dict[str, float] = {}
    for index, cell in enumerate(line.cells):
        lowered = cell.strip().lower()
        if not lowered:
            continue
        position = line.xs[index] if index < len(line.xs) else float(index)
        exact = [
            field_name
            for field_name, aliases in profile.column_aliases.items()
            if field_name not in columns and lowered in aliases
        ]
        if exact:
            columns[exact[0]] = position
            continue
        best_field = None
        best_length = 0
        for field_name, aliases in profile.column_aliases.items():
            if field_name in columns:
                continue
            for alias in aliases:
                if lowered.startswith(alias) and len(alias) > best_length:
                    best_field = field_name
                    best_length = len(alias)
        if best_field:
            columns[best_field] = position
    return columns


def extract_line_items(
    lines: list[Line], profile: ParserProfile, document_type: str
) -> list[LineItem]:
    header_index = -1
    columns: dict[str, float] = {}
    best_count = 0
    for index, line in enumerate(lines):
        candidate = _match_columns(line, profile)
        if len(candidate) > best_count:
            best_count = len(candidate)
            header_index = index
            columns = candidate
    if header_index < 0 or best_count < 3:
        return []
    ordered_columns = sorted(columns.items(), key=lambda item: item[1])
    items: list[LineItem] = []
    for line in lines[header_index + 1 :]:
        lowered = line.text.strip().lower()
        if not lowered:
            continue
        if any(lowered.startswith(stop) for stop in STOP_WORDS):
            break
        if any(marker in lowered for marker in ("packing list", "commercial invoice")):
            continue
        if len(line.cells) == 1 and ":" in line.cells[0]:
            break
        cells = _assign_cells(line, ordered_columns)
        if not cells:
            _append_continuation(items, line.text)
            continue
        values, raw = _cell_values(cells)
        if not any(values.get(key) for key in ("quantity", "line_amount", "unit_price")):
            _append_continuation(items, line.text)
            continue
        if items and not any(
            values.get(key) for key in ("supplier_sku", "internal_sku", "description")
        ):
            previous = items[-1]
            for key, value in values.items():
                if value is not None and previous.values.get(key) in (None, ""):
                    previous.values[key] = value
                    previous.raw[key] = raw.get(key, "")
            continue
        items.append(
            LineItem(
                line_number=len(items) + 1,
                values=values,
                raw=raw,
                page=line.page,
                bbox={"x": line.xs[0] if line.xs else 0.0, "y": line.y},
            )
        )
    return items


def _append_continuation(items: list[LineItem], text: str) -> None:
    stripped = text.strip()
    if not items or not stripped or NUMERIC.match(stripped) or len(stripped) <= 3:
        return
    items[-1].values["description"] = (
        f"{items[-1].values.get('description') or ''} {stripped}".strip()
    )
    items[-1].raw["description"] = f"{items[-1].raw.get('description') or ''} {stripped}".strip()


def _cell_values(cells: dict[str, str]) -> tuple[dict[str, str | None], dict[str, str]]:
    values: dict[str, str | None] = {}
    raw: dict[str, str] = {}
    for field_name, cell in cells.items():
        cleaned = cell.strip()
        if not cleaned:
            continue
        raw[field_name] = cleaned
        if field_name in LINE_DECIMALS:
            try:
                value = normalize_decimal(cleaned)
                values[field_name] = format(value, "f") if value is not None else None
            except NormalizationError:
                values[field_name] = None
        elif field_name == "hs_code":
            values[field_name] = normalize_hs_code(cleaned)
        elif field_name in {"supplier_sku", "internal_sku"}:
            values[field_name] = normalize_sku(cleaned)
        elif field_name == "uom":
            values[field_name] = normalize_uom(cleaned)
        elif field_name == "country_of_origin":
            values[field_name] = _normalize_field("country_of_origin", cleaned)
        else:
            values[field_name] = normalize_text(cleaned, 500)
    return values, raw


def _assign_cells(line: Line, columns: list[tuple[str, float]]) -> dict[str, str]:
    """Assign visual cells to columns using midpoint boundaries derived from the header."""
    cells = [cell for cell in line.cells if cell.strip()]
    if not cells:
        return {}
    if len(cells) == len(columns):
        return {field: cell for (field, _), cell in zip(columns, cells, strict=True)}
    starts = [start for _, start in columns]
    boundaries = [(earlier + later) / 2 for earlier, later in zip(starts, starts[1:], strict=False)]
    assigned: dict[str, str] = {}
    for index, cell in enumerate(cells):
        position = line.xs[index] if index < len(line.xs) else float(index)
        slot = 0
        for boundary_index, boundary in enumerate(boundaries):
            if position >= boundary:
                slot = boundary_index + 1
        if slot >= len(columns):
            slot = len(columns) - 1
        field = columns[slot][0]
        if field in assigned:
            assigned[field] = f"{assigned[field]} {cell}"
        else:
            assigned[field] = cell
    return assigned


def extract_structured(
    pages: list[PageText], profile: ParserProfile, document_type: str
) -> StructuredResult:
    lines = build_lines(pages)
    header = extract_header(lines, profile)
    items = extract_line_items(lines, profile, document_type)
    text = "\n".join(page.text for page in pages if page.text)
    warnings: list[str] = []
    if not header:
        warnings.append("no header fields matched the parser profile")
    if not items:
        warnings.append("no line items matched the parser profile")
    return StructuredResult(header=header, lines=items, warnings=warnings, text=text)


def extract_from_spreadsheet(
    outcome: SpreadsheetOutcome, profile: ParserProfile
) -> StructuredResult:
    result = StructuredResult(warnings=list(outcome.warnings))
    for sheet in outcome.sheets:
        for row in sheet.rows:
            values: dict[str, str | None] = {}
            raw: dict[str, str] = {}
            for field_name, cell in row.items():
                if field_name.startswith("_"):
                    continue
                cleaned = str(cell).strip()
                if not cleaned:
                    continue
                raw[field_name] = cleaned
                if field_name in LINE_DECIMALS:
                    try:
                        value = normalize_decimal(cleaned)
                        values[field_name] = format(value, "f") if value is not None else None
                    except NormalizationError:
                        values[field_name] = None
                elif field_name == "hs_code":
                    values[field_name] = normalize_hs_code(cleaned)
                elif field_name in {"supplier_sku", "internal_sku"}:
                    values[field_name] = normalize_sku(cleaned)
                elif field_name == "uom":
                    values[field_name] = normalize_uom(cleaned)
                elif field_name == "country_of_origin":
                    values[field_name] = _normalize_field("country_of_origin", cleaned)
                else:
                    values[field_name] = normalize_text(cleaned, 500)
            extras = row.get("_extras", {})
            if isinstance(extras, dict):
                for key, value in extras.items():
                    field_name = _extras_field(str(key), profile)
                    if field_name and field_name not in raw:
                        raw[field_name] = str(value)
                        values.setdefault(field_name, normalize_text(str(value), 500))
            if not values:
                continue
            result.lines.append(
                LineItem(
                    line_number=len(result.lines) + 1,
                    values=values,
                    raw=raw,
                    page=0,
                )
            )
    if not result.lines:
        result.warnings.append("spreadsheet contained no usable line rows")
    return result


def _extras_field(header: str, profile: ParserProfile) -> str | None:
    lowered = " ".join(header.lower().split())
    for field_name, aliases in profile.column_aliases.items():
        if any(lowered == alias or lowered.startswith(alias) for alias in aliases):
            return field_name
    return None
