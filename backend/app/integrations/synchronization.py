"""Synchronization pipeline shared by manual, scheduled and retried executions."""

import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.integrations import registry, staging
from backend.app.integrations.discrepancies import CandidateDiscrepancy, persist
from backend.app.integrations.execution import (
    add_event,
    complete_execution,
    fail_execution,
    start_execution,
    update_health,
)
from backend.app.integrations.types import FetchResult, IntegrationError
from backend.app.models import (
    ImportBatch,
    IntegrationConnection,
    IntegrationExecution,
    Supplier,
    SynchronizationCursor,
)

CURSOR_RESOURCE = "supplier_catalog"


def _cursor_value(db: Session, connection: IntegrationConnection) -> str | None:
    cursor = db.scalar(
        select(SynchronizationCursor).where(
            SynchronizationCursor.organization_id == connection.organization_id,
            SynchronizationCursor.connection_id == connection.id,
            SynchronizationCursor.resource == CURSOR_RESOURCE,
        )
    )
    return cursor.cursor_value if cursor else None


def _supplier_for(db: Session, connection: IntegrationConnection) -> Supplier:
    if connection.supplier_id is None:
        raise IntegrationError("configuration_invalid", "connector is not linked to a supplier")
    supplier = db.scalar(
        select(Supplier).where(
            Supplier.organization_id == connection.organization_id,
            Supplier.id == connection.supplier_id,
        )
    )
    if supplier is None:
        raise IntegrationError("configuration_invalid", "linked supplier no longer exists")
    return supplier


def _counters(
    result: FetchResult, outcome: staging.StagingOutcome, applied: dict[str, int] | None
) -> dict[str, int]:
    counters = {
        "records_retrieved": len(result.records) if result.records else outcome.batch.total_records,
        "records_parsed": outcome.batch.total_records,
        "records_valid": outcome.batch.valid_records,
        "records_invalid": outcome.batch.invalid_records,
        "discrepancy_count": outcome.discrepancies,
        "records_skipped": outcome.batch.records_skipped,
        "records_inserted": 0,
        "records_updated": 0,
        "records_unchanged": outcome.batch.records_unchanged,
    }
    if applied:
        counters.update(
            {
                "records_inserted": applied.get("inserted", 0),
                "records_updated": applied.get("updated", 0),
                "records_unchanged": applied.get("unchanged", 0),
                "records_skipped": applied.get("skipped", 0),
            }
        )
    return counters


def _duplicate_discrepancy(
    db: Session,
    *,
    connection: IntegrationConnection,
    supplier: Supplier,
    batch: ImportBatch,
) -> None:
    persist(
        db,
        organization_id=connection.organization_id,
        supplier_id=supplier.id,
        batch_id=batch.id,
        connection_id=connection.id,
        candidate=CandidateDiscrepancy(
            category="conflicting_source_data",
            severity="info",
            supplier_sku=None,
            product_id=None,
            original_value={"duplicate_of_batch": str(batch.duplicate_of_id)},
            proposed_value={"batch_id": str(batch.id)},
        ),
    )


def render_records(result: FetchResult) -> bytes:
    """Serialize retrieved API records into CSV so REST and SFTP share one parser."""
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "supplier_sku",
            "description",
            "unit",
            "unit_price",
            "currency",
            "lead_days",
            "effective_date",
            "minimum_order_quantity",
            "available",
            "category",
            "hs_code",
            "status",
        ]
    )
    for record in result.records:
        writer.writerow(
            [
                record.supplier_sku or "",
                record.description or "",
                record.unit or "",
                record.unit_price or "",
                record.currency or "",
                "" if record.lead_days is None else record.lead_days,
                record.effective_date or "",
                record.minimum_order_quantity or "",
                "" if record.available is None else str(record.available).lower(),
                record.category or "",
                record.hs_code or "",
                record.status or "",
            ]
        )
    return buffer.getvalue().encode()


