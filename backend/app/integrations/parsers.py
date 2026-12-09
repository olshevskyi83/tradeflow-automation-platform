"""CSV and XLSX catalog parsing: header detection, aliases and raw value preservation."""

import csv
import io
from dataclasses import dataclass, field

from openpyxl import load_workbook

from backend.app.integrations.catalog_profiles import ImportProfile
from backend.app.integrations.types import IntegrationError, RawCatalogRecord

MAX_ROWS = 20000
MAX_COLUMNS = 80
MAX_SHEETS = 20
HEADER_SCAN_ROWS = 15
MIN_HEADER_MATCHES = 2


@dataclass
class ParsedCatalog:
    records: list[RawCatalogRecord]
    warnings: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    sheet_name: str | None = None
    header_row: int = 1
    encoding: str | None = None
    delimiter: str | None = None


def normalize_header(value: object) -> str:
    return " ".join(str(value or "").strip().lower().split())


def match_columns(headers: list[str], profile: ImportProfile) -> dict[int, str]:
    """Map column index to field name, exact alias match first then substring."""
    mapping: dict[int, str] = {}
    aliases = profile.alias_map()
    normalized = [normalize_header(header) for header in headers]
    for index, header in enumerate(normalized):
        if header and header in aliases and aliases[header] not in mapping.values():
            mapping[index] = aliases[header]
    for index, header in enumerate(normalized):
        if not header or index in mapping:
            continue
        for alias, field_name in aliases.items():
            if field_name in mapping.values():
                continue
            if alias in header:
                mapping[index] = field_name
                break
    return mapping


def _score(row: list[str], profile: ImportProfile) -> int:
    return len(match_columns(row, profile))


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _integer(value: object) -> int | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return int(float(text.replace(",", ".")))
    except ValueError:
        return None


def _boolean(value: object) -> bool | None:
    text = _text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in {"true", "1", "yes", "y", "available", "in stock"}:
        return True
    if lowered in {"false", "0", "no", "n", "unavailable", "discontinued"}:
        return False
    return None


def _build_records(
    rows: list[list[str]], *, profile: ImportProfile, first_row_number: int
) -> ParsedCatalog:
    best_index = -1
    best_score = 0
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        score = _score(row, profile)
        if score > best_score:
            best_score = score
            best_index = index
    if best_index < 0 or best_score < MIN_HEADER_MATCHES:
        raise IntegrationError(
            "unrecognised_header", "no recognizable catalog header row was found in the source"
        )
    headers = [str(cell or "").strip() for cell in rows[best_index]]
    mapping = match_columns(headers, profile)
    parsed = ParsedCatalog(records=[], headers=headers, header_row=first_row_number + best_index)
    for offset, row in enumerate(rows[best_index + 1 :]):
        row_number = first_row_number + best_index + 1 + offset
        values = ["" if cell is None else str(cell).strip() for cell in row]
        if not any(values):
            continue
        if _score(values, profile) >= MIN_HEADER_MATCHES:
            parsed.warnings.append(f"repeated header row ignored at line {row_number}")
            continue
        record: dict[str, object] = {
            name: values[index] for index, name in mapping.items() if index < len(values)
        }
        extras = {
            headers[index]: values[index]
            for index in range(min(len(values), len(headers)))
            if index not in mapping and headers[index]
        }
        parsed.records.append(
            RawCatalogRecord(
                supplier_sku=_text(record.get("supplier_sku")),
                description=_text(record.get("description")),
                unit=_text(record.get("unit")),
                unit_price=_text(record.get("unit_price")),
                currency=_text(record.get("currency")),
                lead_days=_integer(record.get("lead_days")),
                effective_date=_text(record.get("effective_date")),
                row_number=row_number,
                minimum_order_quantity=_text(record.get("minimum_order_quantity")),
                available=_boolean(record.get("available")),
                category=_text(record.get("category")),
                hs_code=_text(record.get("hs_code")),
                status=_text(record.get("status")),
                extras=extras,
            )
        )
        if len(parsed.records) >= MAX_ROWS:
            parsed.warnings.append(f"source truncated at {MAX_ROWS} records")
            break
    return parsed


def parse_csv(payload: bytes, profile: ImportProfile) -> ParsedCatalog:
    """Decode, detect the delimiter and parse the first recognizable table."""
    encoding = "utf-8-sig"
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = "cp1252"
        try:
            text = payload.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise IntegrationError(
                "invalid_encoding", "source file is not valid UTF-8 or CP1252"
            ) from exc
    sample = text[:8192]
    delimiter = ","
    best = sample.count(delimiter)
    for candidate in profile.delimiter_candidates:
        count = sample.count(candidate)
        if count > best:
            delimiter = candidate
            best = count
    rows = [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    if not rows:
        raise IntegrationError("empty_source", "source file has no rows")
    parsed = _build_records(rows[:MAX_ROWS], profile=profile, first_row_number=1)
    parsed.encoding = encoding
    parsed.delimiter = delimiter
    if len(rows) > MAX_ROWS:
        parsed.warnings.append(f"CSV truncated at {MAX_ROWS} rows")
    return parsed


def parse_xlsx(payload: bytes, profile: ImportProfile) -> ParsedCatalog:
    """Parse the first recognizable worksheet; formulas are never evaluated."""
    try:
        workbook = load_workbook(
            io.BytesIO(payload), read_only=True, data_only=True, keep_links=False
        )
    except Exception as exc:  # noqa: BLE001 - any parse failure is an invalid workbook
        raise IntegrationError(
            "invalid_workbook", "source file is not a readable workbook"
        ) from exc
    warnings: list[str] = []
    try:
        names = workbook.sheetnames[:MAX_SHEETS]
        if len(workbook.sheetnames) > MAX_SHEETS:
            warnings.append(f"worksheets beyond the first {MAX_SHEETS} were ignored")
        for name in names:
            worksheet = workbook[name]
            rows = [
                ["" if cell is None else str(cell).strip() for cell in row]
                for row in worksheet.iter_rows(
                    max_row=MAX_ROWS, max_col=MAX_COLUMNS, values_only=True
                )
            ]
            if not rows:
                continue
            try:
                parsed = _build_records(rows, profile=profile, first_row_number=1)
            except IntegrationError:
                warnings.append(f"worksheet {name!r} has no recognizable header row")
                continue
            parsed.sheet_name = name
            parsed.warnings = [*warnings, *parsed.warnings]
            return parsed
    finally:
        workbook.close()
    raise IntegrationError(
        "unrecognised_header", "no worksheet contained a recognizable catalog header row"
    )


def parse_catalog(
    payload: bytes, profile: ImportProfile, *, filename: str | None = None
) -> ParsedCatalog:
    """Parse by file extension with a content-sniffing fallback."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        return parse_xlsx(payload, profile)
    if name.endswith((".csv", ".txt")):
        return parse_csv(payload, profile)
    if payload.startswith(b"PK"):
        return parse_xlsx(payload, profile)
    return parse_csv(payload, profile)
