"""Shared procurement helpers: numbering, audit, payload normalisation and snapshots."""

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import ProcurementCounter, PurchaseOrder, PurchaseOrderLine
from backend.app.procurement.financial import (
    QUANTITY_SCALE,
    FinancialRuleError,
    compute_totals,
    line_amount,
    quantize_money,
    to_decimal,
)
from backend.app.services.audit import record


def utc_now() -> datetime:
    return datetime.now(UTC)


def next_number(db: Session, *, organization_id: uuid.UUID, kind: str, prefix: str) -> str:
    """Allocate a readable identifier with a row lock so concurrent callers cannot collide."""
    query = select(ProcurementCounter).where(
        ProcurementCounter.organization_id == organization_id,
        ProcurementCounter.kind == kind,
    )
    counter = db.scalar(query.with_for_update())
    if counter is None:
        db.add(ProcurementCounter(organization_id=organization_id, kind=kind, last_value=0))
        db.flush()
        counter = db.scalar(query.with_for_update())
    counter.last_value += 1
    counter.updated_at = utc_now()
    db.flush()
    return f"{prefix}-{utc_now().year}-{counter.last_value:06d}"


def audit(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    correlation_id: str | None,
    outcome: str = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    record(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        correlation_id=correlation_id or "procurement",
        outcome=outcome,
        metadata_safe=metadata or {},
    )


def normalise_lines(payload_lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and enrich incoming line payloads with computed monetary values."""
    if not payload_lines:
        raise FinancialRuleError("empty_order", "at least one line is required")
    prepared: list[dict[str, Any]] = []
    seen: set[int] = set()
    for index, raw in enumerate(payload_lines, start=1):
        number = int(raw.get("line_number") or index)
        if number in seen:
            raise FinancialRuleError("duplicate_line", f"line number {number} is duplicated")
        seen.add(number)
        description = str(raw.get("description") or "").strip()
        if not description:
            raise FinancialRuleError("missing_description", "line description is required")
        uom = str(raw.get("uom") or "").strip().upper()
        if not uom:
            raise FinancialRuleError("missing_unit", "line unit of measure is required")
        quantity = to_decimal(raw.get("quantity"), field="quantity").quantize(QUANTITY_SCALE)
        unit_price = to_decimal(raw.get("unit_price"), field="unit_price")
        discount_percent = to_decimal(
            raw.get("discount_percent") or "0", field="discount_percent"
        ).quantize(Decimal("0.01"))
        if discount_percent < 0 or discount_percent > 100:
            raise FinancialRuleError("invalid_discount", "discount percent must be 0..100")
        gross, discount, net = line_amount(quantity, unit_price, discount_percent)
        prepared.append(
            {
                "line_number": number,
                "product_id": raw.get("product_id"),
                "supplier_product_id": raw.get("supplier_product_id"),
                "internal_sku": raw.get("internal_sku") or None,
                "supplier_sku": raw.get("supplier_sku") or None,
                "description": description[:500],
                "quantity": quantity,
                "uom": uom[:20],
                "unit_price": unit_price,
                "discount_percent": discount_percent,
                "discount_amount": discount,
                "line_amount": net,
                "gross_amount": gross,
            }
        )
    return sorted(prepared, key=lambda item: item["line_number"])


def charge_amount(payload: dict[str, Any] | None) -> Decimal:
    value = (payload or {}).get("charges")
    if value in (None, ""):
        return Decimal("0")
    return to_decimal(value, field="charges")


def apply_totals(order: PurchaseOrder, prepared: list[dict[str, Any]], charges: Decimal) -> None:
    totals = compute_totals(prepared, charges=charges)
    order.subtotal = totals["subtotal"]
    order.discount_total = totals["discount_total"]
    order.charges_total = totals["charges_total"]
    order.total_amount = quantize_money(totals["total_amount"], currency=order.currency_code)


def parse_date(value: object) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def order_snapshot(order: PurchaseOrder, lines: list[PurchaseOrderLine]) -> dict[str, Any]:
    """Immutable approved snapshot used for routing, confirmations and documents."""
    return {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "revision": order.revision,
        "status": order.status,
        "supplier_id": str(order.supplier_id),
        "currency": order.currency_code,
        "order_date": order.order_date.isoformat(),
        "requested_delivery_date": (
            order.requested_delivery_date.isoformat() if order.requested_delivery_date else None
        ),
        "payment_terms": order.payment_terms,
        "incoterms": order.incoterms,
        "shipping_destination": order.shipping_destination,
        "subtotal": str(order.subtotal),
        "discount_total": str(order.discount_total),
        "charges_total": str(order.charges_total),
        "total_amount": str(order.total_amount),
        "base_currency": order.base_currency,
        "fx_rate_to_base": str(order.fx_rate_to_base) if order.fx_rate_to_base else None,
        "fx_rate_date": order.fx_rate_date.isoformat() if order.fx_rate_date else None,
        "normalized_total": (
            str(order.normalized_total) if order.normalized_total is not None else None
        ),
        "approved_at_utc": utc_now().isoformat(),
        "lines": [
            {
                "line_id": str(line.id),
                "line_number": line.line_number,
                "internal_sku": line.internal_sku,
                "supplier_sku": line.supplier_sku,
                "description": line.description,
                "quantity": str(line.quantity),
                "uom": line.uom,
                "unit_price": str(line.unit_price),
                "discount_percent": str(line.discount_percent),
                "discount_amount": str(line.discount_amount),
                "line_amount": str(line.line_amount),
            }
            for line in sorted(lines, key=lambda item: item.line_number)
        ],
    }


def snapshot_checksum(snapshot: dict[str, Any]) -> str:
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def line_models(order: PurchaseOrder, prepared: list[dict[str, Any]]) -> list[PurchaseOrderLine]:
    """Build ORM line entities from validated payload lines."""
    return [
        PurchaseOrderLine(
            organization_id=order.organization_id,
            order_id=order.id,
            line_number=item["line_number"],
            product_id=item["product_id"],
            supplier_product_id=item["supplier_product_id"],
            internal_sku=item["internal_sku"],
            supplier_sku=item["supplier_sku"],
            description=item["description"],
            quantity=item["quantity"],
            uom=item["uom"],
            unit_price=item["unit_price"],
            discount_percent=item["discount_percent"],
            discount_amount=item["discount_amount"],
            line_amount=item["line_amount"],
        )
        for item in prepared
    ]
