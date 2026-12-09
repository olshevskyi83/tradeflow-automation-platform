"""Report export renderers: CSV, XLSX, JSON and PDF with injection protection."""

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from backend.app.core.config import get_settings

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class ExportError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def sanitize_cell(value: Any) -> Any:
    """Neutralise spreadsheet formula injection without altering numeric values."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if text.startswith(FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _stringify(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return value


def flatten(payload: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    """Flatten report sections into one tabular structure shared by every format."""
    rows: list[list[Any]] = []
    for section in payload["sections"]:
        for metric in section["metrics"]:
            change = metric.get("change") or {}
            rows.append(
                [
                    section["name"],
                    metric["metric"],
                    metric["label"],
                    metric["definition"],
                    _stringify(metric["value"]),
                    _stringify(metric["previous_value"]),
                    change.get("absolute"),
                    change.get("percent"),
                    change.get("reason"),
                ]
            )
    columns = [
        "section",
        "metric",
        "label",
        "definition",
        "value",
        "previous_value",
        "absolute_change",
        "percent_change",
        "change_note",
    ]
    limit = get_settings().reporting_max_export_rows
    if len(rows) > limit:
        raise ExportError("export_too_large", f"report exceeds {limit} rows")
    return columns, rows


def csv_bytes(columns: list[str], rows: list[list[Any]], *, meta: dict[str, Any]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    for key, value in meta.items():
        writer.writerow([sanitize_cell(key), sanitize_cell(value)])
    writer.writerow([])
    writer.writerow(columns)
    for row in rows:
        writer.writerow([sanitize_cell(value) for value in row])
    return buffer.getvalue().encode("utf-8")


def xlsx_bytes(
    columns: list[str], rows: list[list[Any]], *, meta: dict[str, Any], sheet_title: str
) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (sheet_title[:31] or "Report").replace("_", " ")
    row_index = 1
    for key, value in meta.items():
        sheet.cell(row=row_index, column=1, value=sanitize_cell(key)).font = Font(bold=True)
        sheet.cell(row=row_index, column=2, value=sanitize_cell(value))
        row_index += 1
    row_index += 1
    header_row = row_index
    for column_index, name in enumerate(columns, start=1):
        cell = sheet.cell(row=header_row, column=column_index, value=name)
        cell.font = Font(bold=True)
    for row in rows:
        row_index += 1
        for column_index, value in enumerate(row, start=1):
            sheet.cell(row=row_index, column=column_index, value=sanitize_cell(value))
    for column_index, name in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(column_index)].width = max(
            12, min(60, len(name) + 8)
        )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")


CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
    "pdf": "application/pdf",
}


def pdf_bytes(payload: dict[str, Any], *, title: str, document_id: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=title,
        author="TradeFlow reference implementation",
        subject="Management report (internal reference)",
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    meta = payload["report"]
    story: list[Any] = [
        Paragraph(title, styles["Title"]),
        Paragraph(
            "Internal reference report generated locally. Not a statutory or audited statement.",
            styles["Italic"],
        ),
        Spacer(1, 4 * mm),
    ]
    meta_rows = [
        ["Report", document_id],
        ["Period", f"{meta['period']['start']} to {meta['period']['end']} (UTC)"],
        ["Comparison", f"{meta['previous_period']['start']} to {meta['previous_period']['end']}"],
        ["Reporting currency", str(meta.get("reporting_currency") or "n/a")],
        ["Generated", meta["generated_at_utc"]],
        ["Filters", json.dumps(meta.get("filters") or {})],
    ]
    table = Table(meta_rows, colWidths=[45 * mm, 110 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.extend([table, Spacer(1, 5 * mm)])
    for section in payload["sections"]:
        story.append(Paragraph(section["name"], styles["Heading2"]))
        rows: list[list[Any]] = [["Metric", "Value", "Previous", "Change"]]
        for metric in section["metrics"]:
            change = metric.get("change") or {}
            rows.append(
                [
                    metric["label"],
                    _stringify(metric["value"]),
                    _stringify(metric["previous_value"]),
                    change.get("percent")
                    if change.get("percent") is not None
                    else change.get("reason", ""),
                ]
            )
        section_table = Table(rows, colWidths=[65 * mm, 45 * mm, 30 * mm, 25 * mm])
        section_table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ]
            )
        )
        story.extend([section_table, Spacer(1, 4 * mm)])
    story.append(Paragraph("Metric definitions", styles["Heading2"]))
    for definition in payload["definitions"].values():
        story.append(
            Paragraph(f"<b>{definition['label']}</b>: {definition['definition']}", styles["Normal"])
        )
    story.append(Spacer(1, 3 * mm))
    story.append(
        Paragraph(
            f"Generated {datetime.now(UTC).isoformat()} · local reference implementation",
            styles["Italic"],
        )
    )
    document.build(story)
    return buffer.getvalue()


def render(export_format: str, payload: dict[str, Any], *, slug: str) -> tuple[bytes, str, str]:
    """Render the payload in the requested format: bytes, file name and media type."""
    columns, rows = flatten(payload)
    report = payload["report"]
    meta = {
        "report": report["kind"],
        "organization": report["organization_id"],
        "period_start": report["period"]["start"],
        "period_end": report["period"]["end"],
        "previous_period_start": report["previous_period"]["start"],
        "previous_period_end": report["previous_period"]["end"],
        "reporting_currency": report.get("reporting_currency"),
        "generated_at_utc": report["generated_at_utc"],
        "filters": json.dumps(report.get("filters") or {}),
    }
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if export_format == "csv":
        content = csv_bytes(columns, rows, meta=meta)
    elif export_format == "xlsx":
        content = xlsx_bytes(columns, rows, meta=meta, sheet_title=slug)
    elif export_format == "json":
        content = json_bytes(payload)
    elif export_format == "pdf":
        content = pdf_bytes(payload, title=slug.replace("_", " ").title(), document_id=slug)
    else:
        raise ExportError("unsupported_format", "export format must be pdf, csv, xlsx or json")
    return content, f"{slug}-{stamp}.{export_format}", CONTENT_TYPES[export_format]
