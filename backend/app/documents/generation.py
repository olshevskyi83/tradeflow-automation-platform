"""Commercial invoice and packing list generation with deterministic totals."""

import csv
import io
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from backend.app.documents.storage import DocumentStorage, generated_key
from backend.app.models import (
    CommercialInvoice,
    CommercialInvoiceLine,
    Document,
    DocumentExtraction,
    ExtractedLineItem,
    PackingList,
    PackingListItem,
)
from backend.app.services.audit import record

MONEY = Decimal("0.0001")
BRAND = "TradeFlow"
DISCLAIMER = "Demonstration document generated from synthetic data. Not a customs or tax document."
INVOICE_PREFIX = "TFCI"
PACKING_PREFIX = "TFPL"


class GenerationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def compute_totals(
    lines: list[dict[str, Decimal]],
    *,
    freight: Decimal = Decimal("0"),
    insurance: Decimal = Decimal("0"),
    discount: Decimal = Decimal("0"),
    other: Decimal = Decimal("0"),
) -> dict[str, Decimal]:
    subtotal = sum(
        ((line["quantity"] * line["unit_price"]).quantize(MONEY) for line in lines), Decimal("0")
    ).quantize(MONEY)
    for line in lines:
        expected = (line["quantity"] * line["unit_price"]).quantize(MONEY)
        if line["line_amount"] != expected:
            raise GenerationError(
                "line_amount_mismatch",
                f"line {line['line_number']} amount {line['line_amount']} does not equal "
                f"quantity x unit price ({expected})",
            )
    total = (subtotal + freight + insurance + other - discount).quantize(MONEY)
    if total < 0:
        raise GenerationError("negative_total", "invoice total cannot be negative")
    return {
        "subtotal": subtotal,
        "freight": freight.quantize(MONEY),
        "insurance": insurance.quantize(MONEY),
        "discount": discount.quantize(MONEY),
        "other": other.quantize(MONEY),
        "total": total,
    }


def _next_number(db: object, model: type, organization_id: uuid.UUID, prefix: str) -> str:
    from sqlalchemy import func, select

    count = db.scalar(
        select(func.count()).select_from(model).where(model.organization_id == organization_id)
    )
    return f"{prefix}-{date.today().strftime('%Y')}-{int(count or 0) + 1:04d}"


