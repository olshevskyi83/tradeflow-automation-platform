"""XLSX and CSV ingestion without executing formulas or macros."""

import csv
import io
from dataclasses import dataclass, field

from openpyxl import load_workbook

from backend.app.documents.profiles import ParserProfile
from backend.app.documents.state import TransitionError  # noqa: F401  (shared error handling)

MAX_SHEETS = 20
MAX_ROWS = 5000
MAX_COLUMNS = 60


@dataclass
class SheetData:
    name: str
    header_row: int
    headers: list[str]
    rows: list[dict[str, str]] = field(default_factory=list)
    skipped_rows: list[dict[str, object]] = field(default_factory=list)


@dataclass
class SpreadsheetOutcome:
    sheets: list[SheetData]
    warnings: list[str] = field(default_factory=list)


def _normalize_header(value: object) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _match_columns(headers: list[str], profile: ParserProfile) -> dict[int, str]:
    mapping: dict[int, str] = {}
    normalized = [_normalize_header(header) for header in headers]
    for field_name, aliases in profile.column_aliases.items():
        for index, header in enumerate(normalized):
            if not header or index in mapping:
                continue
            if header in aliases or any(header == alias for alias in aliases):
                mapping[index] = field_name
                break
    for field_name, aliases in profile.column_aliases.items():
        if field_name in mapping.values():
            continue
        for index, header in enumerate(normalized):
            if not header or index in mapping:
                continue
            if any(alias in header for alias in aliases):
                mapping[index] = field_name
                break
    return mapping


def _score_header(row: list[str], profile: ParserProfile) -> int:
    return len(_match_columns(row, profile))


def _rows_to_sheet(
    name: str, raw_rows: list[list[object]], profile: ParserProfile, first_row_number: int
) -> SheetData | None:
    best_index = -1
    best_score = 0
    for index, row in enumerate(raw_rows[:15]):
        score = _score_header([str(cell or "") for cell in row], profile)
        if score > best_score:
            best_score = score
            best_index = index
    if best_index < 0 or best_score < 2:
        return None
    headers = [str(cell or "").strip() for cell in raw_rows[best_index]]
    mapping = _match_columns(headers, profile)
    sheet = SheetData(
        name=name,
        header_row=first_row_number + best_index,
        headers=headers,
    )
    for offset, row in enumerate(raw_rows[best_index + 1 :]):
        row_number = first_row_number + best_index + 1 + offset
        values = ["" if cell is None else str(cell).strip() for cell in row]
        if not any(values):
            continue
        if _score_header(values, profile) >= 2:
            continue
        record: dict[str, str] = {}
        for index, field_name in mapping.items():
            if index < len(values):
                record[field_name] = values[index]
        extras = {
            headers[index]: values[index]
            for index in range(min(len(values), len(headers)))
            if index not in mapping and headers[index]
        }
        record["_extras"] = extras
        record["_row"] = str(row_number)
        if not record.get("description") and not record.get("supplier_sku"):
            sheet.skipped_rows.append(
                {
                    "row": row_number,
                    "reason": "missing description and supplier SKU",
                    "values": values,
                }
            )
            continue
        sheet.rows.append(record)
    return sheet


def extract_xlsx(
    data: bytes, profile: ParserProfile, sheet_name: str | None = None
) -> SpreadsheetOutcome:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    warnings: list[str] = []
    sheets: list[SheetData] = []
    try:
        names = workbook.sheetnames[:MAX_SHEETS]
        if len(workbook.sheetnames) > MAX_SHEETS:
            warnings.append("additional worksheets beyond the first 20 were ignored")
        for name in names:
            if sheet_name and name != sheet_name:
                continue
            worksheet = workbook[name]
            raw_rows: list[list[object]] = []
            for row in worksheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS, values_only=True):
                raw_rows.append(list(row))
            sheet = _rows_to_sheet(name, raw_rows, profile, 1)
            if sheet is None:
                warnings.append(f"worksheet {name!r} has no recognizable header row")
                continue
            if len(raw_rows) > MAX_ROWS:
                warnings.append(f"worksheet {name!r} truncated at {MAX_ROWS} rows")
            sheets.append(sheet)
    finally:
        workbook.close()
    if sheet_name and not sheets:
        warnings.append(f"worksheet {sheet_name!r} not found or not recognizable")
    return SpreadsheetOutcome(sheets=sheets, warnings=warnings)


def extract_csv(data: bytes, profile: ParserProfile) -> SpreadsheetOutcome:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    sample = text[:4096]
    delimiter = ","
    for candidate in (",", ";", "\t", "|"):
        if sample.count(candidate) > sample.count(delimiter):
            delimiter = candidate
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        return SpreadsheetOutcome(sheets=[], warnings=["CSV file has no rows"])
    sheet = _rows_to_sheet("csv", [list(row) for row in rows[:MAX_ROWS]], profile, 1)
    warnings = []
    if len(rows) > MAX_ROWS:
        warnings.append(f"CSV truncated at {MAX_ROWS} rows")
    if sheet is None:
        warnings.append("CSV has no recognizable header row")
        return SpreadsheetOutcome(sheets=[], warnings=warnings)
    return SpreadsheetOutcome(sheets=[sheet], warnings=warnings)
