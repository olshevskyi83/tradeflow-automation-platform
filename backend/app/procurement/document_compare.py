"""Compare extracted trade-document data with an approved purchase-order snapshot."""

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    Document,
    DocumentExtraction,
    ExtractedField,
    ExtractedLineItem,
    PurchaseOrder,
)
from backend.app.procurement.financial import quantize_money
from backend.app.procurement.service import utc_now


def extraction(db: Session, document: Document) -> DocumentExtraction | None:
    return db.scalar(
        select(DocumentExtraction)
        .where(
            DocumentExtraction.organization_id == document.organization_id,
            DocumentExtraction.document_id == document.id,
        )
        .order_by(DocumentExtraction.revision.desc())
    )


def field_values(db: Session, row: DocumentExtraction | None) -> dict[str, str]:
    if row is None:
        return {}
    fields = db.scalars(
        select(ExtractedField).where(
            ExtractedField.organization_id == row.organization_id,
            ExtractedField.extraction_id == row.id,
        )
    ).all()
    return {item.field_name: item.normalized_value for item in fields if item.normalized_value}


def _finding(code: str, severity: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, **extra}


def compare(db: Session, *, order: PurchaseOrder, document: Document) -> dict[str, Any]:
    """Return findings for PO reference, supplier, SKU, quantity, price, currency and total."""
    snapshot = order.approved_snapshot or {}
    approved = {
        (line.get("supplier_sku") or line.get("internal_sku")): line
        for line in snapshot.get("lines", [])
    }
    findings: list[dict[str, Any]] = []
    row = extraction(db, document)
    fields = field_values(db, row)
    if row is None:
        findings.append(_finding("no_extracted_data", "medium", detail="no extraction"))
    reference = fields.get("po_number") or fields.get("purchase_order_number")
    if not reference or order.order_number not in reference:
        findings.append(
            _finding(
                "missing_purchase_order_reference",
                "high",
                expected=order.order_number,
                found=reference,
            )
        )
    supplier_match = document.supplier_id == order.supplier_id
    if not supplier_match:
        findings.append(
            _finding(
                "supplier_mismatch",
                "blocking",
                expected=str(order.supplier_id),
                found=str(document.supplier_id) if document.supplier_id else None,
            )
        )
    items: list[ExtractedLineItem] = []
    if row is not None:
        items = list(
            db.scalars(
                select(ExtractedLineItem)
                .where(
                    ExtractedLineItem.organization_id == row.organization_id,
                    ExtractedLineItem.extraction_id == row.id,
                )
                .order_by(ExtractedLineItem.line_number)
            ).all()
        )
    seen: set[str] = set()
    document_total = Decimal("0")
    for item in items:
        key = item.supplier_sku or item.internal_sku or ""
        expected = approved.get(key)
        if expected is None:
            findings.append(_finding("unknown_sku", "high", sku=key))
            continue
        seen.add(key)
        if item.currency_code and item.currency_code != order.currency_code:
            findings.append(
                _finding(
                    "currency_mismatch",
                    "blocking",
                    sku=key,
                    expected=order.currency_code,
                    found=item.currency_code,
                )
            )
        if item.quantity is not None and Decimal(str(expected["quantity"])) != item.quantity:
            findings.append(
                _finding(
                    "quantity_mismatch",
                    "high",
                    sku=key,
                    expected=expected["quantity"],
                    found=str(item.quantity),
                )
            )
        if item.unit_price is not None and Decimal(str(expected["unit_price"])) != item.unit_price:
            findings.append(
                _finding(
                    "unit_price_mismatch",
                    "blocking",
                    sku=key,
                    expected=expected["unit_price"],
                    found=str(item.unit_price),
                )
            )
        if item.line_amount is not None:
            document_total += item.line_amount
    if items:
        for key in approved:
            if key not in seen:
                findings.append(_finding("missing_sku", "medium", sku=key))
    stated = fields.get("total_amount") or fields.get("invoice_total")
    if stated:
        try:
            stated_total: Decimal | None = Decimal(stated)
        except ArithmeticError:
            stated_total = None
        order_total = Decimal(str(snapshot.get("total_amount", order.total_amount)))
        if stated_total is not None and quantize_money(
            stated_total, currency=order.currency_code
        ) != quantize_money(order_total, currency=order.currency_code):
            findings.append(
                _finding(
                    "invoice_total_mismatch",
                    "high",
                    expected=str(order_total),
                    found=str(stated_total),
                )
            )
    blocking = [item for item in findings if item["severity"] in {"high", "blocking"}]
    return {
        "findings": findings,
        "blocking_count": len(blocking),
        "supplier_match": supplier_match,
        "extraction_revision": row.revision if row else None,
        "document_total": str(document_total) if items else None,
        "checked_at_utc": utc_now().isoformat(),
    }
