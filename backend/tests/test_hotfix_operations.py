"""Regression tests for the operational hotfixes (TD-028, TD-029, tracking and inbox noise)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.logistics import tracking
from backend.app.models import (
    Currency,
    ExchangeRate,
    ExchangeRateImport,
    IntegrationConnection,
    LogisticsDiscrepancy,
    Notification,
    Shipment,
    ShipmentTrackingEvent,
    Supplier,
)
from backend.app.notifications import service as notification_service
from backend.app.operations import tasks as task_handlers
from backend.app.procurement import fx


def _supplier(db: Session) -> Supplier:
    organization = db.info["org1"]
    supplier = Supplier(
        organization_id=organization.id,
        name=f"Hotfix supplier {uuid.uuid4().hex[:6]}",
        external_id=f"SUP-HOTFIX-{uuid.uuid4().hex[:6]}",
        country="HK",
        currency_code="USD",
    )
    db.add(supplier)
    db.flush()
    return supplier


def test_fx_ingestion_skips_currencies_that_are_not_provisioned(db: Session, client) -> None:
    """TD-028: the reference provider publishes EUR legs a fresh organization does not have."""
    organization = db.info["org1"]
    effective = date(2031, 3, 3)
    db.query(ExchangeRate).filter(ExchangeRate.effective_date == effective).delete(
        synchronize_session=False
    )
    db.query(ExchangeRateImport).filter(ExchangeRateImport.effective_date == effective).delete(
        synchronize_session=False
    )
    eur = db.get(Currency, "EUR")
    if eur is not None:
        db.delete(eur)
    db.flush()

    record = fx.ingest(
        db,
        organization_id=organization.id,
        effective_date=effective,
        provider_name="reference",
    )
    db.flush()

    stored = db.scalars(select(ExchangeRate).where(ExchangeRate.effective_date == effective)).all()
    assert record.status == "succeeded"
    assert record.source_metadata["skipped_unknown_currencies"] > 0
    assert stored, "known currencies must still be ingested"
    assert all(row.base_code != "EUR" and row.quote_code != "EUR" for row in stored)


def test_known_rates_remain_resolvable_after_filtered_ingestion(db: Session, client) -> None:
    """Filtering unknown currencies must not break normal rate resolution."""
    organization = db.info["org1"]
    effective = date(2031, 4, 4)
    fx.ingest(
        db,
        organization_id=organization.id,
        effective_date=effective,
        provider_name="reference",
        currencies=["USD", "HKD", "CNY"],
    )
    db.flush()
    converted, snapshot = fx.convert(
        db, amount=Decimal("10.0000"), base="USD", quote="HKD", on_date=effective
    )
    assert converted > 0
    assert snapshot.rate > 0


def test_scheduled_supplier_sync_selects_enabled_connectors(db: Session, client) -> None:
    """TD-029: the scheduled job must match the enabled connector state the schema allows."""
    organization = db.info["org1"]
    supplier = _supplier(db)
    connection = IntegrationConnection(
        organization_id=organization.id,
        name=f"scheduled-sync-{uuid.uuid4().hex[:8]}",
        connector_type="supplier_rest",
        kind="supplier_rest",
        partner_id=f"SIM-SUPPLIER-{uuid.uuid4().hex[:6]}",
        base_url="http://supplier-api-sim:4021",
        auth_method="bearer",
        status="enabled",
        supplier_id=supplier.id,
    )
    db.add(connection)
    db.flush()

    selected = db.scalars(
        select(IntegrationConnection).where(
            IntegrationConnection.organization_id == organization.id,
            IntegrationConnection.status == task_handlers.ENABLED_CONNECTOR_STATUS,
            IntegrationConnection.connector_type.in_(task_handlers.SUPPLIER_CONNECTORS),
        )
    ).all()
    assert connection.id in {row.id for row in selected}
    assert task_handlers.ENABLED_CONNECTOR_STATUS == "enabled"


def _delivered_shipment(db: Session, status: str = "delivered") -> Shipment:
    organization = db.info["org1"]
    supplier = _supplier(db)
    shipment = Shipment(
        organization_id=organization.id,
        shipment_number=f"SHP-HOTFIX-{uuid.uuid4().hex[:8]}",
        status=status,
        mode="ocean",
        currency_code="USD",
        carrier_reference=f"SIM-{uuid.uuid4().hex[:8]}",
        supplier_id=supplier.id,
    )
    db.add(shipment)
    db.flush()
    return shipment


def _events(shipment: Shipment, base: datetime) -> list[dict[str, object]]:
    return [
        {
            "event_id": f"{shipment.carrier_reference}-0{index}",
            "event_code": code,
            "event_at_utc": (base + timedelta(days=index)).isoformat(),
            "eta_utc": (base + timedelta(days=12)).isoformat(),
        }
        for index, code in enumerate(("PICKED_UP", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED"))
    ]


def test_delivered_shipment_replays_do_not_raise_repeated_discrepancies(
    db: Session, client
) -> None:
    """Historical carrier events stay informational once the shipment is delivered."""
    shipment = _delivered_shipment(db)
    base = datetime(2030, 1, 1, tzinfo=UTC)
    events = _events(shipment, base)
    first = tracking.ingest_events(
        db, shipment=shipment, events=events, connection_id=None, actor_id=None
    )
    db.flush()
    second = tracking.ingest_events(
        db, shipment=shipment, events=events, connection_id=None, actor_id=None
    )
    db.flush()

    discrepancies = db.scalars(
        select(LogisticsDiscrepancy).where(LogisticsDiscrepancy.shipment_id == shipment.id)
    ).all()
    assert first["received"] == 4
    assert first["applied"] == 0  # a completed shipment cannot transition again
    assert second["duplicates"] == 4
    assert discrepancies == []
    assert (
        db.scalar(
            select(ShipmentTrackingEvent.id).where(ShipmentTrackingEvent.shipment_id == shipment.id)
        )
        is not None
    )


def test_unexpected_status_discrepancy_is_deduplicated_per_status(db: Session, client) -> None:
    """Repeated late events of the same class must not multiply alerts."""
    shipment = _delivered_shipment(db, status="in_transit")
    base = datetime(2030, 2, 1, tzinfo=UTC)
    ahead = {
        "event_id": f"{shipment.carrier_reference}-ahead",
        "event_code": "OUT_FOR_DELIVERY",
        "event_at_utc": (base + timedelta(days=5)).isoformat(),
    }
    tracking.ingest_events(db, shipment=shipment, events=[ahead], connection_id=None, actor_id=None)
    db.flush()
    stale = {
        "event_id": f"{shipment.carrier_reference}-stale",
        "event_code": "PICKED_UP",
        "event_at_utc": (base + timedelta(days=1)).isoformat(),
    }
    first = tracking.ingest_events(
        db, shipment=shipment, events=[stale], connection_id=None, actor_id=None
    )
    second = tracking.ingest_events(
        db,
        shipment=shipment,
        events=[{**stale, "event_id": f"{shipment.carrier_reference}-stale-again"}],
        connection_id=None,
        actor_id=None,
    )
    db.flush()
    rows = db.scalars(
        select(LogisticsDiscrepancy).where(
            LogisticsDiscrepancy.shipment_id == shipment.id,
            LogisticsDiscrepancy.category == "unexpected_status",
        )
    ).all()
    assert first["out_of_order"] == 1
    assert second["out_of_order"] == 1
    assert len(rows) == 1


def test_bulk_mark_read_clears_unread_notifications(db: Session, client) -> None:
    """Bulk mark-as-read clears the unread inbox without deleting any notification."""
    organization = db.info["org1"]
    notification, _ = notification_service.publish(
        db,
        organization_id=organization.id,
        category="logistics",
        severity="medium",
        title="Bulk read regression",
        body="Synthetic notification created by the hotfix regression test.",
        dedupe_key=f"hotfix-test:{uuid.uuid4().hex}",
    )
    db.flush()
    marked = notification_service.mark_all_read(
        db, organization_id=organization.id, actor_id=db.info["user1"].id, category="logistics"
    )
    db.flush()
    db.refresh(notification)
    assert marked >= 1
    assert notification.read_at is not None
    assert notification.status == "read"


def test_escalation_is_bounded_and_never_escalates_its_own_chain(db: Session, client) -> None:
    """Repeated scheduler runs must not build Escalation: Escalation: … chains."""
    from backend.app.notifications import delivery

    organization = db.info["org1"]
    source, _ = notification_service.publish(
        db,
        organization_id=organization.id,
        category="logistics",
        severity="high",
        title="Shipment discrepancy: transit_delay",
        body="Synthetic escalation regression source.",
        dedupe_key=f"hotfix-escalation:{uuid.uuid4().hex}",
    )
    source.created_at = datetime.now(UTC) - timedelta(hours=5)
    db.flush()

    moment = datetime.now(UTC)
    for _ in range(4):
        delivery._escalate(db, organization_id=organization.id, now=moment)
        db.flush()

    escalations = db.scalars(
        select(Notification).where(
            Notification.organization_id == organization.id,
            Notification.payload["escalated_from"].astext.is_not(None),
        )
    ).all()
    db.refresh(source)
    levels = sorted(row.escalation_level for row in escalations)
    assert source.escalation_level == notification_service.MAX_ESCALATION_LEVEL == 2
    assert len(escalations) == 2
    assert levels == [1, 2]
    assert all(row.title.count("Escalation:") == 1 for row in escalations)
    candidates = notification_service.due_for_escalation(
        db, organization_id=organization.id, now=datetime.now(UTC) + timedelta(hours=10)
    )
    escalated_ids = {row.id for row in escalations}
    assert all(row.id not in escalated_ids for row in candidates)


def test_worker_health_is_ok_while_idle(db: Session, client) -> None:
    """An idle queue is healthy; only stalled work may raise a warning."""
    from backend.app.api import operations as operations_api

    view = operations_api.system_health(actor=db.info["user1"], db=db)
    worker = next(check for check in view.checks if check.name == "worker")
    assert worker.status == "ok"
    assert "idle" in worker.detail or "pending" in worker.detail
