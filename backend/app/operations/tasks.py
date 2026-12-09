"""Background task handlers reusing existing domain services."""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import BackgroundJob, IntegrationConnection, PurchaseOrder, Shipment
from backend.app.operations.scheduler import JobError

TERMINAL_SHIPMENT_STATUSES = ("delivered", "cancelled")
SUPPLIER_CONNECTORS = ("supplier_rest", "supplier_sftp", "supplier_api")
ERP_KINDS = ("erp", "reference_erp", "erp_rest")
MAX_ORDERS_PER_RUN = 5
# integration_connection.status is constrained to enabled|disabled; scheduled jobs use enabled.
ENABLED_CONNECTOR_STATUS = "enabled"


def _supplier_sync(db: Session, job: BackgroundJob) -> dict:
    from backend.app.integrations.synchronization import run_synchronization

    connections = db.scalars(
        select(IntegrationConnection).where(
            IntegrationConnection.organization_id == job.organization_id,
            IntegrationConnection.status == ENABLED_CONNECTOR_STATUS,
            IntegrationConnection.connector_type.in_(SUPPLIER_CONNECTORS),
        )
    ).all()
    synced = 0
    failures: list[str] = []
    for connection in connections:
        if connection.supplier_id is None:
            continue
        try:
            run_synchronization(
                db,
                connection=connection,
                trigger_type="scheduled",
                correlation_id=job.correlation_id,
            )
            synced += 1
        except Exception as exc:  # noqa: BLE001 - one supplier must not block the schedule
            db.rollback()
            failures.append(f"{connection.id}: {type(exc).__name__}")
    if connections and not synced:
        raise JobError("supplier_sync_failed", "; ".join(failures)[:400])
    return {"connections": len(connections), "synchronized": synced, "failures": failures}


def _shipment_tracking(db: Session, job: BackgroundJob) -> dict:
    from backend.app.logistics.carrier import sync_tracking

    shipments = db.scalars(
        select(Shipment).where(
            Shipment.organization_id == job.organization_id,
            Shipment.carrier_connection_id.is_not(None),
            Shipment.status.not_in(TERMINAL_SHIPMENT_STATUSES),
        )
    ).all()
    refreshed = 0
    failures: list[str] = []
    for shipment in shipments:
        connection = db.get(IntegrationConnection, shipment.carrier_connection_id)
        if connection is None or connection.status != ENABLED_CONNECTOR_STATUS:
            continue
        try:
            sync_tracking(
                db,
                shipment=shipment,
                connection=connection,
                actor_id=None,
                trigger="scheduled",
                correlation_id=job.correlation_id,
            )
            refreshed += 1
        except Exception as exc:  # noqa: BLE001 - carriers are isolated per shipment
            db.rollback()
            failures.append(f"{shipment.shipment_number}: {type(exc).__name__}")
    return {"candidates": len(shipments), "refreshed": refreshed, "failures": failures}


def _fx_rates(db: Session, job: BackgroundJob) -> dict:
    from backend.app.procurement.fx import ingest

    result = ingest(
        db,
        organization_id=job.organization_id,
        effective_date=date.today(),
        provider_name=None,
        mode="scheduled",
        actor_id=None,
    )
    import_id = getattr(result, "id", None)
    rates = getattr(result, "rate_count", None) or len(getattr(result, "rates", []) or [])
    return {"import_id": str(import_id) if import_id else None, "rates": rates}


def _erp_sync(db: Session, job: BackgroundJob) -> dict:
    from backend.app.procurement.erp import synchronize_order

    connection = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.organization_id == job.organization_id,
            IntegrationConnection.status == ENABLED_CONNECTOR_STATUS,
            IntegrationConnection.kind.in_(ERP_KINDS),
        )
    )
    if connection is None:
        raise JobError(
            "erp_connection_missing", "no active ERP connection configured", retryable=False
        )
    orders = db.scalars(
        select(PurchaseOrder)
        .where(
            PurchaseOrder.organization_id == job.organization_id,
            PurchaseOrder.status == "confirmed",
            PurchaseOrder.erp_synced_at.is_(None),
        )
        .limit(MAX_ORDERS_PER_RUN)
    ).all()
    exported = 0
    for order in orders:
        synchronize_order(
            db, order=order, connection=connection, actor_id=None, correlation_id=job.correlation_id
        )
        exported += 1
    return {"connection": connection.name, "orders_exported": exported}


def _report_schedule(db: Session, job: BackgroundJob) -> dict:
    from backend.app.reporting.reports import run_due

    executions = run_due(db, organization_id=job.organization_id)
    return {
        "generated": len(executions),
        "executions": [str(execution.id) for execution in executions],
    }


def _notification_dispatch(db: Session, job: BackgroundJob) -> dict:
    from backend.app.notifications.delivery import dispatch_pending

    return dispatch_pending(db, organization_id=job.organization_id)


def _retention_cleanup(db: Session, job: BackgroundJob) -> dict:
    from backend.app.retention.service import run_scheduled_cleanup

    return run_scheduled_cleanup(db, organization_id=job.organization_id)


TASK_HANDLERS: dict[str, Callable[[Session, BackgroundJob], dict]] = {
    "supplier_sync": _supplier_sync,
    "erp_sync": _erp_sync,
    "shipment_tracking": _shipment_tracking,
    "fx_rates": _fx_rates,
    "report_schedule": _report_schedule,
    "notification_dispatch": _notification_dispatch,
    "retention_cleanup": _retention_cleanup,
}


def run_task(db: Session, job: BackgroundJob) -> dict:
    """Dispatch a job to its handler, surfacing unknown kinds as terminal failures."""
    handler = TASK_HANDLERS.get(job.kind)
    if handler is None:
        raise JobError(
            "unknown_task_kind", f"no handler registered for {job.kind}", retryable=False
        )
    result = handler(db, job)
    result["finished_at"] = datetime.now(UTC).isoformat()
    return result


def enqueue_manual_job(
    db: Session,
    *,
    organization_id: uuid.UUID,
    kind: str,
    actor_id: uuid.UUID | None,
    idempotency_key: str | None = None,
    payload: dict | None = None,
) -> BackgroundJob:
    """Queue an operator-triggered run of a registered background task."""
    if kind not in TASK_HANDLERS:
        raise JobError("unknown_task_kind", f"unknown task kind {kind}", retryable=False)
    moment = datetime.now(UTC)
    key = idempotency_key or f"manual:{kind}:{uuid.uuid4()}"
    job = BackgroundJob(
        organization_id=organization_id,
        kind=kind,
        idempotency_key=key,
        status="pending",
        trigger="manual",
        payload=payload or {},
        available_at=moment,
        requested_by_id=actor_id,
    )
    db.add(job)
    db.flush()
    return job
