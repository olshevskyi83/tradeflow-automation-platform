"""Reportlab renderer for the labelled internal shipment summary PDF."""

import hashlib
import io
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from backend.app.logistics.documents import shipment_export
from backend.app.models import Shipment


def _grid(rows: list[list[Any]], widths: list[float], styles) -> Table:
    table = Table(rows, colWidths=widths)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
            ]
        )
    )
    return table


def render_shipment_pdf(db: Session, shipment: Shipment) -> tuple[bytes, str, str]:
    """Render a shipment summary PDF that is clearly labelled as an internal reference."""
    data = shipment_export(db, shipment=shipment)
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=f"Shipment summary {data['shipment_number']}",
        author="TradeFlow reference implementation",
        subject="Internal shipment summary (not a carrier document)",
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph("SHIPMENT SUMMARY (INTERNAL REFERENCE)", styles["Title"]),
        Paragraph(
            f"{data['shipment_number']} · {data['mode'].upper()} · {data['status']} · "
            f"{data['currency_code'] or 'n/a'}",
            styles["Normal"],
        ),
        Paragraph(
            "Internal reference document generated locally by the TradeFlow reference "
            "implementation. It is not a carrier-issued Bill of Lading or Air Waybill.",
            styles["Italic"],
        ),
        Spacer(1, 6 * mm),
    ]
    summary_rows: list[list[Any]] = [
        ["Carrier", data["carrier_name"] or "n/a"],
        ["Carrier reference", data["carrier_reference"] or "n/a"],
        ["Tracking number", data["tracking_number"] or "n/a"],
        ["Container", data["container_number"] or "n/a"],
        ["Bill of lading", data["bill_of_lading"] or "n/a"],
        ["Air waybill", data["air_waybill"] or "n/a"],
        ["Origin", data["origin_location"] or "n/a"],
        ["Destination", data["destination_location"] or "n/a"],
        ["Incoterms", data["incoterms"] or "n/a"],
        ["Planned arrival", data["planned_arrival"] or "n/a"],
        ["Estimated delivery", data["estimated_delivery"] or "n/a"],
        ["Transport cost", f"{data['transport_cost']} {data['currency_code'] or ''}".strip()],
    ]
    story.extend([_grid(summary_rows, [55 * mm, 100 * mm], styles), Spacer(1, 6 * mm)])
    story.append(Paragraph("Purchase orders", styles["Heading2"]))
    for order in data["orders"]:
        story.append(Paragraph(f"{order['order_number']} · {order['status']}", styles["Normal"]))
    story.append(Paragraph("Allocations", styles["Heading2"]))
    rows: list[list[Any]] = [["SKU", "Description", "Quantity", "UOM"]]
    rows += [
        [
            item["supplier_sku"] or "n/a",
            (item["description"] or "")[:60],
            item["quantity_allocated"],
            item["uom"] or "",
        ]
        for item in data["items"]
    ]
    story.append(_grid(rows, [35 * mm, 80 * mm, 25 * mm, 15 * mm], styles))
    story.append(Paragraph("Cost lines", styles["Heading2"]))
    cost_rows: list[list[Any]] = [["Type", "Amount", "Currency", "Rate source"]]
    cost_rows += [
        [
            line["cost_type"],
            line["amount"],
            line["currency_code"],
            line["rate_source"] or "n/a",
        ]
        for line in data["costs"]["lines"]
    ]
    story.append(_grid(cost_rows, [35 * mm, 35 * mm, 25 * mm, 50 * mm], styles))
    story.append(Paragraph("Milestones", styles["Heading2"]))
    for event in data["timeline"]:
        story.append(
            Paragraph(
                f"{event['occurred_at_utc']} · {event['status']} · {event['note'] or ''}",
                styles["Normal"],
            )
        )
    story.append(Spacer(1, 4 * mm))
    story.append(
        Paragraph(
            f"Open discrepancies: {len(data['discrepancies'])} · generated "
            f"{data['generated_at_utc']}",
            styles["Italic"],
        )
    )
    document.build(story)
    content = buffer.getvalue()
    return (
        content,
        f"{data['shipment_number'].lower()}-summary.pdf",
        hashlib.sha256(content).hexdigest(),
    )
