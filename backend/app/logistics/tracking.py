"""Tracking event normalization, deduplication, delay and ETA discrepancy detection."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.logistics.shipments import ShipmentError, audit_event, transition
from backend.app.logistics.state import can_transition, normalize_event_code
from backend.app.models import LogisticsDiscrepancy, Shipment, ShipmentTrackingEvent

SEVERITY = {
    "transit_delay": "high",
    "eta_change": "medium",
    "missing_event": "medium",
    "unexpected_status": "high",
    "quantity_difference": "high",
    "delivery_inconsistency": "high",
    "customs_hold": "medium",
    "tracking_unavailable": "low",
    "document_mismatch": "high",
    "cost_variance": "medium",
}
TERMINAL = {"delivered", "cancelled"}
RESOLVED_ACTIONS = {
    "accept": "accepted",
    "reject": "rejected",
    "investigate": "investigating",
    "escalate": "escalated",
    "cancel": "cancelled",
}


def raise_discrepancy(
    db: Session,
    *,
    shipment: Shipment,
    category: str,
    summary: str,
    original: dict[str, Any] | None = None,
    observed: dict[str, Any] | None = None,
    difference_days: int | None = None,
    difference_amount: Decimal | None = None,
    severity: str | None = None,
    dedupe_suffix: str = "",
) -> LogisticsDiscrepancy | None:
    """Create a logistics discrepancy once; repeated detection never duplicates it."""
    key = f"{shipment.id}:{category}:{dedupe_suffix}"[:250]
    existing = db.scalar(
        select(LogisticsDiscrepancy.id).where(
            LogisticsDiscrepancy.organization_id == shipment.organization_id,
            LogisticsDiscrepancy.dedupe_key == key,
        )
    )
    if existing is not None:
        return None
    discrepancy = LogisticsDiscrepancy(
        organization_id=shipment.organization_id,
        shipment_id=shipment.id,
        category=category,
        severity=severity or SEVERITY.get(category, "medium"),
        status="open",
        summary=summary[:300],
        original_value=original or {},
        observed_value=observed or {},
        difference_days=difference_days,
        difference_amount=difference_amount,
        currency_code=shipment.currency_code,
        requires_review=True,
        dedupe_key=key,
    )
    db.add(discrepancy)
    db.flush()
    from backend.app.notifications.service import operational_escalation

    operational_escalation(
        db,
        organization_id=shipment.organization_id,
        category="logistics",
        severity=discrepancy.severity if discrepancy.severity in {"high", "critical"} else "medium",
        title=f"Shipment discrepancy: {discrepancy.category}",
        body=f"{discrepancy.summary} (shipment {shipment.shipment_number})",
        dedupe_key=f"logistics_discrepancy:{discrepancy.id}",
        link_path=f"/logistics/{shipment.id}",
        payload={"shipment_id": str(shipment.id), "category": discrepancy.category},
    )
    return discrepancy


def latest_event_time(db: Session, *, shipment_id: uuid.UUID) -> datetime | None:
    return db.scalar(
        select(func.max(ShipmentTrackingEvent.event_at_utc)).where(
            ShipmentTrackingEvent.shipment_id == shipment_id
        )
    )


def detect_delay(db: Session, *, shipment: Shipment, now: datetime | None = None) -> bool:
    """Raise a transit-delay discrepancy when the planned arrival has passed undelivered."""
    from backend.app.core.config import get_settings

    if shipment.status in TERMINAL or shipment.planned_arrival is None:
        return False
    tolerance = get_settings().logistics_delay_tolerance_days
    moment = now or datetime.now(UTC)
    promised = shipment.planned_arrival
    days_late = (moment.date() - promised).days
    if days_late <= tolerance:
        return False
    created = raise_discrepancy(
        db,
        shipment=shipment,
        category="transit_delay",
        summary=(
            f"Shipment {shipment.shipment_number} is {days_late} day(s) past its planned arrival"
        ),
        original={"planned_arrival": promised.isoformat()},
        observed={
            "status": shipment.status,
            "estimated_delivery": (
                shipment.estimated_delivery.isoformat() if shipment.estimated_delivery else None
            ),
        },
        difference_days=days_late,
        dedupe_suffix=promised.isoformat(),
    )
    return created is not None


def detect_stale_tracking(db: Session, *, shipment: Shipment, now: datetime | None = None) -> bool:
    """Flag shipments whose tracking information has not been refreshed in time."""
    from backend.app.core.config import get_settings

    if shipment.status in TERMINAL or shipment.tracking_synced_at is None:
        return False
    threshold = timedelta(hours=get_settings().logistics_tracking_stale_hours)
    moment = now or datetime.now(UTC)
    if moment - shipment.tracking_synced_at <= threshold:
        return False
    created = raise_discrepancy(
        db,
        shipment=shipment,
        category="tracking_unavailable",
        summary=f"Tracking for {shipment.shipment_number} is stale",
        observed={"tracking_synced_at": shipment.tracking_synced_at.isoformat()},
        dedupe_suffix=moment.date().isoformat(),
    )
    return created is not None


def resolve_discrepancy(
    db: Session,
    *,
    discrepancy: LogisticsDiscrepancy,
    action: str,
    comment: str | None,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> LogisticsDiscrepancy:
    """Apply an authorized resolution action and preserve audit history."""
    if action not in RESOLVED_ACTIONS:
        raise ShipmentError(
            "invalid_resolution", f"action must be one of {', '.join(sorted(RESOLVED_ACTIONS))}"
        )
    if discrepancy.status in {"accepted", "rejected", "cancelled"}:
        raise ShipmentError("already_resolved", f"discrepancy is {discrepancy.status}")
    if action in {"reject", "investigate"} and not (comment or "").strip():
        raise ShipmentError("comment_required", "this action requires a comment")
    discrepancy.status = RESOLVED_ACTIONS[action]
    discrepancy.resolution_action = action
    discrepancy.review_comment = (comment or "")[:1000] or None
    discrepancy.resolved_by_id = actor_id
    discrepancy.resolved_at = datetime.now(UTC)
    if action == "escalate":
        discrepancy.escalation_channel = "in_app"
        discrepancy.escalation_recorded_at = datetime.now(UTC)
    audit_event(
        db,
        organization_id=discrepancy.organization_id,
        actor_id=actor_id,
        action="logistics.discrepancy.resolved",
        entity_type="logistics_discrepancy",
        entity_id=discrepancy.id,
        correlation_id=correlation_id,
        metadata={"action": action, "category": discrepancy.category},
    )
    db.flush()
    return discrepancy


def as_utc(value: object) -> datetime:
    moment = datetime.fromisoformat(str(value))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def ingest_events(
    db: Session,
    *,
    shipment: Shipment,
    events: list[dict[str, Any]],
    connection_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Persist provider events, normalize statuses and detect delays and ETA changes."""
    stats: dict[str, Any] = {
        "received": len(events),
        "duplicates": 0,
        "out_of_order": 0,
        "applied": 0,
        "eta_changes": 0,
        "discrepancies": 0,
    }
    latest = latest_event_time(db, shipment_id=shipment.id)
    for raw in events:
        event_id = str(raw.get("event_id") or "")
        if not event_id:
            raise ShipmentError("invalid_event", "provider event is missing an identifier")
        if db.scalar(
            select(ShipmentTrackingEvent.id).where(
                ShipmentTrackingEvent.organization_id == shipment.organization_id,
                ShipmentTrackingEvent.shipment_id == shipment.id,
                ShipmentTrackingEvent.provider_event_id == event_id,
            )
        ):
            stats["duplicates"] += 1
            continue
        event_at = as_utc(raw.get("event_at_utc"))
        eta = as_utc(raw.get("eta_utc")) if raw.get("eta_utc") else None
        code = str(raw.get("event_code") or "").upper()
        normalized = normalize_event_code(code)
        out_of_order = latest is not None and event_at < latest
        tracking = ShipmentTrackingEvent(
            organization_id=shipment.organization_id,
            shipment_id=shipment.id,
            provider_event_id=event_id,
            event_code=code[:40],
            normalized_status=normalized or None,
            mode=str(raw.get("mode") or shipment.mode).lower(),
            event_at_utc=event_at,
            location=(raw.get("location") or None),
            eta_utc=eta,
            carrier_reference=(raw.get("carrier_id") or None),
            out_of_order=out_of_order,
            payload=raw,
        )
        db.add(tracking)
        db.flush()
        completed = shipment.status in TERMINAL
        if out_of_order:
            stats["out_of_order"] += 1
            # A completed shipment replays its historical event history on every synchronization;
            # those events are informational and must not raise repeated unexpected-status alerts.
            if not completed and raise_discrepancy(
                db,
                shipment=shipment,
                category="unexpected_status",
                summary=f"Late provider event {code} received for {shipment.shipment_number}",
                original={"latest_event_at": latest.isoformat() if latest else None},
                observed={"event_code": code, "event_at": event_at.isoformat()},
                dedupe_suffix=code,
            ):
                stats["discrepancies"] += 1
            continue
        latest = event_at
        if eta is not None and not completed and shipment.estimated_delivery != eta.date():
            previous = shipment.estimated_delivery
            shipment.estimated_delivery = eta.date()
            stats["eta_changes"] += 1
            if raise_discrepancy(
                db,
                shipment=shipment,
                category="eta_change",
                summary=(
                    f"Carrier ETA changed for {shipment.shipment_number}: "
                    f"{previous.isoformat() if previous else 'none'} to {eta.date().isoformat()}"
                ),
                original={"estimated_delivery": previous.isoformat() if previous else None},
                observed={"estimated_delivery": eta.date().isoformat()},
                difference_days=(eta.date() - previous).days if previous else None,
                dedupe_suffix=eta.date().isoformat(),
            ):
                stats["discrepancies"] += 1
        if normalized and normalized != shipment.status:
            if can_transition(shipment.status, normalized):
                transition(
                    db,
                    shipment=shipment,
                    target=normalized,
                    actor_id=actor_id,
                    note=f"Provider event {code}",
                    occurred_at=event_at,
                    location=tracking.location,
                    source="provider",
                    correlation_id=correlation_id,
                )
                stats["applied"] += 1
            elif not completed and raise_discrepancy(
                db,
                shipment=shipment,
                category="unexpected_status",
                summary=f"Provider status {normalized} is not reachable from {shipment.status}",
                original={"status": shipment.status},
                observed={"status": normalized, "event_code": code},
                dedupe_suffix=normalized or code,
            ):
                stats["discrepancies"] += 1
        if (
            code == "CUSTOMS_HOLD"
            and not completed
            and raise_discrepancy(
                db,
                shipment=shipment,
                category="customs_hold",
                summary=f"Customs hold reported for {shipment.shipment_number}",
                observed={"event_code": code, "location": tracking.location},
                dedupe_suffix=event_id,
            )
        ):
            stats["discrepancies"] += 1
    shipment.tracking_synced_at = datetime.now(UTC)
    latest_status = db.scalar(
        select(ShipmentTrackingEvent.normalized_status)
        .where(
            ShipmentTrackingEvent.organization_id == shipment.organization_id,
            ShipmentTrackingEvent.shipment_id == shipment.id,
        )
        .order_by(ShipmentTrackingEvent.event_at_utc.desc())
    )
    if latest_status:
        shipment.last_provider_status = latest_status
    detect_delay(db, shipment=shipment)
    db.flush()
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.tracking.synchronized",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={**stats, "connection_id": str(connection_id) if connection_id else None},
    )
    return stats
