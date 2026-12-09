"""Purchase-order document generation: JSON, CSV and PDF exports with checksums."""

import csv
import hashlib
import io
import json
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from backend.app.models import PurchaseOrder, Supplier
from backend.app.procurement.orders import order_lines
from backend.app.procurement.service import audit, order_snapshot, utc_now


def order_document_data(db: Session, order: PurchaseOrder) -> dict[str, Any]:
    """Structured export built from the approved snapshot, never recomputed."""
    snapshot = order.approved_snapshot or order_snapshot(order, order_lines(db, order))
    supplier: Supplier | None = db.get(Supplier, order.supplier_id)
    return {
        "schema_version": "1.0",
        "synthetic": True,
        "synthetic_notice": (
            "Reference document generated locally. Not transmitted to a live supplier."
        ),
        "document_type": "purchase_order",
        "order_number": snapshot["order_number"],
        "revision": snapshot["revision"],
        "issue_date": snapshot["order_date"],
        "currency": snapshot["currency"],
        "supplier": {
            "id": str(snapshot["supplier_id"]),
            "name": supplier.name if supplier else "unknown",
            "external_id": supplier.external_id if supplier else None,
        },
        "commercial_terms": {
            "payment_terms": snapshot["payment_terms"],
            "incoterms": snapshot["incoterms"],
            "requested_delivery_date": snapshot["requested_delivery_date"],
            "shipping_destination": snapshot["shipping_destination"],
        },
        "lines": snapshot["lines"],
        "totals": {
            "subtotal": snapshot["subtotal"],
            "discount_total": snapshot["discount_total"],
            "charges_total": snapshot["charges_total"],
            "total_amount": snapshot["total_amount"],
        },
        "approved_at_utc": snapshot["approved_at_utc"],
        "generated_at_utc": utc_now().isoformat(),
        "snapshot_checksum": hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }


def export_json(db: Session, order: PurchaseOrder) -> tuple[bytes, str]:
    payload = json.dumps(order_document_data(db, order), indent=2, sort_keys=True).encode()
    return payload, hashlib.sha256(payload).hexdigest()


def export_csv(db: Session, order: PurchaseOrder) -> tuple[bytes, str]:
    data = order_document_data(db, order)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "line",
            "internal_sku",
            "supplier_sku",
            "description",
            "quantity",
            "uom",
            "unit_price",
            "discount",
            "line_amount",
            "currency",
        ]
    )
    for line in data["lines"]:
        writer.writerow(
            [
                line["line_number"],
                line["internal_sku"],
                line["supplier_sku"],
                line["description"],
                line["quantity"],
                line["uom"],
                line["unit_price"],
                line["discount_amount"],
                line["line_amount"],
                data["currency"],
            ]
        )
    writer.writerow([])
    for key, value in data["totals"].items():
        writer.writerow([key, value])
    payload = buffer.getvalue().encode()
    return payload, hashlib.sha256(payload).hexdigest()


def record_generation(
    db: Session,
    *,
    order: PurchaseOrder,
    fmt: str,
    checksum: str,
    size_bytes: int,
    pages: int | None,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> None:
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.document_generated",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={
            "format": fmt,
            "checksum": checksum,
            "size_bytes": size_bytes,
            "pages": pages,
            "synthetic": True,
        },
    )


def line_totals(db: Session, order: PurchaseOrder) -> list[dict[str, str]]:
    return [
        {"line_number": str(line.line_number), "amount": str(Decimal(line.line_amount))}
        for line in order_lines(db, order)
    ]
