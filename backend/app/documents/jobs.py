"""Durable PostgreSQL-backed processing queue with atomic claim and stale recovery."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import Document, DocumentProcessingJob

ACTIVE_STATUSES = ("queued", "running")


def utc_now() -> datetime:
    return datetime.now(UTC)


def enqueue(
    db: Session,
    *,
    document: Document,
    requested_by_id: uuid.UUID | None,
    reason: str = "process",
    max_attempts: int | None = None,
) -> DocumentProcessingJob:
    """Create a durable job; an already queued job for the same revision is reused."""
    existing = db.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.document_id == document.id,
            DocumentProcessingJob.status == "queued",
        )
        .order_by(DocumentProcessingJob.created_at.desc())
    )
    if existing is not None:
        return existing
    job = DocumentProcessingJob(
        organization_id=document.organization_id,
        document_id=document.id,
        requested_by_id=requested_by_id,
        status="queued",
        stage="queued",
        attempts=0,
        max_attempts=max_attempts or get_settings().document_job_max_attempts,
        idempotency_key=f"{document.id}:{reason}:{document.status}",
        available_at=utc_now(),
        metrics={},
    )
    db.add(job)
    db.flush()
    return job


def claim_next(db: Session, *, worker_id: str) -> DocumentProcessingJob | None:
    """Atomically claim one queued job using FOR UPDATE SKIP LOCKED."""
    settings = get_settings()
    now = utc_now()
    job = db.scalar(
        select(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.status == "queued",
            DocumentProcessingJob.available_at <= now,
        )
        .order_by(DocumentProcessingJob.available_at, DocumentProcessingJob.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        return None
    job.status = "running"
    job.stage = "claimed"
    job.attempts += 1
    job.started_at = now
    job.locked_by = worker_id
    job.lock_expires_at = now + timedelta(seconds=settings.document_job_timeout_seconds)
    db.flush()
    return job


def heartbeat(db: Session, job: DocumentProcessingJob, *, stage: str, progress: int) -> None:
    job.stage = stage
    job.progress = max(0, min(100, progress))
    job.lock_expires_at = utc_now() + timedelta(seconds=get_settings().document_job_timeout_seconds)
    db.flush()


def complete(db: Session, job: DocumentProcessingJob, *, metrics: dict) -> None:
    job.status = "succeeded"
    job.stage = "completed"
    job.progress = 100
    job.completed_at = utc_now()
    job.locked_by = None
    job.lock_expires_at = None
    job.metrics = metrics
    db.flush()


def fail(
    db: Session, job: DocumentProcessingJob, *, code: str, message: str, retryable: bool
) -> None:
    job.error_code = code
    job.error_message = message[:2000]
    job.locked_by = None
    job.lock_expires_at = None
    if retryable and job.attempts < job.max_attempts:
        job.status = "queued"
        job.stage = "retry_scheduled"
        job.available_at = utc_now() + timedelta(seconds=min(60, 5 * job.attempts))
        db.flush()
        return
    job.status = "failed"
    job.stage = "failed"
    job.completed_at = utc_now()
    db.flush()


def recover_stale(db: Session) -> int:
    """Requeue or fail jobs whose worker lock expired (worker crash or restart)."""
    now = utc_now()
    stale = db.scalars(
        select(DocumentProcessingJob).where(
            DocumentProcessingJob.status == "running",
            DocumentProcessingJob.lock_expires_at < now,
        )
    ).all()
    for job in stale:
        job.locked_by = None
        job.lock_expires_at = None
        if job.attempts < job.max_attempts:
            job.status = "queued"
            job.stage = "recovered"
            job.available_at = now
        else:
            job.status = "failed"
            job.stage = "failed"
            job.error_code = "worker_timeout"
            job.error_message = "processing lock expired after the maximum attempts"
            job.completed_at = now
        document = db.get(Document, job.document_id)
        if document is not None and document.status in {"processing", "queued"}:
            document.status = "failed" if job.status == "failed" else "queued"
    db.flush()
    return len(stale)


def requeue_document(db: Session, document_id: uuid.UUID) -> None:
    db.execute(
        update(DocumentProcessingJob)
        .where(
            DocumentProcessingJob.document_id == document_id,
            DocumentProcessingJob.status.in_(ACTIVE_STATUSES),
        )
        .values(status="cancelled", completed_at=utc_now())
    )
    db.flush()
