"""Integration execution lifecycle: creation, ordered events and health updates."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import (
    IntegrationConnection,
    IntegrationExecution,
    IntegrationExecutionEvent,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def start_execution(
    db: Session,
    *,
    connection: IntegrationConnection,
    trigger_type: str,
    mode: str,
    actor_id: uuid.UUID | None,
    correlation_id: str | None,
    job_id: uuid.UUID | None = None,
    retry_of_id: uuid.UUID | None = None,
) -> IntegrationExecution:
    """Create a running execution with a unique durable external key."""
    sequence = db.scalar(
        select(func.count(IntegrationExecution.id)).where(
            IntegrationExecution.organization_id == connection.organization_id,
            IntegrationExecution.connection_id == connection.id,
        )
    )
    execution = IntegrationExecution(
        organization_id=connection.organization_id,
        connection_id=connection.id,
        external_key=f"{trigger_type}-{mode}-{(sequence or 0) + 1}-{uuid.uuid4().hex[:8]}"[:150],
        outcome="running",
        retry_count=0,
        trigger_type=trigger_type,
        mode=mode,
        started_at=utc_now(),
        requested_by_id=actor_id,
        correlation_id=correlation_id,
        job_id=job_id,
        retry_of_id=retry_of_id,
    )
    db.add(execution)
    db.flush()
    add_event(db, execution=execution, stage="started", message="synchronization started")
    return execution


def add_event(
    db: Session,
    *,
    execution: IntegrationExecution,
    stage: str,
    message: str,
    level: str = "info",
    detail: dict[str, Any] | None = None,
) -> None:
    """Append an ordered, sanitized timeline event."""
    next_sequence = (
        db.scalar(
            select(func.max(IntegrationExecutionEvent.sequence)).where(
                IntegrationExecutionEvent.organization_id == execution.organization_id,
                IntegrationExecutionEvent.execution_id == execution.id,
            )
        )
        or 0
    ) + 1
    db.add(
        IntegrationExecutionEvent(
            organization_id=execution.organization_id,
            execution_id=execution.id,
            sequence=next_sequence,
            stage=stage[:40],
            level=level,
            message=message[:300],
            detail=detail or {},
        )
    )
    db.flush()


def complete_execution(
    db: Session,
    *,
    execution: IntegrationExecution,
    outcome: str,
    counters: dict[str, int],
    duration_ms: int,
    page_count: int = 0,
    request_count: int = 0,
    cursor_before: str | None = None,
    cursor_after: str | None = None,
    source_reference: str | None = None,
    metrics: dict[str, Any] | None = None,
) -> IntegrationExecution:
    execution.outcome = outcome
    execution.completed_at = utc_now()
    execution.duration_ms = duration_ms
    execution.page_count = page_count
    execution.request_count = request_count
    for field_name, value in counters.items():
        if hasattr(execution, field_name):
            setattr(execution, field_name, int(value))
    execution.cursor_before = (cursor_before or "")[:200] or None
    execution.cursor_after = (cursor_after or "")[:200] or None
    execution.source_reference = (source_reference or "")[:300] or None
    execution.metrics = metrics or {}
    db.flush()
    return execution


def fail_execution(
    db: Session,
    *,
    execution: IntegrationExecution,
    code: str,
    message: str,
    duration_ms: int | None = None,
) -> IntegrationExecution:
    execution.outcome = "failed"
    execution.completed_at = utc_now()
    execution.duration_ms = duration_ms if duration_ms is not None else execution.duration_ms
    execution.error_code = code[:60]
    execution.error_message = message[:500]
    db.flush()
    return execution


def update_health(
    db: Session,
    *,
    connection: IntegrationConnection,
    healthy: bool,
    code: str | None = None,
    message: str | None = None,
) -> None:
    """Record connector health and the last success or failure timestamps."""
    connection.health_status = "healthy" if healthy else "unreachable"
    connection.health_checked_at = utc_now()
    if healthy:
        connection.last_success_at = utc_now()
        connection.last_error_code = None
        connection.last_error_message = None
    else:
        connection.last_failure_at = utc_now()
        connection.last_error_code = (code or "")[:60] or None
        connection.last_error_message = (message or "")[:500] or None
    db.flush()


def has_active_execution(db: Session, *, connection_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(IntegrationExecution.id).where(
                IntegrationExecution.connection_id == connection_id,
                IntegrationExecution.outcome == "running",
            )
        )
        is not None
    )