def create_invoice(
    db,
    *,
    document: Document,
    extraction: DocumentExtraction,
    lines: list[ExtractedLineItem],
    actor_id: uuid.UUID | None,
    storage: DocumentStorage,
    overrides: dict[str, str] | None = None,
    correlation_id: str = "generation",
) -> CommercialInvoice:
    overrides = overrides or {}
    header = extraction.normalized_data or {}
    currency = overrides.get("currency") or header.get("currency") or "USD"
    line_payload: list[dict] = []
    for line in lines:
        payload = _line_from_model(line)
        payload["description"] = line.description or line.supplier_sku or "Item"
        line_payload.append(payload)
    if not line_payload:
        raise GenerationError("no_lines", "invoice requires at least one line item")
    totals = compute_totals(
        line_payload,
        freight=Decimal(overrides.get("freight_charges") or header.get("freight_charges") or "0"),
        insurance=Decimal(
            overrides.get("insurance_charges") or header.get("insurance_charges") or "0"
        ),
        discount=Decimal(overrides.get("discount") or header.get("discount") or "0"),
        other=Decimal(overrides.get("other_charges") or header.get("other_charges") or "0"),
    )
    invoice = CommercialInvoice(
        organization_id=document.organization_id,
        document_id=document.id,
        source_extraction_id=extraction.id,
        invoice_number=overrides.get("invoice_number")
        or _next_number(db, CommercialInvoice, document.organization_id, INVOICE_PREFIX),
        issue_date=_issue_date(overrides.get("issue_date")),
        currency_code=currency,
        supplier_name=overrides.get("supplier_name")
        or header.get("supplier_name")
        or "Synthetic Supplier",
        supplier_address=overrides.get("supplier_address") or header.get("supplier_address"),
        buyer_name=overrides.get("buyer_name") or header.get("buyer_name") or "Synthetic Buyer",
        buyer_address=overrides.get("buyer_address") or header.get("buyer_address"),
        incoterms=overrides.get("incoterms") or header.get("incoterms"),
        payment_terms=overrides.get("payment_terms") or header.get("payment_terms"),
        country_of_origin=overrides.get("country_of_origin") or header.get("country_of_origin"),
        destination=overrides.get("destination") or header.get("destination"),
        subtotal=totals["subtotal"],
        freight_amount=totals["freight"],
        insurance_amount=totals["insurance"],
        discount_amount=totals["discount"],
        other_charges=totals["other"],
        total_amount=totals["total"],
        notes=overrides.get("notes") or DISCLAIMER,
        status="issued",
        generated_by_id=actor_id,
        generated_at=datetime.now(UTC),
        data_snapshot={
            "source_document_number": header.get("document_number"),
            "source_document_date": header.get("document_date"),
            "lines": [
                {
                    "line_number": payload["line_number"],
                    "quantity": format(payload["quantity"], "f"),
                    "unit_price": format(payload["unit_price"], "f"),
                    "line_amount": format(payload["line_amount"], "f"),
                }
                for payload in line_payload
            ],
            "totals": {key: format(value, "f") for key, value in totals.items()},
        },
    )
    db.add(invoice)
    db.flush()
    for payload, source in zip(line_payload, lines, strict=True):
        db.add(
            CommercialInvoiceLine(
                organization_id=document.organization_id,
                invoice_id=invoice.id,
                line_number=payload["line_number"],
                internal_sku=source.internal_sku,
                supplier_sku=source.supplier_sku,
                description=payload["description"],
                hs_code=source.hs_code,
                quantity=payload["quantity"],
                uom=source.uom or "EA",
                unit_price=payload["unit_price"],
                line_amount=payload["line_amount"],
                country_of_origin=source.country_of_origin,
            )
        )
    db.flush()
    pdf = render_invoice_pdf(invoice)
    key = generated_key(document.organization_id, "invoices", invoice.id, ".pdf")
    storage.save(key, pdf)
    invoice.storage_key = key
    invoice.sha256 = __import__("hashlib").sha256(pdf).hexdigest()
    record(
        db,
        organization_id=document.organization_id,
        actor_id=actor_id,
        action="invoice.generated",
        entity_type="commercial_invoice",
        entity_id=invoice.id,
        correlation_id=correlation_id,
        metadata_safe={
            "invoice_number": invoice.invoice_number,
            "document_id": str(document.id),
            "total": format(invoice.total_amount, "f"),
            "currency": invoice.currency_code,
        },
    )
    db.flush()
    return invoice


def _issue_date(raw: str | None) -> date:
    if not raw:
        return datetime.now(UTC).date()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise GenerationError("invalid_issue_date", "issue date must be ISO formatted") from exc


def _line_from_model(line: ExtractedLineItem) -> dict[str, Decimal | int]:
    if line.quantity is None or line.unit_price is None or line.line_amount is None:
        raise GenerationError(
            "incomplete_line",
            f"line {line.line_number} is missing quantity, unit price or amount",
        )
    return {
        "line_number": line.line_number,
        "quantity": line.quantity,
        "unit_price": line.unit_price,
        "line_amount": line.line_amount,
    }


