"""Shipment creation, purchase-order allocation and lifecycle transitions."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.logistics.state import (
    ShipmentStateError,
    require_cancellable,
    require_transition,
)
from backend.app.models import (
    ProcurementCounter,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentItem,
    ShipmentOrder,
    ShipmentStatusEvent,
)
from backend.app.procurement.financial import quantize_money
from backend.app.services.audit import record

MODES = {"ocean", "road", "rail", "air"}
SHIPPABLE_STATUSES = {
    "confirmed",
    "partially_confirmed",
    "in_fulfillment",
    "ready_for_shipment",
}


class ShipmentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def audit_event(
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
        correlation_id=correlation_id or "logistics",
        outcome=outcome,
        metadata_safe=metadata or {},
    )


def next_shipment_number(db: Session, *, organization_id: uuid.UUID) -> str:
    """Allocate the next shipment number with a race-safe counter increment."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    db.execute(
        pg_insert(ProcurementCounter)
        .values(organization_id=organization_id, kind="shipment", last_value=0)
        .on_conflict_do_nothing(index_elements=["organization_id", "kind"])
    )
    counter = db.scalar(
        select(ProcurementCounter)
        .where(
            ProcurementCounter.organization_id == organization_id,
            ProcurementCounter.kind == "shipment",
        )
        .with_for_update()
    )
    if counter is None:  # pragma: no cover - defensive guard
        raise ShipmentError("counter_unavailable", "shipment counter could not be allocated")
    counter.last_value += 1
    counter.updated_at = datetime.now(UTC)
    db.flush()
    return f"SHP-{datetime.now(UTC).year}-{counter.last_value:06d}"


def allocated_quantity(db: Session, *, order_line_id: uuid.UUID) -> Decimal:
    """Total quantity already allocated to shipments for one purchase-order line."""
    total = db.scalar(
        select(func.coalesce(func.sum(ShipmentItem.quantity_allocated), 0)).where(
            ShipmentItem.order_line_id == order_line_id
        )
    )
    return Decimal(str(total or 0))


def order_line(
    db: Session,
    *,
    organization_id: uuid.UUID,
    order_id: uuid.UUID,
    line_id: uuid.UUID,
    for_update: bool = False,
) -> PurchaseOrderLine:
    query = select(PurchaseOrderLine).where(
        PurchaseOrderLine.organization_id == organization_id,
        PurchaseOrderLine.order_id == order_id,
        PurchaseOrderLine.id == line_id,
    )
    if for_update:
        query = query.with_for_update()
    line = db.scalar(query)
    if line is None:
        raise ShipmentError("order_line_not_found", "purchase order line was not found")
    return line


def shippable_quantity(db: Session, *, line: PurchaseOrderLine) -> Decimal:
    """Quantity still available for shipment: confirmed (or ordered) minus allocated."""
    confirmed = (
        Decimal(str(line.confirmed_quantity))
        if line.confirmed_quantity is not None
        else Decimal(str(line.quantity))
    )
    return confirmed - allocated_quantity(db, order_line_id=line.id)


