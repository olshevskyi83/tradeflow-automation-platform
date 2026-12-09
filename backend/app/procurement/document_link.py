"""Purchase-order to trade-document association, listing and audit."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Document, PurchaseOrder, PurchaseOrderDocument, Supplier
from backend.app.procurement.discrepancies import raise_discrepancy
from backend.app.procurement.document_compare import compare
from backend.app.procurement.orders import OrderError
from backend.app.procurement.service import audit, utc_now

LINK_TYPES = (
    "supplier_quotation",
    "commercial_invoice",
    "proforma_invoice",
    "packing_list",
    "generated_purchase_order",
    "other",
)


def link_document(
    db: Session,
    *,
    order: PurchaseOrder,
    document: Document,
    link_type: str,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> PurchaseOrderDocument:
    """Associate an existing trade document with an approved order and compare its data."""
    if link_type not in LINK_TYPES:
        raise OrderError("invalid_link_type", f"link type must be one of {', '.join(LINK_TYPES)}")
    if document.organization_id != order.organization_id:
        raise OrderError("document_not_found", "document does not belong to this organization")
    if order.approved_snapshot is None:
        raise OrderError("order_not_approved", "documents can only be associated after approval")
    existing = db.scalar(
        select(PurchaseOrderDocument).where(
            PurchaseOrderDocument.organization_id == order.organization_id,
            PurchaseOrderDocument.order_id == order.id,
            PurchaseOrderDocument.document_id == document.id,
        )
    )
    if existing is not None:
        return existing
    result = compare(db, order=order, document=document)
    link = PurchaseOrderDocument(
        organization_id=order.organization_id,
        order_id=order.id,
        document_id=document.id,
        link_type=link_type,
        status="discrepancies" if result["blocking_count"] else "verified",
        supplier_match=bool(result["supplier_match"]),
        comparison=result,
        document_checksum=document.sha256,
        linked_by_id=actor_id,
        verified_by_id=actor_id if not result["blocking_count"] else None,
        verified_at=utc_now() if not result["blocking_count"] else None,
    )
    db.add(link)
    db.flush()
    for finding in result["findings"]:
        if finding["severity"] not in {"high", "blocking"}:
            continue
        raise_discrepancy(
            db,
            order=order,
            category="terms_change",
            severity=finding["severity"],
            original={"code": finding["code"], "document_id": str(document.id)},
            confirmed={
                key: value for key, value in finding.items() if key in {"expected", "found", "sku"}
            },
        )
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.document_linked",
        entity_type="purchase_order_document",
        entity_id=link.id,
        correlation_id=correlation_id,
        metadata={
            "document_id": str(document.id),
            "link_type": link_type,
            "status": link.status,
            "findings": len(result["findings"]),
            "document_checksum": document.sha256,
        },
    )
    return link


def list_links(db: Session, *, order: PurchaseOrder) -> list[dict[str, Any]]:
    """Return associated documents with their comparison status and provenance."""
    rows = db.scalars(
        select(PurchaseOrderDocument)
        .where(
            PurchaseOrderDocument.organization_id == order.organization_id,
            PurchaseOrderDocument.order_id == order.id,
        )
        .order_by(PurchaseOrderDocument.created_at)
    ).all()
    output: list[dict[str, Any]] = []
    for row in rows:
        document = db.get(Document, row.document_id)
        supplier = (
            db.get(Supplier, document.supplier_id)
            if document is not None and document.supplier_id
            else None
        )
        output.append(
            {
                "id": row.id,
                "document_id": row.document_id,
                "filename": document.filename if document else None,
                "document_type": document.document_type if document else None,
                "supplier_name": supplier.name if supplier else None,
                "link_type": row.link_type,
                "status": row.status,
                "supplier_match": row.supplier_match,
                "comparison": row.comparison,
                "document_checksum": row.document_checksum,
                "verified_at": row.verified_at.isoformat() if row.verified_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return output
