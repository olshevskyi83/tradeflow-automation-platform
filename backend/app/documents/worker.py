"""Polling document worker: durable claim, timeout, retry and restart recovery."""

import logging
import signal
import sys
import time

from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_engine
from backend.app.documents.jobs import claim_next, complete, fail, recover_stale
from backend.app.documents.pipeline import ProcessingError, process_document
from backend.app.models import Document, DocumentProcessingJob

logger = logging.getLogger("tradeflow.documents.worker")
STOP = False


def _handle_signal(signum: int, frame: object) -> None:
    global STOP
    STOP = True
    logger.info("shutdown requested", extra={"signal": signum})


def run_once(worker_id: str) -> bool:
    """Process at most one job. Returns True when a job was handled."""
    engine = get_engine()
    with Session(engine) as db:
        recovered = recover_stale(db)
        if recovered:
            logger.warning("recovered stale jobs", extra={"count": recovered})
        job = claim_next(db, worker_id=worker_id)
        if job is None:
            db.commit()
            return False
        document = db.get(Document, job.document_id)
        try:
            if document is None:
                raise ProcessingError("document_missing", "document no longer exists")
            document.status = "processing"
            db.flush()
            result = process_document(db, document=document, job=job)
            complete(db, job, metrics={"duration_ms": result.duration_ms, "pages": result.pages})
            document.metadata_safe = {
                **document.metadata_safe,
                "last_job_id": str(job.id),
                "last_engine": result.engine,
                "last_duration_ms": result.duration_ms,
            }
            db.commit()
            logger.info(
                "document processed",
                extra={
                    "document_id": str(document.id),
                    "job_id": str(job.id),
                    "type": result.document_type,
                    "pages": result.pages,
                    "lines": result.lines,
                    "issues": result.issues,
                    "duration_ms": result.duration_ms,
                },
            )
        except ProcessingError as exc:
            db.rollback()
            job = db.get(DocumentProcessingJob, job.id)
            document = db.get(Document, job.document_id) if job else None
            if job is not None:
                fail(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
                if document is not None and job.status == "failed":
                    document.status = "failed"
            db.commit()
            logger.error(
                "document processing failed",
                extra={"job_id": str(job.id) if job else None, "code": exc.code},
            )
        except Exception as exc:  # noqa: BLE001 - never lose a job on an unexpected error
            db.rollback()
            job = db.get(DocumentProcessingJob, job.id)
            document = db.get(Document, job.document_id) if job else None
            if job is not None:
                fail(
                    db,
                    job,
                    code="unexpected_error",
                    message=str(exc),
                    retryable=job.attempts < job.max_attempts,
                )
                if document is not None and job.status == "failed":
                    document.status = "failed"
            db.commit()
            logger.exception(
                "unexpected processing error", extra={"job_id": str(job.id) if job else None}
            )
    return True


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    worker_id = settings.document_worker_id
    logger.info("document worker started", extra={"worker_id": worker_id})
    while not STOP:
        handled = run_once(worker_id)
        if not handled:
            time.sleep(settings.document_worker_poll_seconds)
    logger.info("document worker stopped", extra={"worker_id": worker_id})
    return 0


if __name__ == "__main__":
    sys.exit(main())