def create_packing_list(
    db,
    *,
    document: Document,
    extraction: DocumentExtraction,
    lines: list[ExtractedLineItem],
    actor_id: uuid.UUID | None,
    storage: DocumentStorage,
    invoice: CommercialInvoice | None = None,
    overrides: dict[str, str] | None = None,
    correlation_id: str = "generation",
) -> PackingList:
    overrides = overrides or {}
    header = extraction.normalized_data or {}
    if not lines:
        raise GenerationError("no_lines", "packing list requires at least one line item")
    package_total = Decimal("0")
    gross_total = Decimal("0")
    net_total = Decimal("0")
    missing_weights: list[int] = []
    for line in lines:
        if line.package_quantity is None or line.package_quantity <= 0:
            raise GenerationError(
                "missing_package_data",
                f"line {line.line_number} has no positive package count; complete the data first",
            )
        package_total += line.package_quantity
        if line.gross_weight is None or line.net_weight is None:
            missing_weights.append(line.line_number)
        gross_total += line.gross_weight or Decimal("0")
        net_total += line.net_weight or Decimal("0")
    if invoice is not None:
        _assert_invoice_consistency(lines, invoice)
    notes = overrides.get("notes")
    if missing_weights:
        suffix = (
            "Gross or net weight is missing for line(s) "
            + ", ".join(str(number) for number in missing_weights)
            + "; totals cover the provided values only and manual completion is required."
        )
        notes = f"{notes} {suffix}".strip() if notes else suffix
    packing = PackingList(
        organization_id=document.organization_id,
        document_id=document.id,
        invoice_id=invoice.id if invoice else None,
        packing_list_number=overrides.get("packing_list_number")
        or _next_number(db, PackingList, document.organization_id, PACKING_PREFIX),
        issue_date=_issue_date(overrides.get("issue_date")),
        supplier_name=overrides.get("supplier_name")
        or header.get("supplier_name")
        or "Synthetic Supplier",
        supplier_address=overrides.get("supplier_address") or header.get("supplier_address"),
        buyer_name=overrides.get("buyer_name") or header.get("buyer_name") or "Synthetic Buyer",
        buyer_address=overrides.get("buyer_address") or header.get("buyer_address"),
        invoice_reference=invoice.invoice_number if invoice else header.get("document_number"),
        total_packages=package_total.quantize(MONEY),
        total_gross_weight=gross_total.quantize(MONEY),
        total_net_weight=net_total.quantize(MONEY),
        weight_unit="KG",
        notes=notes or DISCLAIMER,
        status="issued",
        generated_by_id=actor_id,
        generated_at=datetime.now(UTC),
        data_snapshot={
            "lines": [
                {
                    "line_number": line.line_number,
                    "packages": format(line.package_quantity, "f"),
                    "gross_weight": format(line.gross_weight, "f") if line.gross_weight else None,
                    "net_weight": format(line.net_weight, "f") if line.net_weight else None,
                }
                for line in lines
            ],
            "missing_weight_lines": missing_weights,
        },
    )
    db.add(packing)
    db.flush()
    for line in lines:
        db.add(
            PackingListItem(
                organization_id=document.organization_id,
                packing_list_id=packing.id,
                line_number=line.line_number,
                package_id=f"PKG-{line.line_number:03d}",
                internal_sku=line.internal_sku,
                description=line.description or line.supplier_sku or "Item",
                quantity=line.quantity or Decimal("0"),
                uom=line.uom or "EA",
                packages=line.package_quantity,
                gross_weight=line.gross_weight,
                net_weight=line.net_weight,
                dimensions=line.dimensions,
            )
        )
    db.flush()
    pdf = render_packing_list_pdf(packing)
    key = generated_key(document.organization_id, "packing-lists", packing.id, ".pdf")
    storage.save(key, pdf)
    packing.storage_key = key
    packing.sha256 = __import__("hashlib").sha256(pdf).hexdigest()
    record(
        db,
        organization_id=document.organization_id,
        actor_id=actor_id,
        action="packing_list.generated",
        entity_type="packing_list",
        entity_id=packing.id,
        correlation_id=correlation_id,
        metadata_safe={
            "packing_list_number": packing.packing_list_number,
            "document_id": str(document.id),
            "total_packages": format(packing.total_packages, "f"),
            "missing_weight_lines": missing_weights,
        },
    )
    db.flush()
    return packing


def _assert_invoice_consistency(lines: list[ExtractedLineItem], invoice: CommercialInvoice) -> None:
    invoice_quantities = {line.line_number: line.quantity for line in invoice.lines}
    for line in lines:
        expected = invoice_quantities.get(line.line_number)
        if expected is not None and line.quantity is not None and expected != line.quantity:
            raise GenerationError(
                "invoice_mismatch",
                f"line {line.line_number} quantity {line.quantity} differs from invoice {expected}",
                status_code=409,
            )


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "DocTitle",
            parent=base["Title"],
            fontSize=18,
            spaceAfter=6,
            textColor=colors.HexColor("#10233d"),
        ),
        "meta": ParagraphStyle(
            "Meta", parent=base["Normal"], fontSize=8, textColor=colors.HexColor("#55677d")
        ),
        "body": ParagraphStyle("Body", parent=base["Normal"], fontSize=9),
        "cell": ParagraphStyle("Cell", parent=base["Normal"], fontSize=7.5, leading=9),
    }