def run_synchronization(
    db: Session,
    *,
    connection: IntegrationConnection,
    trigger_type: str = "manual",
    mode: str | None = None,
    actor_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
    job_id: uuid.UUID | None = None,
    retry_of_id: uuid.UUID | None = None,
    auto_apply: bool | None = None,
) -> IntegrationExecution:
    """Run one synchronization: retrieve, stage, validate, reconcile and optionally apply."""
    execution = start_execution(
        db,
        connection=connection,
        trigger_type=trigger_type,
        mode=mode or "incremental",
        actor_id=actor_id,
        correlation_id=correlation_id,
        job_id=job_id,
        retry_of_id=retry_of_id,
    )
    started = time.perf_counter()
    try:
        supplier = _supplier_for(db, connection)
        add_event(
            db,
            execution=execution,
            stage="connectivity",
            message="retrieving supplier catalog",
            detail={"connector_type": connection.connector_type},
        )
        cursor = _cursor_value(db, connection)
        result, _credentials = registry.retrieve(db, connection, mode=execution.mode, cursor=cursor)
        add_event(
            db,
            execution=execution,
            stage="retrieved",
            message="source data retrieved",
            detail={
                "pages": result.pages,
                "requests": result.requests,
                "bytes": result.byte_count,
                "records": len(result.records),
                "complete": result.complete,
            },
        )
        payload = result.payload if result.payload is not None else render_records(result)
        filename = result.file_name or f"catalog-{execution.external_key}.csv"
        source_type = "rest" if connection.connector_type == "supplier_rest" else "sftp"
        outcome = staging.create_batch(
            db,
            connection=connection,
            supplier=supplier,
            organization_id=connection.organization_id,
            source_type=source_type,
            filename=filename,
            payload=payload,
            mode=execution.mode,
            created_by_id=actor_id,
            execution_id=execution.id,
            source_reference=result.source_reference,
            idempotency_suffix=execution.external_key,
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        if outcome.duplicate_of is not None:
            return _finish_duplicate(
                db,
                execution=execution,
                connection=connection,
                supplier=supplier,
                outcome=outcome,
                result=result,
                cursor=cursor,
                duration_ms=duration_ms,
            )
        if outcome.error_code is not None:
            raise IntegrationError(
                outcome.error_code,
                "source data could not be parsed: " + "; ".join(outcome.warnings[:2]),
            )
        return _finish_staged(
            db,
            execution=execution,
            connection=connection,
            supplier=supplier,
            outcome=outcome,
            result=result,
            cursor=cursor,
            started=started,
            auto_apply=auto_apply,
        )
    except IntegrationError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        fail_execution(
            db, execution=execution, code=exc.code, message=exc.message, duration_ms=duration_ms
        )
        add_event(
            db,
            execution=execution,
            stage="failed",
            message=exc.message,
            level="error",
            detail={"code": exc.code},
        )
        update_health(db, connection=connection, healthy=False, code=exc.code, message=exc.message)
        return execution


def _finish_duplicate(
    db: Session,
    *,
    execution: IntegrationExecution,
    connection: IntegrationConnection,
    supplier: Supplier,
    outcome: staging.StagingOutcome,
    result: FetchResult,
    cursor: str | None,
    duration_ms: int,
) -> IntegrationExecution:
    """Duplicate source file: record the observation and apply nothing."""
    _duplicate_discrepancy(db, connection=connection, supplier=supplier, batch=outcome.batch)
    add_event(
        db,
        execution=execution,
        stage="duplicate_skipped",
        message="identical source file was already imported; nothing applied",
        level="warning",
        detail={"duplicate_of_batch": str(outcome.duplicate_of)},
    )
    complete_execution(
        db,
        execution=execution,
        outcome="succeeded",
        counters={
            "records_retrieved": len(result.records) or outcome.batch.total_records,
            "records_skipped": len(result.records) or outcome.batch.total_records,
            "discrepancy_count": 1,
        },
        duration_ms=duration_ms,
        page_count=result.pages,
        request_count=result.requests,
        source_reference=result.source_reference,
        cursor_before=cursor,
        cursor_after=cursor,
        metrics={"duplicate_file": True, "batch_id": str(outcome.batch.id)},
    )
    update_health(db, connection=connection, healthy=True)
    return execution


def _finish_staged(
    db: Session,
    *,
    execution: IntegrationExecution,
    connection: IntegrationConnection,
    supplier: Supplier,
    outcome: staging.StagingOutcome,
    result: FetchResult,
    cursor: str | None,
    started: float,
    auto_apply: bool | None,
) -> IntegrationExecution:
    """Complete the run after staging, applying automatically only under policy."""
    settings = get_settings()
    add_event(
        db,
        execution=execution,
        stage="staged",
        message="records staged and validated",
        detail={
            "batch_id": str(outcome.batch.id),
            "total": outcome.batch.total_records,
            "valid": outcome.batch.valid_records,
            "invalid": outcome.batch.invalid_records,
            "discrepancies": outcome.discrepancies,
            "status": outcome.batch.status,
        },
    )
    applied: dict[str, int] | None = None
    should_apply = settings.integration_auto_apply if auto_apply is None else auto_apply
    if should_apply and outcome.batch.status == "ready_to_apply":
        approval = staging.approve_batch(
            db,
            batch=outcome.batch,
            supplier=supplier,
            actor_id=execution.requested_by_id,
            cursor_resource=CURSOR_RESOURCE,
            cursor_value=result.next_cursor,
        )
        applied = {
            "inserted": approval.inserted,
            "updated": approval.updated,
            "unchanged": approval.unchanged,
            "skipped": approval.skipped,
        }
        add_event(
            db,
            execution=execution,
            stage="applied",
            message="staged records applied to the catalog",
            detail=applied,
        )
    duration_ms = int((time.perf_counter() - started) * 1000)
    complete_execution(
        db,
        execution=execution,
        outcome="succeeded",
        counters=_counters(result, outcome, applied),
        duration_ms=duration_ms,
        page_count=result.pages,
        request_count=result.requests,
        cursor_before=cursor,
        cursor_after=result.next_cursor if applied else cursor,
        source_reference=result.source_reference,
        metrics={
            "batch_id": str(outcome.batch.id),
            "batch_status": outcome.batch.status,
            "auto_applied": applied is not None,
            "warnings": outcome.warnings[:10],
        },
    )
    update_health(db, connection=connection, healthy=True)
    add_event(
        db,
        execution=execution,
        stage="completed",
        message="synchronization completed",
        detail={"duration_ms": duration_ms},
    )
    return execution
