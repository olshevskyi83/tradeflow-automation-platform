"""Operations worker: durable scheduler loop executing background jobs."""

import logging
import os
import signal
import sys
import time
from pathlib import Path

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_engine
from backend.app.operations.scheduler import run_cycle

logger = logging.getLogger("tradeflow.operations.worker")
STOP = False
HEARTBEAT = Path(os.environ.get("TRADEFLOW_OPERATIONS_HEARTBEAT", "/tmp/tradeflow-ops.heartbeat"))


def _handle_signal(signum: int, frame: object) -> None:
    global STOP
    STOP = True
    logger.info("shutdown requested", extra={"signal": signum})


def _heartbeat() -> None:
    """Publish liveness for the container healthcheck; workers expose no HTTP endpoint."""
    try:
        HEARTBEAT.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:  # pragma: no cover - a read-only filesystem must not stop the worker
        logger.warning("heartbeat write failed", extra={"path": str(HEARTBEAT)})


def run_once(worker_id: str | None = None, *, max_jobs: int | None = None) -> dict:
    """Run a single scheduler iteration and return a bounded summary."""
    settings = get_settings()
    identity = worker_id or settings.operations_worker_id
    with Session(get_engine()) as db:
        summary = run_cycle(
            db,
            worker_id=identity,
            max_jobs=max_jobs if max_jobs is not None else settings.operations_job_batch,
        )
    if summary["jobs_executed"] or summary["jobs_created"]:
        logger.info("scheduler cycle", extra=summary)
    return summary


def serve(poll_seconds: float | None = None) -> int:
    """Poll the scheduler until a termination signal is received."""
    settings = get_settings()
    interval = poll_seconds if poll_seconds is not None else settings.operations_poll_seconds
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    logger.info("operations worker started", extra={"worker_id": settings.operations_worker_id})
    failures = 0
    while not STOP:
        try:
            run_once()
            _heartbeat()
            failures = 0
        except Exception:  # noqa: BLE001 - the worker must survive transient database errors
            failures += 1
            logger.exception("scheduler cycle failed", extra={"consecutive_failures": failures})
            time.sleep(min(30.0, interval * failures))
            continue
        time.sleep(interval)
    logger.info("operations worker stopped", extra={"worker_id": settings.operations_worker_id})
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level, stream=sys.stdout)
    raise SystemExit(serve())