def _header_block(styles: dict[str, ParagraphStyle], title: str, reference: str) -> list:
    return [
        Paragraph(f"{BRAND} {title}", styles["title"]),
        Paragraph(f"{reference} | {DISCLAIMER}", styles["meta"]),
        Spacer(1, 6),
    ]


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor("#55677d"))
    canvas.drawString(18 * mm, 12 * mm, f"{BRAND} demonstration document")
    canvas.drawRightString(192 * mm, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _table(rows: list[list], widths: list[float]) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#10233d")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d3df")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def render_invoice_pdf(invoice: CommercialInvoice) -> bytes:
    styles = _styles()
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=20 * mm,
        title=f"Commercial Invoice {invoice.invoice_number}",
        author=BRAND,
    )
    story: list = _header_block(styles, "Commercial Invoice", invoice.invoice_number)
    story.append(
        _table(
            [
                ["Issue date", "Currency", "Incoterms", "Payment terms"],
                [
                    invoice.issue_date.isoformat(),
                    invoice.currency_code,
                    invoice.incoterms or "-",
                    invoice.payment_terms or "-",
                ],
            ],
            [40 * mm, 30 * mm, 45 * mm, 59 * mm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        _table(
            [
                ["Supplier", "Buyer"],
                [
                    Paragraph(
                        f"<b>{invoice.supplier_name}</b><br/>{invoice.supplier_address or ''}",
                        styles["body"],
                    ),
                    Paragraph(
                        f"<b>{invoice.buyer_name}</b><br/>{invoice.buyer_address or ''}",
                        styles["body"],
                    ),
                ],
            ],
            [87 * mm, 87 * mm],
        )
    )
    story.append(Spacer(1, 10))
    rows: list[list] = [["#", "SKU", "Description", "HS", "Qty", "Unit", "Unit price", "Amount"]]
    for line in invoice.lines:
        rows.append(
            [
                str(line.line_number),
                line.internal_sku or line.supplier_sku or "-",
                Paragraph(line.description or "-", styles["cell"]),
                line.hs_code or "-",
                format(line.quantity, "f"),
                line.uom,
                format(line.unit_price, "f"),
                format(line.line_amount, "f"),
            ]
        )
    story.append(
        _table(rows, [8 * mm, 24 * mm, 58 * mm, 18 * mm, 16 * mm, 12 * mm, 20 * mm, 18 * mm])
    )
    story.append(Spacer(1, 8))
    totals = [
        ["Subtotal", format(invoice.subtotal, "f")],
        ["Freight", format(invoice.freight_amount, "f")],
        ["Insurance", format(invoice.insurance_amount, "f")],
        ["Other charges", format(invoice.other_charges, "f")],
        ["Discount", format(invoice.discount_amount, "f")],
        [f"Total ({invoice.currency_code})", format(invoice.total_amount, "f")],
    ]
    story.append(KeepTogether(_table(totals, [130 * mm, 44 * mm])))
    if invoice.notes:
        story.append(Spacer(1, 8))
        story.append(Paragraph(invoice.notes, styles["meta"]))
    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def render_packing_list_pdf(packing: PackingList) -> bytes:
    styles = _styles()
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=20 * mm,
        title=f"Packing List {packing.packing_list_number}",
        author=BRAND,
    )
    story: list = _header_block(styles, "Packing List", packing.packing_list_number)
    story.append(
        _table(
            [
                ["Issue date", "Invoice reference", "Total packages", "Gross / net weight"],
                [
                    packing.issue_date.isoformat(),
                    packing.invoice_reference or "-",
                    format(packing.total_packages, "f"),
                    f"{format(packing.total_gross_weight, 'f')} / "
                    f"{format(packing.total_net_weight, 'f')} {packing.weight_unit}",
                ],
            ],
            [34 * mm, 48 * mm, 32 * mm, 60 * mm],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        _table(
            [
                ["Supplier", "Buyer"],
                [
                    Paragraph(
                        f"<b>{packing.supplier_name}</b><br/>{packing.supplier_address or ''}",
                        styles["body"],
                    ),
                    Paragraph(
                        f"<b>{packing.buyer_name}</b><br/>{packing.buyer_address or ''}",
                        styles["body"],
                    ),
                ],
            ],
            [87 * mm, 87 * mm],
        )
    )
    story.append(Spacer(1, 10))
    rows: list[list] = [
        ["#", "Package", "SKU", "Description", "Qty", "Pkgs", "Gross", "Net", "Dims"]
    ]
    for item in packing.items:
        rows.append(
            [
                str(item.line_number),
                item.package_id,
                item.internal_sku or "-",
                Paragraph(item.description or "-", styles["cell"]),
                f"{format(item.quantity, 'f')} {item.uom}",
                format(item.packages, "f"),
                format(item.gross_weight, "f") if item.gross_weight is not None else "-",
                format(item.net_weight, "f") if item.net_weight is not None else "-",
                item.dimensions or "-",
            ]
        )
    story.append(
        _table(
            rows,
            [7 * mm, 18 * mm, 20 * mm, 50 * mm, 20 * mm, 12 * mm, 15 * mm, 15 * mm, 17 * mm],
        )
    )
    if packing.notes:
        story.append(Spacer(1, 8))
        story.append(Paragraph(packing.notes, styles["meta"]))
    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def invoice_json(invoice: CommercialInvoice) -> dict:
    return {
        "invoice_number": invoice.invoice_number,
        "issue_date": invoice.issue_date.isoformat(),
        "currency": invoice.currency_code,
        "status": invoice.status,
        "supplier": {"name": invoice.supplier_name, "address": invoice.supplier_address},
        "buyer": {"name": invoice.buyer_name, "address": invoice.buyer_address},
        "incoterms": invoice.incoterms,
        "payment_terms": invoice.payment_terms,
        "country_of_origin": invoice.country_of_origin,
        "destination": invoice.destination,
        "lines": [
            {
                "line_number": line.line_number,
                "internal_sku": line.internal_sku,
                "supplier_sku": line.supplier_sku,
                "description": line.description,
                "hs_code": line.hs_code,
                "quantity": format(line.quantity, "f"),
                "uom": line.uom,
                "unit_price": format(line.unit_price, "f"),
                "line_amount": format(line.line_amount, "f"),
                "country_of_origin": line.country_of_origin,
            }
            for line in invoice.lines
        ],
        "totals": {
            "subtotal": format(invoice.subtotal, "f"),
            "freight": format(invoice.freight_amount, "f"),
            "insurance": format(invoice.insurance_amount, "f"),
            "other_charges": format(invoice.other_charges, "f"),
            "discount": format(invoice.discount_amount, "f"),
            "total": format(invoice.total_amount, "f"),
        },
        "notes": invoice.notes,
        "disclaimer": DISCLAIMER,
    }


def packing_list_json(packing: PackingList) -> dict:
    return {
        "packing_list_number": packing.packing_list_number,
        "issue_date": packing.issue_date.isoformat(),
        "invoice_reference": packing.invoice_reference,
        "status": packing.status,
        "supplier": {"name": packing.supplier_name, "address": packing.supplier_address},
        "buyer": {"name": packing.buyer_name, "address": packing.buyer_address},
        "items": [
            {
                "line_number": item.line_number,
                "package_id": item.package_id,
                "internal_sku": item.internal_sku,
                "description": item.description,
                "quantity": format(item.quantity, "f"),
                "uom": item.uom,
                "packages": format(item.packages, "f"),
                "gross_weight": format(item.gross_weight, "f") if item.gross_weight else None,
                "net_weight": format(item.net_weight, "f") if item.net_weight else None,
                "dimensions": item.dimensions,
            }
            for item in packing.items
        ],
        "totals": {
            "packages": format(packing.total_packages, "f"),
            "gross_weight": format(packing.total_gross_weight, "f"),
            "net_weight": format(packing.total_net_weight, "f"),
            "weight_unit": packing.weight_unit,
        },
        "notes": packing.notes,
        "disclaimer": DISCLAIMER,
    }


def invoice_csv(invoice: CommercialInvoice) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "line",
            "sku",
            "supplier_sku",
            "description",
            "hs_code",
            "quantity",
            "uom",
            "unit_price",
            "line_amount",
            "origin",
        ]
    )
    for line in invoice.lines:
        writer.writerow(
            [
                line.line_number,
                line.internal_sku or "",
                line.supplier_sku or "",
                line.description,
                line.hs_code or "",
                format(line.quantity, "f"),
                line.uom,
                format(line.unit_price, "f"),
                format(line.line_amount, "f"),
                line.country_of_origin or "",
            ]
        )
    writer.writerow([])
    writer.writerow(["subtotal", format(invoice.subtotal, "f")])
    writer.writerow(["total", format(invoice.total_amount, "f"), invoice.currency_code])
    return buffer.getvalue().encode()


