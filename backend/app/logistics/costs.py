"""Shipment cost lines, currency provenance and exact allocation across orders."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.logistics.shipments import (
    ShipmentError,
    audit_event,
    set_cost_total,
    shipment_items,
)
from backend.app.models import (
    Shipment,
    ShipmentCostAllocation,
    ShipmentCostLine,
)
from backend.app.procurement import fx
from backend.app.procurement.financial import quantize_money, to_decimal

COST_TYPES = {"freight", "insurance", "handling", "customs", "documentation", "other"}
ALLOCATION_METHODS = {"by_quantity", "by_value"}


def order_weights(db: Session, *, shipment: Shipment) -> list[tuple[uuid.UUID, Decimal]]:
    """Return (order_id, allocated quantity) pairs used to allocate a cost line."""
    weights: dict[uuid.UUID, Decimal] = {}
    for item in shipment_items(db, shipment=shipment):
        weights[item.order_id] = weights.get(item.order_id, Decimal("0")) + Decimal(
            str(item.quantity_allocated)
        )
    if not weights:
        raise ShipmentError("no_allocations", "shipment has no allocated order lines")
    return sorted(weights.items(), key=lambda pair: str(pair[0]))


def add_cost_line(
    db: Session,
    *,
    shipment: Shipment,
    payload: dict[str, Any],
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> ShipmentCostLine:
    """Persist a transport cost line with explicit rate provenance and allocate it."""
    cost_type = str(payload.get("cost_type") or "").lower()
    if cost_type not in COST_TYPES:
        raise ShipmentError(
            "invalid_cost_type", f"cost type must be one of {', '.join(sorted(COST_TYPES))}"
        )
    currency = str(payload.get("currency_code") or shipment.currency_code or "").upper()
    if currency not in {"USD", "HKD", "CNY"}:
        raise ShipmentError("unsupported_currency", "cost currency must be USD, HKD or CNY")
    amount = to_decimal(payload.get("amount"), field="amount")
    if amount < 0:
        raise ShipmentError("invalid_amount", "cost amount must not be negative")
    method = str(payload.get("allocation_method") or "by_quantity")
    if method not in ALLOCATION_METHODS:
        raise ShipmentError("invalid_allocation", "allocation method is not supported")
    base_currency = get_settings().procurement_base_currency
    sequence = (
        db.scalar(
            select(func.coalesce(func.max(ShipmentCostLine.sequence), 0)).where(
                ShipmentCostLine.organization_id == shipment.organization_id,
                ShipmentCostLine.shipment_id == shipment.id,
            )
        )
        or 0
    ) + 1
    rate: Decimal | None = None
    source: str | None = None
    effective: date | None = None
    base_amount: Decimal | None = quantize_money(amount, currency=currency)
    if currency != base_currency:
        converted, resolution = fx.convert(
            db, amount=amount, base=currency, quote=base_currency, on_date=date.today()
        )
        base_amount = converted
        rate = resolution.rate
        source = resolution.source
        effective = resolution.effective_date
    line = ShipmentCostLine(
        organization_id=shipment.organization_id,
        shipment_id=shipment.id,
        sequence=sequence,
        cost_type=cost_type,
        description=(payload.get("description") or None),
        amount=quantize_money(amount, currency=currency),
        currency_code=currency,
        base_currency=base_currency,
        exchange_rate=rate,
        rate_source=source,
        rate_effective_date=effective,
        base_amount=base_amount,
        allocation_method=method,
        provider_reference=(payload.get("provider_reference") or None),
        created_by_id=actor_id,
    )
    db.add(line)
    db.flush()
    allocate_cost(db, shipment=shipment, cost_line=line)
    if shipment.currency_code is None:
        shipment.currency_code = currency
    set_cost_total(db, shipment=shipment)
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.cost.added",
        entity_type="shipment_cost_line",
        entity_id=line.id,
        correlation_id=correlation_id,
        metadata={
            "cost_type": cost_type,
            "amount": str(line.amount),
            "currency": currency,
            "rate": str(rate) if rate is not None else None,
            "rate_source": source,
            "method": method,
        },
    )
    return line


def allocate_cost(
    db: Session, *, shipment: Shipment, cost_line: ShipmentCostLine
) -> list[ShipmentCostAllocation]:
    """Allocate a cost line across the shipment's orders so allocations sum exactly."""
    for row in db.scalars(
        select(ShipmentCostAllocation).where(
            ShipmentCostAllocation.organization_id == shipment.organization_id,
            ShipmentCostAllocation.cost_line_id == cost_line.id,
        )
    ).all():
        db.delete(row)
    db.flush()
    weights = order_weights(db, shipment=shipment)
    total_weight = sum(weight for _order, weight in weights)
    allocated = Decimal("0")
    rows: list[ShipmentCostAllocation] = []
    for index, (order_id, weight) in enumerate(weights):
        expected = quantize_money(
            cost_line.amount * weight / total_weight, currency=cost_line.currency_code
        )
        if index == len(weights) - 1:
            share = quantize_money(cost_line.amount - allocated, currency=cost_line.currency_code)
            adjustment = share - expected
        else:
            share = expected
            adjustment = Decimal("0")
        allocated += share
        row = ShipmentCostAllocation(
            organization_id=shipment.organization_id,
            cost_line_id=cost_line.id,
            order_id=order_id,
            basis_quantity=weight,
            basis_value=None,
            allocated_amount=share,
            rounding_adjustment=quantize_money(adjustment, currency=cost_line.currency_code),
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def reconcile_cost(db: Session, *, cost_line: ShipmentCostLine) -> dict[str, Any]:
    """Verify allocations reconcile exactly with the cost line amount."""
    allocated = db.scalar(
        select(func.coalesce(func.sum(ShipmentCostAllocation.allocated_amount), 0)).where(
            ShipmentCostAllocation.cost_line_id == cost_line.id
        )
    )
    allocated_amount = quantize_money(
        Decimal(str(allocated or 0)), currency=cost_line.currency_code
    )
    amount = quantize_money(cost_line.amount, currency=cost_line.currency_code)
    return {
        "amount": str(amount),
        "allocated": str(allocated_amount),
        "difference": str(amount - allocated_amount),
        "balanced": amount == allocated_amount,
    }


def cost_summary(db: Session, *, shipment: Shipment) -> dict[str, Any]:
    """Return cost lines, allocation per order and reconciliation state."""
    from backend.app.models import PurchaseOrder, ShipmentOrder

    lines = list(
        db.scalars(
            select(ShipmentCostLine)
            .where(
                ShipmentCostLine.organization_id == shipment.organization_id,
                ShipmentCostLine.shipment_id == shipment.id,
            )
            .order_by(ShipmentCostLine.sequence)
        ).all()
    )
    by_currency: dict[str, Decimal] = {}
    for line in lines:
        by_currency[line.currency_code] = (
            by_currency.get(line.currency_code, Decimal("0")) + line.amount
        )
    order_numbers = {
        str(order.id): order.order_number
        for order in db.scalars(
            select(PurchaseOrder)
            .join(
                ShipmentOrder,
                (ShipmentOrder.order_id == PurchaseOrder.id)
                & (ShipmentOrder.organization_id == PurchaseOrder.organization_id),
            )
            .where(
                ShipmentOrder.organization_id == shipment.organization_id,
                ShipmentOrder.shipment_id == shipment.id,
            )
        ).all()
    }
    per_order: dict[str, Decimal] = {}
    allocations = db.scalars(
        select(ShipmentCostAllocation)
        .join(
            ShipmentCostLine,
            (ShipmentCostLine.id == ShipmentCostAllocation.cost_line_id)
            & (ShipmentCostLine.organization_id == ShipmentCostAllocation.organization_id),
        )
        .where(
            ShipmentCostLine.organization_id == shipment.organization_id,
            ShipmentCostLine.shipment_id == shipment.id,
        )
    ).all()
    for allocation in allocations:
        key = str(allocation.order_id)
        per_order[key] = per_order.get(key, Decimal("0")) + allocation.allocated_amount
    currency = shipment.currency_code or "USD"
    return {
        "lines": [
            {
                "id": str(line.id),
                "sequence": line.sequence,
                "cost_type": line.cost_type,
                "amount": str(line.amount),
                "currency_code": line.currency_code,
                "exchange_rate": str(line.exchange_rate) if line.exchange_rate else None,
                "rate_source": line.rate_source,
                "rate_effective_date": (
                    line.rate_effective_date.isoformat() if line.rate_effective_date else None
                ),
                "base_amount": str(line.base_amount) if line.base_amount is not None else None,
                "allocation_method": line.allocation_method,
                "reconciliation": reconcile_cost(db, cost_line=line),
            }
            for line in lines
        ],
        "total": str(shipment.transport_cost),
        "by_currency": {code: str(amount) for code, amount in by_currency.items()},
        "per_order": [
            {
                "order_id": order_id,
                "order_number": order_numbers.get(order_id),
                "allocated": str(quantize_money(amount, currency=currency)),
            }
            for order_id, amount in per_order.items()
        ],
        "recorded_at_utc": datetime.now(UTC).isoformat(),
    }
