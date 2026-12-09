"""Bounded periodic scheduling over the durable queue (orchestration completes in Phase 9)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations import queue
from backend.app.models import IntegrationConnection, IntegrationSyncJob

MIN_INTERVAL_SECONDS = 60


def is_due(connection: IntegrationConnection, *, now: datetime) -> bool:
    """A connector is due when its interval has elapsed since the last attempt."""
    interval = connection.schedule_interval_seconds
    if not interval or interval < MIN_INTERVAL_SECONDS:
        return False
    reference = connection.last_success_at or connection.last_failure_at
    if reference is None:
        return True
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    return reference + timedelta(seconds=interval) <= now


def enqueue_due(db: Session, *, now: datetime | None = None) -> list[IntegrationSyncJob]:
    """Create one job per due, enabled connector; the unique key blocks double scheduling."""
    moment = now or datetime.now(UTC)
    created: list[IntegrationSyncJob] = []
    connections = db.scalars(
        select(IntegrationConnection).where(
            IntegrationConnection.status == "enabled",
            IntegrationConnection.schedule_interval_seconds.is_not(None),
        )
    ).all()
    for connection in connections:
        if not is_due(connection, now=moment):
            continue
        if queue.active_job(db, connection_id=connection.id) is not None:
            continue
        interval = connection.schedule_interval_seconds or MIN_INTERVAL_SECONDS
        bucket = int(moment.timestamp() // interval)
        job = queue.enqueue(
            db,
            connection=connection,
            mode="incremental",
            trigger_type="scheduled",
            requested_by_id=None,
            correlation_id=f"scheduled-{bucket}",
            idempotency_key=f"{connection.id}:scheduled:{bucket}",
        )
        created.append(job)
    db.flush()
    return created