def parse_date(value: object) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def create_shipment(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> Shipment:
    """Create a shipment from one or more confirmed purchase orders with quantity allocation."""
    mode = str(payload.get("mode") or "").lower()
    if mode not in MODES:
        raise ShipmentError("invalid_mode", f"mode must be one of {', '.join(sorted(MODES))}")
    order_ids = [uuid.UUID(str(value)) for value in payload.get("order_ids") or []]
    if not order_ids:
        raise ShipmentError("missing_orders", "at least one purchase order is required")
    orders: list[PurchaseOrder] = []
    for order_id in dict.fromkeys(order_ids):
        order = db.scalar(
            select(PurchaseOrder).where(
                PurchaseOrder.organization_id == organization_id,
                PurchaseOrder.id == order_id,
            )
        )
        if order is None:
            raise ShipmentError("order_not_found", "purchase order was not found")
        if order.status not in SHIPPABLE_STATUSES:
            raise ShipmentError(
                "order_not_shippable",
                f"order {order.order_number} is {order.status} and cannot be shipped",
            )
        orders.append(order)
    if len({order.supplier_id for order in orders}) > 1:
        raise ShipmentError(
            "mixed_suppliers", "a shipment may only consolidate orders from one supplier"
        )
    allocations = payload.get("lines") or []
    if not allocations:
        raise ShipmentError("missing_allocation", "at least one allocation line is required")
    linked_ids = {order.id for order in orders}
    carrier_name = payload.get("carrier_name") or None
    carrier_connection_id = payload.get("carrier_connection_id") or None
    if carrier_connection_id is not None and not carrier_name:
        from backend.app.models import IntegrationConnection

        connection = db.scalar(
            select(IntegrationConnection).where(
                IntegrationConnection.organization_id == organization_id,
                IntegrationConnection.id == carrier_connection_id,
            )
        )
        if connection is None:
            raise ShipmentError("carrier_connection_not_found", "carrier connection was not found")
        carrier_name = connection.name or connection.partner_id
    shipment = Shipment(
        organization_id=organization_id,
        shipment_number=next_shipment_number(db, organization_id=organization_id),
        external_reference=payload.get("external_reference") or None,
        status="draft",
        mode=mode,
        supplier_id=orders[0].supplier_id,
        buyer_id=payload.get("buyer_id") or orders[0].buyer_id,
        carrier_connection_id=carrier_connection_id,
        carrier_name=carrier_name,
        origin_location=payload.get("origin_location") or None,
        destination_location=payload.get("destination_location") or None,
        incoterms=payload.get("incoterms") or orders[0].incoterms,
        tracking_number=payload.get("tracking_number") or None,
        container_number=payload.get("container_number") or None,
        bill_of_lading=payload.get("bill_of_lading") or None,
        air_waybill=payload.get("airway_bill") or payload.get("air_waybill") or None,
        package_count=payload.get("package_count"),
        currency_code=payload.get("currency_code") or orders[0].currency_code,
        notes=payload.get("notes") or None,
        created_by_id=actor_id,
        planned_departure=parse_date(payload.get("planned_departure")),
        planned_arrival=parse_date(payload.get("planned_arrival")),
        estimated_delivery=parse_date(payload.get("estimated_delivery")),
    )
    db.add(shipment)
    db.flush()
    for order in orders:
        db.add(
            ShipmentOrder(
                organization_id=organization_id, shipment_id=shipment.id, order_id=order.id
            )
        )
    ordered_allocations = sorted(allocations, key=lambda item: str(item.get("order_line_id")))
    for index, allocation in enumerate(ordered_allocations, start=1):
        order_id = uuid.UUID(str(allocation.get("order_id")))
        line = order_line(
            db,
            organization_id=organization_id,
            order_id=order_id,
            line_id=uuid.UUID(str(allocation.get("order_line_id"))),
            for_update=True,
        )
        if line.order_id not in linked_ids:
            raise ShipmentError("line_not_in_shipment", "allocation line is not in a linked order")
        quantity = Decimal(str(allocation.get("quantity")))
        if quantity <= 0:
            raise ShipmentError("invalid_quantity", "allocated quantity must be greater than zero")
        available = shippable_quantity(db, line=line)
        if quantity > available:
            raise ShipmentError(
                "quantity_exceeds_confirmed",
                f"line {index} allocates {quantity} but only {available} is available",
            )
        db.add(
            ShipmentItem(
                organization_id=organization_id,
                shipment_id=shipment.id,
                order_id=line.order_id,
                order_line_id=line.id,
                supplier_sku=line.supplier_sku,
                description=line.description,
                uom=line.uom,
                quantity_allocated=quantity,
                package_count=allocation.get("package_count"),
            )
        )
    db.flush()
    status_event(
        db,
        shipment=shipment,
        status="draft",
        source="manual",
        actor_id=actor_id,
        note="Shipment created",
        occurred_at=datetime.now(UTC),
    )
    audit_event(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="logistics.shipment.created",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={
            "shipment_number": shipment.shipment_number,
            "orders": [order.order_number for order in orders],
            "lines": len(allocations),
        },
    )
    return shipment


def status_event(
    db: Session,
    *,
    shipment: Shipment,
    status: str,
    source: str,
    actor_id: uuid.UUID | None,
    note: str | None,
    occurred_at: datetime,
    location: str | None = None,
    detail: dict[str, Any] | None = None,
) -> ShipmentStatusEvent:
    sequence = (
        db.scalar(
            select(func.coalesce(func.max(ShipmentStatusEvent.sequence), 0)).where(
                ShipmentStatusEvent.shipment_id == shipment.id
            )
        )
        or 0
    ) + 1
    event = ShipmentStatusEvent(
        organization_id=shipment.organization_id,
        shipment_id=shipment.id,
        sequence=int(sequence),
        status=status,
        previous_status=shipment.status if status != shipment.status else None,
        source=source,
        occurred_at=occurred_at,
        location=location,
        note=note,
        actor_id=actor_id,
        detail=detail or {},
    )
    db.add(event)
    return event


def transition(
    db: Session,
    *,
    shipment: Shipment,
    target: str,
    actor_id: uuid.UUID | None,
    note: str | None = None,
    occurred_at: datetime | None = None,
    location: str | None = None,
    source: str = "manual",
    correlation_id: str | None = None,
) -> Shipment:
    """Apply one authorized shipment transition and record history plus audit."""
    try:
        require_transition(shipment.status, target)
    except ShipmentStateError as exc:
        raise ShipmentError(exc.code, exc.message) from exc
    previous = shipment.status
    shipment.status = target
    moment = occurred_at or datetime.now(UTC)
    if target == "delivered":
        shipment.delivered_at = moment
        if shipment.actual_arrival is None:
            shipment.actual_arrival = moment.date()
    if target in {"in_transit", "picked_up"} and shipment.actual_departure is None:
        shipment.actual_departure = moment.date()
    status_event(
        db,
        shipment=shipment,
        status=target,
        source=source,
        actor_id=actor_id,
        note=note,
        occurred_at=moment,
        location=location,
    )
    db.flush()
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.shipment.transitioned",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={"from": previous, "to": target, "source": source},
    )
    return shipment


