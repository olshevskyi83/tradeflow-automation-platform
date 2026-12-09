"""Reportlab renderer for purchase-order PDFs built from approved snapshots."""

import io
from typing import Any

from sqlalchemy.orm import Session

from backend.app.models import PurchaseOrder
from backend.app.procurement.documents import order_document_data


def render_purchase_order_pdf(db: Session, order: PurchaseOrder) -> tuple[bytes, str, int]:
    """Render a multi-page purchase order PDF with repeating table headers."""
    import hashlib

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    data = order_document_data(db, order)
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=f"Purchase order {data['order_number']}",
        author="TradeFlow reference implementation",
        subject="Synthetic reference purchase order",
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph("PURCHASE ORDER (REFERENCE DOCUMENT)", styles["Title"]),
        Paragraph(
            f"{data['order_number']} · revision {data['revision']} · {data['issue_date']} · "
            f"{data['currency']}",
            styles["Normal"],
        ),
        Paragraph(
            "Synthetic reference document generated locally. Not transmitted to a live supplier.",
            styles["Italic"],
        ),
        Spacer(1, 6 * mm),
        Paragraph(
            f"Supplier: {data['supplier']['name']} ({data['supplier']['external_id']})",
            styles["Normal"],
        ),
        Paragraph(
            "Delivery: "
            f"{data['commercial_terms']['requested_delivery_date'] or 'as agreed'} · "
            f"Incoterms: {data['commercial_terms']['incoterms'] or 'n/a'} · "
            f"Payment: {data['commercial_terms']['payment_terms'] or 'n/a'} · "
            f"Destination: {data['commercial_terms']['shipping_destination'] or 'n/a'}",
            styles["Normal"],
        ),
        Spacer(1, 4 * mm),
    ]
    rows: list[list[Any]] = [
        [
            "Line",
            "Internal SKU",
            "Supplier SKU",
            "Description",
            "Qty",
            "UoM",
            "Unit price",
            "Discount",
            "Line amount",
        ]
    ]
    for line in data["lines"]:
        rows.append(
            [
                str(line["line_number"]),
                line["internal_sku"] or "",
                line["supplier_sku"] or "",
                Paragraph(str(line["description"]), styles["BodyText"]),
                line["quantity"],
                line["uom"],
                line["unit_price"],
                line["discount_amount"],
                line["line_amount"],
            ]
        )
    table = Table(
        rows,
        repeatRows=1,
        colWidths=[
            11 * mm,
            23 * mm,
            23 * mm,
            46 * mm,
            16 * mm,
            12 * mm,
            20 * mm,
            18 * mm,
            24 * mm,
        ],
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 5 * mm))
    for label, key in (
        ("Subtotal", "subtotal"),
        ("Discounts", "discount_total"),
        ("Charges", "charges_total"),
        ("Total", "total_amount"),
    ):
        story.append(
            Paragraph(
                f"{label}: {data['currency']} {data['totals'][key]}",
                styles["Heading3"] if key == "total_amount" else styles["Normal"],
            )
        )
    story.append(Spacer(1, 4 * mm))
    if data.get("notes"):
        story.append(Paragraph(str(data["notes"]), styles["Normal"]))
    story.append(
        Paragraph(
            f"Approved at {data['approved_at_utc']} · generated {data['generated_at_utc']} · "
            f"snapshot checksum {data['snapshot_checksum']}",
            styles["Italic"],
        )
    )
    document.build(story)
    payload = buffer.getvalue()
    return payload, hashlib.sha256(payload).hexdigest(), document.page
