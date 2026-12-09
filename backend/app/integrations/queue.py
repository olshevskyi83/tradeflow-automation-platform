"""Durable synchronization queue with atomic claim, retry and stale recovery."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.integrations.execution import has_active_execution
from backend.app.integrations.types import IntegrationError
from backend.app.models import IntegrationConnection, IntegrationSyncJob

ACTIVE_STATUSES = ("queued", "running")


def utc_now() -> datetime:
    return datetime.now(UTC)


def active_job(db: Session, *, connection_id: uuid.UUID) -> IntegrationSyncJob | None:
    return db.scalar(
        select(IntegrationSyncJob)
        .where(
            IntegrationSyncJob.connection_id == connection_id,
            IntegrationSyncJob.status.in_(ACTIVE_STATUSES),
        )
        .order_by(IntegrationSyncJob.created_at.desc())
    )


def ensure_idle(db: Session, *, connection_id: uuid.UUID) -> None:
    """Refuse a second concurrent run for the same connector."""
    if active_job(db, connection_id=connection_id) is not None:
        raise IntegrationError(
            "synchronization_in_progress", "a synchronization is already queued or running"
        )
    if has_active_execution(db, connection_id=connection_id):
        raise IntegrationError(
            "synchronization_in_progress", "a synchronization is already running"
        )


def enqueue(
    db: Session,
    *,
    connection: IntegrationConnection,
    mode: str,
    trigger_type: str,
    requested_by_id: uuid.UUID | None,
    correlation_id: str | None,
    idempotency_key: str | None = None,
    max_attempts: int | None = None,
) -> IntegrationSyncJob:
    """Create one durable job, reusing an identical queued job."""
    key = (idempotency_key or f"{connection.id}:{trigger_type}:{mode}:{utc_now().isoformat()}")[
        :200
    ]
    existing = db.scalar(
        select(IntegrationSyncJob).where(
            IntegrationSyncJob.organization_id == connection.organization_id,
            IntegrationSyncJob.idempotency_key == key,
        )
    )
    if existing is not None:
        return existing
    job = IntegrationSyncJob(
        organization_id=connection.organization_id,
        connection_id=connection.id,
        mode=mode,
        trigger_type=trigger_type,
        status="queued",
        attempts=0,
        max_attempts=max_attempts or get_settings().integration_job_max_attempts,
        available_at=utc_now(),
        requested_by_id=requested_by_id,
        correlation_id=correlation_id,
        idempotency_key=key,
        metrics={},
    )
    db.add(job)
    db.flush()
    return job


def claim_next(db: Session, *, worker_id: str) -> IntegrationSyncJob | None:
    """Atomically claim one queued job using FOR UPDATE SKIP LOCKED."""
    now = utc_now()
    job = db.scalar(
        select(IntegrationSyncJob)
        .where(
            IntegrationSyncJob.status == "queued",
            IntegrationSyncJob.available_at <= now,
        )
        .order_by(IntegrationSyncJob.available_at, IntegrationSyncJob.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        return None
    job.status = "running"
    job.attempts += 1
    job.locked_by = worker_id
    job.lock_expires_at = now + timedelta(seconds=900)
    db.flush()
    return job


def complete(db: Session, job: IntegrationSyncJob, *, metrics: dict) -> None:
    job.status = "succeeded"
    job.locked_by = None
    job.lock_expires_at = None
    job.metrics = metrics
    db.flush()


def fail(db: Session, job: IntegrationSyncJob, *, code: str, message: str, retryable: bool) -> None:
    job.error_code = code[:60]
    job.error_message = message[:500]
    job.locked_by = None
    job.lock_expires_at = None
    if retryable and job.attempts < job.max_attempts:
        job.status = "queued"
        job.available_at = utc_now() + timedelta(seconds=min(60, 5 * job.attempts))
    else:
        job.status = "failed"
    db.flush()


def cancel(db: Session, connection_id: uuid.UUID) -> int:
    result = db.execute(
        update(IntegrationSyncJob)
        .where(
            IntegrationSyncJob.connection_id == connection_id,
            IntegrationSyncJob.status.in_(ACTIVE_STATUSES),
        )
        .values(status="cancelled")
    )
    db.flush()
    return int(result.rowcount or 0)


def recover_stale(db: Session) -> int:
    """Requeue or fail jobs whose worker lock expired after a crash or restart."""
    now = utc_now()
    stale = db.scalars(
        select(IntegrationSyncJob).where(
            IntegrationSyncJob.status == "running",
            IntegrationSyncJob.lock_expires_at.is_not(None),
            IntegrationSyncJob.lock_expires_at < now,
        )
    ).all()
    for job in stale:
        job.locked_by = None
        job.lock_expires_at = None
        if job.attempts < job.max_attempts:
            job.status = "queued"
            job.available_at = now
        else:
            job.status = "failed"
            job.error_code = "worker_timeout"
            job.error_message = "execution lock expired after the maximum attempts"
    db.flush()
    return len(stale)