def cancel_shipment(
    db: Session,
    *,
    shipment: Shipment,
    actor_id: uuid.UUID | None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> Shipment:
    try:
        require_cancellable(shipment.status)
    except ShipmentStateError as exc:
        raise ShipmentError(exc.code, exc.message) from exc
    previous = shipment.status
    shipment.status = "cancelled"
    shipment.cancelled_at = datetime.now(UTC)
    status_event(
        db,
        shipment=shipment,
        status="cancelled",
        source="manual",
        actor_id=actor_id,
        note=(reason or "Shipment cancelled")[:500],
        occurred_at=datetime.now(UTC),
    )
    db.flush()
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.shipment.cancelled",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={"from": previous, "reason": (reason or "")[:200]},
    )
    return shipment


def shipment_items(db: Session, *, shipment: Shipment) -> list[ShipmentItem]:
    return list(
        db.scalars(
            select(ShipmentItem)
            .where(
                ShipmentItem.organization_id == shipment.organization_id,
                ShipmentItem.shipment_id == shipment.id,
            )
            .order_by(ShipmentItem.created_at)
        ).all()
    )


def shipment_orders(db: Session, *, shipment: Shipment) -> list[PurchaseOrder]:
    return list(
        db.scalars(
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
            .order_by(PurchaseOrder.order_number)
        ).all()
    )


def set_cost_total(db: Session, *, shipment: Shipment) -> Decimal:
    """Recompute the shipment transport cost from its cost lines."""
    from backend.app.models import ShipmentCostLine

    total = db.scalar(
        select(func.coalesce(func.sum(ShipmentCostLine.amount), 0)).where(
            ShipmentCostLine.organization_id == shipment.organization_id,
            ShipmentCostLine.shipment_id == shipment.id,
        )
    )
    shipment.transport_cost = quantize_money(
        Decimal(str(total or 0)), currency=shipment.currency_code or "USD"
    )
    db.flush()
    return shipment.transport_cost
