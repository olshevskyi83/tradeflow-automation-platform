"""Phase 9 tests: durable scheduling, retry handling and concurrency protection."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.models import BackgroundJob, ScheduledTask
from backend.app.operations import scheduler
from backend.app.operations.scheduler import JobError


def _task(db: Session, org_id: uuid.UUID, *, interval: int = 300) -> ScheduledTask:
    task = ScheduledTask(
        organization_id=org_id,
        kind="fx_rates",
        name=f"FX {uuid.uuid4().hex[:6]}",
        interval_seconds=interval,
        enabled=True,
        next_run_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    db.add(task)
    db.flush()
    return task


def test_due_task_creates_one_job_per_slot(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    task = _task(db, org)
    now = datetime.now(UTC)
    created = scheduler.enqueue_due_tasks(db, now=now)
    assert [job.kind for job in created] == ["fx_rates"]
    assert task.next_run_at > now
    again = scheduler.enqueue_due_tasks(db, now=now)
    assert again == [], "a schedule must not duplicate its slot"


def test_backoff_is_bounded_and_increasing() -> None:
    delays = [scheduler.backoff_seconds(attempt) for attempt in (1, 2, 3, 4, 10)]
    assert delays[0] == 30
    assert delays == sorted(delays)
    assert max(delays) <= scheduler.MAX_BACKOFF_SECONDS


def test_failure_retries_then_dead_letters_and_notifies(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.operations import tasks

    def boom(session: Session, job: BackgroundJob) -> dict:
        raise JobError("synthetic_failure", "simulated downstream outage")

    monkeypatch.setitem(tasks.TASK_HANDLERS, "retryable_test", boom)
    org = db.info["org1"].id
    now = datetime.now(UTC)
    job = BackgroundJob(
        organization_id=org,
        kind="retryable_test",
        idempotency_key=f"test:{uuid.uuid4()}",
        status="pending",
        available_at=now - timedelta(seconds=1),
        max_attempts=2,
    )
    db.add(job)
    db.flush()
    claimed = scheduler.claim_jobs(db, worker_id="worker-a", now=now, limit=1)
    assert claimed and claimed[0].id == job.id
    scheduler.execute_job(db, job, now=now)
    assert job.status == "pending"
    assert job.error_code == "synthetic_failure"
    assert job.available_at > now

    later = job.available_at + timedelta(seconds=1)
    claimed = scheduler.claim_jobs(db, worker_id="worker-a", now=later, limit=1)
    assert claimed
    scheduler.execute_job(db, job, now=later)
    assert job.status == "dead_letter"
    assert job.dead_lettered_at is not None

    from backend.app.models import Notification

    notification = (
        db.query(Notification).filter_by(dedupe_key=f"background_job:{job.id}:dead_letter").one()
    )
    assert notification.category == "operations"
    assert notification.severity == "high"


def test_retry_job_requires_terminal_state(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    job = BackgroundJob(
        organization_id=org,
        kind="fx_rates",
        idempotency_key=f"retry:{uuid.uuid4()}",
        status="pending",
        available_at=datetime.now(UTC),
    )
    db.add(job)
    db.flush()
    with pytest.raises(JobError):
        scheduler.retry_job(db, job=job)
    job.status = "dead_letter"
    scheduler.retry_job(db, job=job)
    assert job.status == "pending"
    assert job.attempts == 0


def test_stale_lock_recovery_requeues_running_job(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    now = datetime.now(UTC)
    job = BackgroundJob(
        organization_id=org,
        kind="fx_rates",
        idempotency_key=f"stale:{uuid.uuid4()}",
        status="running",
        attempts=1,
        max_attempts=3,
        available_at=now,
        locked_by="worker-crashed",
        lock_expires_at=now - timedelta(minutes=5),
        started_at=now - timedelta(minutes=6),
    )
    db.add(job)
    db.flush()
    summary = scheduler.recover_stale_jobs(db, now=now)
    assert summary["recovered"] == 1
    assert job.status == "pending"
    assert job.locked_by is None
    assert job.attempts == 1


def test_stale_lock_on_final_attempt_dead_letters(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    now = datetime.now(UTC)
    job = BackgroundJob(
        organization_id=org,
        kind="fx_rates",
        idempotency_key=f"stale-final:{uuid.uuid4()}",
        status="running",
        attempts=3,
        max_attempts=3,
        available_at=now,
        locked_by="worker-crashed",
        lock_expires_at=now - timedelta(minutes=1),
    )
    db.add(job)
    db.flush()
    summary = scheduler.recover_stale_jobs(db, now=now)
    assert summary["dead_lettered"] == 1
    assert job.status == "dead_letter"


def test_claim_jobs_skips_locked_rows(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    now = datetime.now(UTC)
    jobs = [
        BackgroundJob(
            organization_id=org,
            kind="fx_rates",
            idempotency_key=f"concurrent:{index}:{uuid.uuid4()}",
            status="pending",
            available_at=now - timedelta(seconds=5),
        )
        for index in range(2)
    ]
    for job in jobs:
        db.add(job)
    db.flush()
    first = scheduler.claim_jobs(db, worker_id="worker-a", now=now, limit=1)
    assert len(first) == 1
    second = scheduler.claim_jobs(db, worker_id="worker-b", now=now, limit=5)
    assert len(second) == 1
    assert {first[0].id, second[0].id} == {jobs[0].id, jobs[1].id}
    assert first[0].locked_by == "worker-a"
    assert second[0].locked_by == "worker-b"
