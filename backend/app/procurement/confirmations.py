"""Supplier confirmation ingestion and comparison against the approved snapshot."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    IntegrationConnection,
    PurchaseOrder,
    SupplierConfirmation,
    SupplierConfirmationLine,
    SupplierOrderRouting,
)
from backend.app.procurement import routing as routing_module
from backend.app.procurement.discrepancies import raise_discrepancy
from backend.app.procurement.financial import quantize_money, to_decimal
from backend.app.procurement.orders import OrderError
from backend.app.procurement.service import audit, utc_now


def _detect(db: Session, order: PurchaseOrder, confirmation: SupplierConfirmation) -> int:
    """Compare confirmed lines with the frozen snapshot and raise discrepancies."""
    snapshot = order.approved_snapshot or {}
    approved = {
        (line.get("supplier_sku") or line.get("internal_sku")): line
        for line in snapshot.get("lines", [])
    }
    detected = 0
    confirmed_skus: set[str] = set()
    for line in db.scalars(
        select(SupplierConfirmationLine)
        .where(
            SupplierConfirmationLine.organization_id == order.organization_id,
            SupplierConfirmationLine.confirmation_id == confirmation.id,
        )
        .order_by(SupplierConfirmationLine.line_number)
    ).all():
        key = line.supplier_sku or ""
        expected = approved.get(key)
        if expected is None:
            if raise_discrepancy(
                db,
                order=order,
                category="unexpected_line",
                severity="high",
                confirmed={"sku": key, "quantity": str(line.quantity)},
                supplier_sku=key,
                confirmation_id=confirmation.id,
            ):
                detected += 1
            continue
        confirmed_skus.add(key)
        expected_quantity = Decimal(str(expected["quantity"]))
        expected_price = Decimal(str(expected["unit_price"]))
        if line.quantity != expected_quantity:
            if raise_discrepancy(
                db,
                order=order,
                category="quantity_mismatch",
                severity="high",
                original={"quantity": str(expected_quantity)},
                confirmed={"quantity": str(line.quantity)},
                supplier_sku=key,
                confirmation_id=confirmation.id,
                difference=line.quantity - expected_quantity,
            ):
                detected += 1
        if line.unit_price != expected_price:
            delta = line.quantity * (line.unit_price - expected_price)
            if raise_discrepancy(
                db,
                order=order,
                category="price_mismatch",
                severity="blocking",
                original={"unit_price": str(expected_price)},
                confirmed={"unit_price": str(line.unit_price)},
                supplier_sku=key,
                confirmation_id=confirmation.id,
                difference=quantize_money(delta, currency=order.currency_code),
                requires_reapproval=True,
            ):
                detected += 1
        requested = snapshot.get("requested_delivery_date")
        if line.delivery_date and requested and line.delivery_date.isoformat() > requested:
            if raise_discrepancy(
                db,
                order=order,
                category="delivery_date_change",
                severity="medium",
                original={"requested": requested},
                confirmed={"confirmed": line.delivery_date.isoformat()},
                supplier_sku=key,
                confirmation_id=confirmation.id,
            ):
                detected += 1
    for key, expected in approved.items():
        if key in confirmed_skus:
            continue
        if raise_discrepancy(
            db,
            order=order,
            category="missing_line",
            severity="high" if confirmation.status == "complete" else "medium",
            original={"quantity": expected["quantity"]},
            supplier_sku=key,
            confirmation_id=confirmation.id,
        ):
            detected += 1
    if confirmation.currency_code and confirmation.currency_code != order.currency_code:
        if raise_discrepancy(
            db,
            order=order,
            category="currency_mismatch",
            severity="blocking",
            original={"currency": order.currency_code},
            confirmed={"currency": confirmation.currency_code},
            confirmation_id=confirmation.id,
            requires_reapproval=True,
        ):
            detected += 1
    return detected


def process_confirmation(
    db: Session,
    *,
    order: PurchaseOrder,
    routing: SupplierOrderRouting | None,
    payload: dict[str, Any],
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Persist a supplier confirmation, detect discrepancies and update the order state."""
    external_id = str(payload.get("external_confirmation_id") or "")
    if not external_id:
        raise OrderError("invalid_response_schema", "confirmation has no external identifier")
    status = str(payload.get("status") or "complete")
    if status not in {"complete", "partial", "rejected"}:
        raise OrderError("invalid_response_schema", "unknown confirmation status")
    version = int(payload.get("version") or 1)
    existing = db.scalar(
        select(SupplierConfirmation).where(
            SupplierConfirmation.organization_id == order.organization_id,
            SupplierConfirmation.order_id == order.id,
            SupplierConfirmation.external_confirmation_id == external_id,
        )
    )
    if existing is not None:
        raise_discrepancy(
            db,
            order=order,
            category="duplicate_confirmation",
            severity="low",
            confirmed={"confirmation_id": external_id, "version": version},
            confirmation_id=existing.id,
        )
        return {
            "confirmation_id": str(existing.id),
            "duplicate": True,
            "discrepancies": 0,
            "order_status": order.status,
        }
    newer = db.scalar(
        select(SupplierConfirmation).where(
            SupplierConfirmation.organization_id == order.organization_id,
            SupplierConfirmation.order_id == order.id,
            SupplierConfirmation.version > version,
        )
    )
    total_raw = payload.get("total")
    confirmation = SupplierConfirmation(
        organization_id=order.organization_id,
        order_id=order.id,
        routing_id=routing.id if routing else None,
        external_confirmation_id=external_id,
        po_revision=int(payload.get("po_revision") or order.revision),
        status=status,
        version=version,
        currency_code=(payload.get("currency") or None),
        total_amount=(
            to_decimal(total_raw, field="total") if total_raw not in (None, "") else None
        ),
        confirmed_delivery_date=(
            date.fromisoformat(str(payload["delivery_date"]))
            if payload.get("delivery_date")
            else None
        ),
        supplier_comments=(payload.get("comments") or None),
        payload=payload,
        received_at=utc_now(),
        processed_at=utc_now(),
    )
    db.add(confirmation)
    db.flush()
    for index, raw in enumerate(payload.get("lines") or [], start=1):
        quantity = to_decimal(raw.get("quantity"), field="quantity")
        unit_price = to_decimal(raw.get("unit_price"), field="unit_price")
        db.add(
            SupplierConfirmationLine(
                organization_id=order.organization_id,
                confirmation_id=confirmation.id,
                line_number=index,
                supplier_sku=(raw.get("supplier_sku") or raw.get("sku") or None),
                quantity=quantity,
                unit_price=unit_price,
                line_amount=quantize_money(quantity * unit_price, currency=order.currency_code),
                delivery_date=(
                    date.fromisoformat(str(raw["delivery_date"]))
                    if raw.get("delivery_date")
                    else None
                ),
                lead_days=int(raw["lead_days"]) if raw.get("lead_days") is not None else None,
            )
        )
    db.flush()
    detected = _detect(db, order, confirmation)
    if newer is not None:
        if raise_discrepancy(
            db,
            order=order,
            category="out_of_order_confirmation",
            severity="medium",
            original={"version": newer.version},
            confirmed={"version": version},
            confirmation_id=confirmation.id,
        ):
            detected += 1
    if status == "partial":
        order.status = "partially_confirmed"
    elif detected or status == "rejected":
        order.status = "discrepancy_detected"
    else:
        order.status = "confirmed"
        order.confirmed_at = utc_now()
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.confirmation.processed",
        entity_type="supplier_confirmation",
        entity_id=confirmation.id,
        correlation_id=correlation_id,
        metadata={
            "status": status,
            "order_status": order.status,
            "discrepancies": detected,
            "external_id": external_id,
        },
    )
    return {
        "confirmation_id": str(confirmation.id),
        "status": status,
        "order_status": order.status,
        "discrepancies": detected,
        "duplicate": False,
    }


def fetch_and_process(
    db: Session,
    *,
    order: PurchaseOrder,
    routing: SupplierOrderRouting,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any] | None:
    """Retrieve a supplier confirmation over HTTP and process it."""
    payload = routing_module.fetch_confirmation(
        db,
        order=order,
        routing=routing,
        connection=connection,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
    if payload is None:
        return None
    return process_confirmation(
        db,
        order=order,
        routing=routing,
        payload=payload,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