def invoice_xlsx(invoice: CommercialInvoice) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Invoice"
    sheet.append(["Commercial Invoice", invoice.invoice_number])
    sheet.append(["Issue date", invoice.issue_date.isoformat(), "Currency", invoice.currency_code])
    sheet.append(["Supplier", invoice.supplier_name, "Buyer", invoice.buyer_name])
    sheet.append([])
    sheet.append(
        ["Line", "SKU", "Description", "HS", "Quantity", "UOM", "Unit price", "Amount", "Origin"]
    )
    for line in invoice.lines:
        sheet.append(
            [
                line.line_number,
                line.internal_sku or line.supplier_sku or "",
                line.description,
                line.hs_code or "",
                float(line.quantity),
                line.uom,
                float(line.unit_price),
                float(line.line_amount),
                line.country_of_origin or "",
            ]
        )
    sheet.append([])
    sheet.append(["Subtotal", float(invoice.subtotal)])
    sheet.append(["Total", float(invoice.total_amount), invoice.currency_code])
    sheet.append([DISCLAIMER])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def packing_list_xlsx(packing: PackingList) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Packing List"
    sheet.append(["Packing List", packing.packing_list_number])
    sheet.append(["Issue date", packing.issue_date.isoformat()])
    sheet.append(["Invoice reference", packing.invoice_reference or ""])
    sheet.append([])
    sheet.append(["Line", "Package", "SKU", "Description", "Qty", "Pkgs", "Gross", "Net", "Dims"])
    for item in packing.items:
        sheet.append(
            [
                item.line_number,
                item.package_id,
                item.internal_sku or "",
                item.description,
                float(item.quantity),
                float(item.packages),
                float(item.gross_weight) if item.gross_weight else None,
                float(item.net_weight) if item.net_weight else None,
                item.dimensions or "",
            ]
        )
    sheet.append([])
    sheet.append(["Total packages", float(packing.total_packages)])
    sheet.append(["Total gross", float(packing.total_gross_weight), packing.weight_unit])
    sheet.append(["Total net", float(packing.total_net_weight), packing.weight_unit])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_document(kind: str, record: object, fmt: str) -> tuple[bytes, str]:
    """Return (payload, content_type) for a generated document export."""
    if kind == "invoice":
        if fmt == "json":
            return json.dumps(invoice_json(record), indent=2).encode(), "application/json"
        if fmt == "csv":
            return invoice_csv(record), "text/csv"
        if fmt == "xlsx":
            return (
                invoice_xlsx(record),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        raise GenerationError("unsupported_format", f"format {fmt} is not supported for invoices")
    if fmt == "json":
        return json.dumps(packing_list_json(record), indent=2).encode(), "application/json"
    if fmt == "xlsx":
        return (
            packing_list_xlsx(record),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    raise GenerationError("unsupported_format", f"format {fmt} is not supported for packing lists")
