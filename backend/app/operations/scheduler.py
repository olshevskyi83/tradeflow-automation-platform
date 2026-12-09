"""Durable scheduler and job execution over PostgreSQL row locks."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from backend.app.models import BackgroundJob, ScheduledTask

DEFAULT_TIMEOUT_SECONDS = 120
BACKOFF_BASE_SECONDS = 30
MAX_BACKOFF_SECONDS = 3600
TASK_KINDS = (
    "supplier_sync",
    "erp_sync",
    "shipment_tracking",
    "fx_rates",
    "report_schedule",
    "notification_dispatch",
    "retention_cleanup",
)


class JobError(Exception):
    """Deterministic job failure with a stable code and retry classification."""

    def __init__(self, code: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable


def backoff_seconds(attempts: int) -> int:
    return min(MAX_BACKOFF_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, attempts - 1)))


def ensure_default_tasks(
    db: Session, *, organization_id: uuid.UUID, now: datetime | None = None
) -> list[ScheduledTask]:
    """Create the standard schedule set for an organization without duplicating entries."""
    moment = now or datetime.now(UTC)
    defaults = {
        "supplier_sync": ("Supplier catalog synchronization", 3600),
        "shipment_tracking": ("Shipment tracking refresh", 900),
        "fx_rates": ("Daily exchange-rate ingestion", 86400),
        "report_schedule": ("Scheduled report generation", 3600),
        "notification_dispatch": ("Notification delivery", 300),
        "retention_cleanup": ("Document retention evaluation", 86400),
    }
    created: list[ScheduledTask] = []
    existing = {
        task.kind
        for task in db.scalars(
            select(ScheduledTask).where(ScheduledTask.organization_id == organization_id)
        ).all()
    }
    for kind, (name, interval) in defaults.items():
        if kind in existing:
            continue
        task = ScheduledTask(
            organization_id=organization_id,
            kind=kind,
            name=name,
            interval_seconds=interval,
            enabled=True,
            next_run_at=moment + timedelta(seconds=interval),
            max_attempts=3,
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
            config={},
        )
        db.add(task)
        created.append(task)
    db.flush()
    return created


def recover_stale_jobs(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Return expired running jobs to the queue, dead-lettering exhausted attempts."""
    moment = now or datetime.now(UTC)
    recovered = 0
    dead_lettered = 0
    stale = db.scalars(
        select(BackgroundJob)
        .where(
            BackgroundJob.status == "running",
            BackgroundJob.lock_expires_at.is_not(None),
            BackgroundJob.lock_expires_at < moment,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        job.locked_by = None
        job.lock_expires_at = None
        if job.attempts >= job.max_attempts:
            job.status = "dead_letter"
            job.dead_lettered_at = moment
            job.error_code = job.error_code or "lock_expired"
            job.error_message = job.error_message or "worker lock expired on the final attempt"
            dead_lettered += 1
        else:
            job.status = "pending"
            job.available_at = moment
            job.error_code = "lock_recovered"
            recovered += 1
    db.flush()
    return {"recovered": recovered, "dead_lettered": dead_lettered}


def release_stale_tasks(db: Session, *, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    tasks = db.scalars(
        select(ScheduledTask).where(
            ScheduledTask.locked_by.is_not(None),
            ScheduledTask.lock_expires_at.is_not(None),
            ScheduledTask.lock_expires_at < moment,
        )
    ).all()
    for task in tasks:
        task.locked_by = None
        task.lock_expires_at = None
    db.flush()
    return len(tasks)


def enqueue_due_tasks(
    db: Session, *, now: datetime | None = None, limit: int = 20
) -> list[BackgroundJob]:
    """Create one job per due schedule, keyed by the schedule slot for idempotency."""
    moment = now or datetime.now(UTC)
    tasks = db.scalars(
        select(ScheduledTask)
        .where(
            ScheduledTask.enabled.is_(True),
            ScheduledTask.next_run_at <= moment,
            or_(ScheduledTask.locked_by.is_(None), ScheduledTask.lock_expires_at < moment),
        )
        .order_by(ScheduledTask.next_run_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    jobs: list[BackgroundJob] = []
    for task in tasks:
        slot = task.next_run_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        key = f"scheduled:{task.id}:{slot}"
        job = db.scalar(
            select(BackgroundJob).where(
                BackgroundJob.organization_id == task.organization_id,
                BackgroundJob.idempotency_key == key,
            )
        )
        if job is None:
            job = BackgroundJob(
                organization_id=task.organization_id,
                kind=task.kind,
                idempotency_key=key,
                status="pending",
                trigger="scheduled",
                scheduled_task_id=task.id,
                payload=task.config or {},
                max_attempts=task.max_attempts,
                available_at=moment,
            )
            db.add(job)
            jobs.append(job)
        task.next_run_at = task.next_run_at + timedelta(seconds=task.interval_seconds)
        task.last_run_at = moment
        task.locked_by = None
        task.lock_expires_at = None
    db.flush()
    return jobs


def claim_jobs(
    db: Session, *, worker_id: str, now: datetime | None = None, limit: int = 5
) -> list[BackgroundJob]:
    """Atomically claim pending jobs so concurrent workers never run the same record."""
    moment = now or datetime.now(UTC)
    jobs = db.scalars(
        select(BackgroundJob)
        .where(
            BackgroundJob.status == "pending",
            BackgroundJob.available_at <= moment,
        )
        .order_by(BackgroundJob.available_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    for job in jobs:
        job.status = "running"
        job.locked_by = worker_id
        job.attempts += 1
        job.started_at = moment
        job.lock_expires_at = moment + timedelta(seconds=DEFAULT_TIMEOUT_SECONDS)
    db.flush()
    return jobs


def _notify_dead_letter(db: Session, job: BackgroundJob) -> None:
    """Escalate a terminally failed job to the notification inbox and SMTP rules."""
    from backend.app.notifications.service import operational_escalation

    operational_escalation(
        db,
        organization_id=job.organization_id,
        category="operations",
        severity="high",
        title=f"Background job failed: {job.kind}",
        body=(
            f"Job {job.id} ({job.kind}) failed after {job.attempts} attempt(s) "
            f"with {job.error_code or 'unknown_error'}: {job.error_message or 'no detail'}"
        ),
        dedupe_key=f"background_job:{job.id}:dead_letter",
        link_path="/operations",
        payload={"job_id": str(job.id), "kind": job.kind},
    )


def finish_job(
    db: Session,
    job: BackgroundJob,
    *,
    result: dict | None = None,
    error: JobError | None = None,
    now: datetime | None = None,
) -> None:
    """Record the outcome, applying bounded backoff or terminal dead-lettering."""
    moment = now or datetime.now(UTC)
    job.completed_at = moment
    job.locked_by = None
    job.lock_expires_at = None
    if job.started_at is not None:
        job.duration_ms = int((moment - job.started_at).total_seconds() * 1000)
    if error is None:
        job.status = "succeeded"
        job.result = result or {}
        job.error_code = None
        job.error_message = None
        return
    job.error_code = error.code
    job.error_message = error.message[:500]
    terminal = not error.retryable or job.attempts >= job.max_attempts
    if terminal:
        job.status = "dead_letter"
        job.dead_lettered_at = moment
        _notify_dead_letter(db, job)
    else:
        job.status = "pending"
        job.available_at = moment + timedelta(seconds=backoff_seconds(job.attempts))
    db.flush()


def retry_job(db: Session, *, job: BackgroundJob, now: datetime | None = None) -> BackgroundJob:
    """Requeue a failed or dead-lettered job for an authorized operator."""
    if job.status not in {"failed", "dead_letter"}:
        raise JobError("job_not_retryable", f"job status {job.status} cannot be retried")
    moment = now or datetime.now(UTC)
    job.status = "pending"
    job.attempts = 0
    job.available_at = moment
    job.completed_at = None
    job.dead_lettered_at = None
    job.error_code = None
    job.error_message = None
    job.locked_by = None
    job.lock_expires_at = None


def execute_job(
    db: Session,
    job: BackgroundJob,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    now: datetime | None = None,
) -> dict:
    """Execute one claimed job under a statement timeout and record the outcome."""
    from backend.app.operations.tasks import run_task

    moment = now or datetime.now(UTC)
    db.execute(text(f"SET LOCAL statement_timeout = {int(timeout_seconds) * 1000}"))
    try:
        result = run_task(db, job)
    except JobError as exc:
        finish_job(db, job, error=exc, now=moment)
        return {"status": job.status, "error": exc.code}
    except Exception as exc:  # noqa: BLE001 - unexpected failures become retryable records
        finish_job(
            db,
            job,
            error=JobError("unhandled_error", f"{type(exc).__name__}: {exc}"),
            now=moment,
        )
        return {"status": job.status, "error": "unhandled_error"}
    finish_job(db, job, result=result, now=moment)
    return {"status": "succeeded", "result": result}


def run_cycle(
    db: Session,
    *,
    worker_id: str,
    now: datetime | None = None,
    max_jobs: int = 5,
) -> dict:
    """One scheduler iteration: recover stale locks, enqueue due tasks, run jobs."""
    moment = now or datetime.now(UTC)
    stale = recover_stale_jobs(db, now=moment)
    released = release_stale_tasks(db, now=moment)
    created = enqueue_due_tasks(db, now=moment)
    db.commit()
    claimed = claim_jobs(db, worker_id=worker_id, now=moment, limit=max_jobs)
    db.commit()
    outcomes = []
    for job in claimed:
        outcomes.append(execute_job(db, job, now=moment))
        db.commit()
    return {
        "worker_id": worker_id,
        "stale": stale,
        "tasks_released": released,
        "jobs_created": len(created),
        "jobs_executed": len(outcomes),
        "outcomes": outcomes,
    }

    db.flush()
    return job
