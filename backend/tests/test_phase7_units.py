"""Phase 7 unit tests: state machine, allocation, tracking and cost reconciliation."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.logistics import costs, shipments, tracking
from backend.app.logistics.state import (
    ShipmentStateError,
    can_transition,
    normalize_event_code,
    require_cancellable,
)
from backend.app.models import (
    ExchangeRate,
    LogisticsDiscrepancy,
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentCostLine,
    ShipmentTrackingEvent,
    Supplier,
)

PASSWORD = "Strong!TestPassword123"


def confirmed_order_rows(
    db: Session, organization_id: uuid.UUID, quantity: str = "10"
) -> tuple[PurchaseOrder, PurchaseOrderLine]:
    """Persist a confirmed order and one confirmed line without the procurement workflow."""
    supplier = Supplier(
        organization_id=organization_id,
        name=f"Logistics supplier {uuid.uuid4().hex[:6]}",
        external_id=f"SUP7-{uuid.uuid4().hex[:6]}",
        country="HK",
        currency_code="USD",
        active=True,
    )
    product = Product(
        organization_id=organization_id,
        sku=f"P7-{uuid.uuid4().hex[:6]}",
        description="Shipped assembly",
        unit="PCS",
        active=True,
    )
    db.add_all([supplier, product])
    db.flush()
    order = PurchaseOrder(
        organization_id=organization_id,
        order_number=f"PO-P7-{uuid.uuid4().hex[:6]}",
        supplier_id=supplier.id,
        status="confirmed",
        currency_code="USD",
        order_date=date.today(),
        subtotal=Decimal("0"),
        discount_total=Decimal("0"),
        charges_total=Decimal("0"),
        total_amount=Decimal("0"),
        incoterms="FOB",
        revision=1,
    )
    db.add(order)
    db.flush()
    line = PurchaseOrderLine(
        organization_id=organization_id,
        order_id=order.id,
        line_number=1,
        product_id=product.id,
        supplier_sku="SUP-SKU-1",
        internal_sku=product.sku,
        description="Shipped assembly",
        quantity=Decimal(quantity),
        confirmed_quantity=Decimal(quantity),
        uom="PCS",
        unit_price=Decimal("25"),
        discount_percent=Decimal("0"),
        line_amount=Decimal("25"),
        discount_amount=Decimal("0"),
    )
    db.add(line)
    db.flush()
    return order, line


def create_test_shipment(
    db: Session,
    organization_id: uuid.UUID,
    order: PurchaseOrder,
    line: PurchaseOrderLine,
    quantity: str = "4",
    **extra: object,
) -> Shipment:
    payload = {
        "mode": "ocean",
        "order_ids": [str(order.id)],
        "lines": [
            {
                "order_id": str(order.id),
                "order_line_id": str(line.id),
                "quantity": quantity,
            }
        ],
        **extra,
    }
    return shipments.create_shipment(
        db, organization_id=organization_id, actor_id=None, payload=payload
    )


def test_state_machine_allows_expected_transitions() -> None:
    assert can_transition("draft", "booked")
    assert can_transition("in_transit", "customs_clearance")
    assert can_transition("out_for_delivery", "delivered")
    assert not can_transition("delivered", "in_transit")
    assert not can_transition("draft", "delivered")
    with pytest.raises(ShipmentStateError):
        require_cancellable("in_transit")
    with pytest.raises(ShipmentStateError):
        require_cancellable("delivered")
    require_cancellable("booked")
    assert normalize_event_code("CUSTOMS_HOLD") == "customs_clearance"
    assert normalize_event_code("DELIVERED") == "delivered"
    assert normalize_event_code("DELAYED") == ""


def test_shipment_allocation_prevents_over_allocation(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id, quantity="10")
    shipment = create_test_shipment(db, org.id, order, line, quantity="6")
    assert shipment.status == "draft"
    assert shipment.shipment_number.startswith("SHP-")
    assert shipments.allocated_quantity(db, order_line_id=line.id) == Decimal("6")
    assert shipments.shippable_quantity(db, line=line) == Decimal("4")
    with pytest.raises(shipments.ShipmentError) as excinfo:
        create_test_shipment(db, org.id, order, line, quantity="5")
    assert excinfo.value.code == "quantity_exceeds_confirmed"
    partial = create_test_shipment(db, org.id, order, line, quantity="4")
    assert partial.id != shipment.id
    assert shipments.shippable_quantity(db, line=line) == Decimal("0")


def test_shipment_requires_confirmed_order(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    order.status = "draft"
    db.flush()
    with pytest.raises(shipments.ShipmentError) as excinfo:
        create_test_shipment(db, org.id, order, line)
    assert excinfo.value.code == "order_not_shippable"


def test_transitions_record_history_and_cancellation_rules(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    shipments.transition(
        db, shipment=shipment, target="booked", actor_id=None, note="carrier booked"
    )
    shipments.transition(
        db, shipment=shipment, target="awaiting_pickup", actor_id=None, note="pickup arranged"
    )
    assert shipment.status == "awaiting_pickup"
    with pytest.raises(shipments.ShipmentError) as excinfo:
        shipments.transition(db, shipment=shipment, target="delivered", actor_id=None)
    assert excinfo.value.code == "invalid_transition"
    shipments.cancel_shipment(db, shipment=shipment, actor_id=None, reason="buyer cancelled")
    assert shipment.status == "cancelled"
    assert shipment.cancelled_at is not None
    with pytest.raises(shipments.ShipmentError):
        shipments.transition(db, shipment=shipment, target="booked", actor_id=None)


def test_tracking_deduplicates_and_flags_out_of_order_events(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    shipments.transition(db, shipment=shipment, target="booked", actor_id=None)
    events = [
        {
            "event_id": "EV-1",
            "event_code": "PICKED_UP",
            "event_at_utc": "2026-02-03T00:00:00+00:00",
            "location": "Shenzhen",
        },
        {
            "event_id": "EV-1",
            "event_code": "PICKED_UP",
            "event_at_utc": "2026-02-03T00:00:00+00:00",
            "location": "Shenzhen",
        },
        {
            "event_id": "EV-2",
            "event_code": "IN_TRANSIT",
            "event_at_utc": "2026-02-05T00:00:00+00:00",
            "location": "Hong Kong",
        },
        {
            "event_id": "EV-0",
            "event_code": "BOOKED",
            "event_at_utc": "2026-02-01T00:00:00+00:00",
            "location": "Shenzhen",
        },
    ]
    stats = tracking.ingest_events(
        db, shipment=shipment, events=events, connection_id=None, actor_id=None
    )
    assert stats["received"] == 4
    assert stats["duplicates"] == 1
    assert stats["out_of_order"] == 1
    assert stats["applied"] == 2
    stored = db.scalars(
        select(ShipmentTrackingEvent).where(ShipmentTrackingEvent.shipment_id == shipment.id)
    ).all()
    assert len(stored) == 3
    assert shipment.status == "in_transit"
    late = db.scalar(
        select(ShipmentTrackingEvent).where(ShipmentTrackingEvent.provider_event_id == "EV-0")
    )
    assert late is not None and late.out_of_order is True
    assert late.retrieved_at is not None


def test_eta_change_and_delay_detection_create_discrepancies(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    shipment.planned_arrival = date.today() - timedelta(days=3)
    shipment.estimated_delivery = date.today() - timedelta(days=1)
    db.flush()
    new_eta = (datetime.now(UTC) + timedelta(days=6)).replace(microsecond=0)
    stats = tracking.ingest_events(
        db,
        shipment=shipment,
        events=[
            {
                "event_id": "ETA-1",
                "event_code": "DELAYED",
                "event_at_utc": datetime.now(UTC).isoformat(),
                "eta_utc": new_eta.isoformat(),
                "location": "South China Sea",
            }
        ],
        connection_id=None,
        actor_id=None,
    )
    assert stats["eta_changes"] == 1
    assert shipment.estimated_delivery == new_eta.date()
    categories = {
        row.category
        for row in db.scalars(
            select(LogisticsDiscrepancy).where(LogisticsDiscrepancy.shipment_id == shipment.id)
        ).all()
    }
    assert "eta_change" in categories
    assert "transit_delay" in categories
    repeated = tracking.ingest_events(
        db,
        shipment=shipment,
        events=[
            {
                "event_id": "ETA-1",
                "event_code": "DELAYED",
                "event_at_utc": datetime.now(UTC).isoformat(),
                "eta_utc": new_eta.isoformat(),
            }
        ],
        connection_id=None,
        actor_id=None,
    )
    assert repeated["duplicates"] == 1
    delay_rows = db.scalars(
        select(LogisticsDiscrepancy).where(
            LogisticsDiscrepancy.shipment_id == shipment.id,
            LogisticsDiscrepancy.category == "transit_delay",
        )
    ).all()
    assert len(delay_rows) == 1


def test_discrepancy_resolution_requires_comment_for_rejection(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    row = tracking.raise_discrepancy(
        db,
        shipment=shipment,
        category="customs_hold",
        summary="Customs hold reported",
        dedupe_suffix="manual",
    )
    assert row is not None
    with pytest.raises(shipments.ShipmentError) as missing:
        tracking.resolve_discrepancy(
            db, discrepancy=row, action="reject", comment="  ", actor_id=None
        )
    assert missing.value.code == "comment_required"
    with pytest.raises(shipments.ShipmentError):
        tracking.resolve_discrepancy(
            db, discrepancy=row, action="no_such_action", comment="x", actor_id=None
        )
    resolved = tracking.resolve_discrepancy(
        db, discrepancy=row, action="escalate", comment="carrier contacted", actor_id=None
    )
    assert resolved.status == "escalated"
    assert resolved.escalation_channel == "in_app"
    accepted = tracking.resolve_discrepancy(
        db, discrepancy=row, action="accept", comment="accepted after escalation", actor_id=None
    )
    assert accepted.status == "accepted"
    with pytest.raises(shipments.ShipmentError) as again:
        tracking.resolve_discrepancy(
            db, discrepancy=row, action="accept", comment="ok", actor_id=None
        )
    assert again.value.code == "already_resolved"


def sibling_order(
    db: Session, organization_id: uuid.UUID, order: PurchaseOrder, quantity: str = "6"
) -> PurchaseOrderLine:
    """Create a second confirmed order for the same supplier and return its line."""
    sibling = PurchaseOrder(
        organization_id=organization_id,
        order_number=f"PO-P7-{uuid.uuid4().hex[:6]}",
        supplier_id=order.supplier_id,
        status="confirmed",
        currency_code="USD",
        order_date=date.today(),
        subtotal=Decimal("0"),
        discount_total=Decimal("0"),
        charges_total=Decimal("0"),
        total_amount=Decimal("0"),
        incoterms="FOB",
        revision=1,
    )
    db.add(sibling)
    db.flush()
    line = PurchaseOrderLine(
        organization_id=organization_id,
        order_id=sibling.id,
        line_number=1,
        supplier_sku="SUP-SKU-2",
        description="Second shipped assembly",
        quantity=Decimal(quantity),
        confirmed_quantity=Decimal(quantity),
        uom="PCS",
        unit_price=Decimal("30"),
        discount_percent=Decimal("0"),
        line_amount=Decimal("30"),
        discount_amount=Decimal("0"),
    )
    db.add(line)
    db.flush()
    return sibling, line


def test_cost_allocation_reconciles_exactly_across_orders(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id, quantity="10")
    sibling, other = sibling_order(db, org.id, order, quantity="5")
    shipment = shipments.create_shipment(
        db,
        organization_id=org.id,
        actor_id=None,
        payload={
            "mode": "ocean",
            "order_ids": [str(order.id), str(sibling.id)],
            "lines": [
                {"order_id": str(order.id), "order_line_id": str(line.id), "quantity": "10"},
                {
                    "order_id": str(sibling.id),
                    "order_line_id": str(other.id),
                    "quantity": "5",
                },
            ],
        },
    )
    cost = costs.add_cost_line(
        db,
        shipment=shipment,
        payload={"cost_type": "freight", "amount": "100.0000", "currency_code": "USD"},
        actor_id=None,
    )
    result = costs.reconcile_cost(db, cost_line=cost)
    assert result["balanced"] is True
    assert result["allocated"] == "100.0000"
    summary = costs.cost_summary(db, shipment=shipment)
    allocations = {row["order_number"]: Decimal(row["allocated"]) for row in summary["per_order"]}
    assert allocations[order.order_number] == Decimal("66.67")
    assert allocations[sibling.order_number] == Decimal("33.33")
    assert sum(allocations.values()) == Decimal("100.00")
    assert shipment.transport_cost == Decimal("100.00")


def test_cost_currency_conversion_preserves_rate_provenance(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    db.add(
        ExchangeRate(
            base_code="CNY",
            quote_code="USD",
            rate=Decimal("0.1400000000"),
            effective_date=date.today(),
            source="reference",
        )
    )
    db.flush()
    cost = costs.add_cost_line(
        db,
        shipment=shipment,
        payload={"cost_type": "handling", "amount": "700.00", "currency_code": "CNY"},
        actor_id=None,
    )
    assert cost.currency_code == "CNY"
    assert cost.exchange_rate == Decimal("0.1400000000")
    assert cost.rate_source == "reference"
    assert cost.rate_effective_date == date.today()
    assert cost.base_amount == Decimal("98.0000")
    stored = db.get(ShipmentCostLine, cost.id)
    assert stored is not None and stored.exchange_rate is not None
