"""Integration worker: claim durable jobs, run synchronizations and schedule periodic runs."""

import logging
import signal
import sys
import time

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_engine
from backend.app.integrations import queue, scheduler, synchronization
from backend.app.integrations.types import IntegrationError
from backend.app.models import IntegrationConnection, IntegrationSyncJob

logger = logging.getLogger("tradeflow.integrations.worker")
STOP = False
SCHEDULER_EVERY_SECONDS = 15


def _handle_signal(signum: int, frame: object) -> None:
    global STOP
    STOP = True
    logger.info("shutdown requested", extra={"signal": signum})


def run_once(worker_id: str) -> bool:
    """Process at most one job. Returns True when a job was handled."""
    engine = get_engine()
    with Session(engine) as db:
        recovered = queue.recover_stale(db)
        if recovered:
            db.commit()
            logger.warning("recovered stale integration jobs", extra={"count": recovered})
        job = queue.claim_next(db, worker_id=worker_id)
        if job is None:
            db.commit()
            return False
        connection = db.get(IntegrationConnection, job.connection_id)
        try:
            if connection is None:
                raise IntegrationError("connection_missing", "connector no longer exists")
            execution = synchronization.run_synchronization(
                db,
                connection=connection,
                trigger_type=job.trigger_type,
                mode=job.mode,
                actor_id=job.requested_by_id,
                correlation_id=job.correlation_id,
                job_id=job.id,
            )
            job.execution_id = execution.id
            if execution.outcome == "succeeded":
                queue.complete(
                    db,
                    job,
                    metrics={
                        "execution_id": str(execution.id),
                        "records_inserted": execution.records_inserted,
                        "records_updated": execution.records_updated,
                        "duration_ms": execution.duration_ms,
                    },
                )
            else:
                queue.fail(
                    db,
                    job,
                    code=execution.error_code or "execution_failed",
                    message=execution.error_message or "execution failed",
                    retryable=job.attempts < job.max_attempts,
                )
            db.commit()
            logger.info(
                "integration execution finished",
                extra={
                    "connection_id": str(connection.id),
                    "execution_id": str(execution.id),
                    "outcome": execution.outcome,
                    "retry_count": job.attempts,
                },
            )
        except IntegrationError as exc:
            db.rollback()
            job = db.get(IntegrationSyncJob, job.id)
            if job is not None:
                queue.fail(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
            db.commit()
            logger.error("integration execution failed", extra={"code": exc.code})
        except Exception as exc:  # noqa: BLE001 - never lose a job on an unexpected error
            db.rollback()
            job = db.get(IntegrationSyncJob, job.id)
            if job is not None:
                queue.fail(
                    db,
                    job,
                    code="unexpected_error",
                    message=str(exc),
                    retryable=job.attempts < job.max_attempts,
                )
            db.commit()
            logger.exception("unexpected integration error")
    return True


def schedule_tick() -> int:
    """Enqueue jobs for connectors whose interval elapsed."""
    engine = get_engine()
    with Session(engine) as db:
        created = scheduler.enqueue_due(db)
        db.commit()
        if created:
            logger.info("scheduled integration jobs", extra={"count": len(created)})
        return len(created)


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    worker_id = settings.integration_worker_id
    logger.info("integration worker started", extra={"worker_id": worker_id})
    last_schedule = 0.0
    while not STOP:
        if settings.integration_scheduler_enabled:
            now = time.monotonic()
            if now - last_schedule >= SCHEDULER_EVERY_SECONDS:
                last_schedule = now
                try:
                    schedule_tick()
                except Exception:  # noqa: BLE001 - scheduling must not stop the worker
                    logger.exception("scheduler tick failed")
        handled = run_once(worker_id)
        if not handled:
            time.sleep(settings.integration_worker_poll_seconds)
    logger.info("integration worker stopped", extra={"worker_id": worker_id})
    return 0


if __name__ == "__main__":
    sys.exit(main())
