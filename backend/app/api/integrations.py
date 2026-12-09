"""Organization-scoped supplier integration API: connectors, executions, imports, discrepancies."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.common import Page, scoped
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.integrations import queue, registry, staging
from backend.app.integrations.catalog_profiles import profile_catalog
from backend.app.integrations.secrets import store_secret
from backend.app.integrations.types import IntegrationError
from backend.app.models import (
    ImportBatch,
    IntegrationConnection,
    IntegrationExecution,
    IntegrationExecutionEvent,
    IntegrationSyncJob,
    Product,
    ProductPrice,
    Supplier,
    SupplierDiscrepancy,
    SupplierProduct,
    User,
)
from backend.app.security.auth import require
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

Reader = Annotated[User, Depends(require("integration.read"))]
Writer = Annotated[User, Depends(require("integration.write"))]
Executor = Annotated[User, Depends(require("integration.execute"))]
ImportReviewer = Annotated[User, Depends(require("integration.import.review"))]
ImportApprover = Annotated[User, Depends(require("integration.import.approve"))]
DiscrepancyResolver = Annotated[User, Depends(require("integration.discrepancy.resolve"))]

CREDENTIAL_FIELDS = {
    "api_key": "http_api_key",
    "bearer_token": "http_bearer",
    "password": "sftp_password",
    "private_key": "sftp_private_key",
}


def _correlation(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unknown")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {message}")


def _audit(
    db: Session,
    request: Request,
    actor: User,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    metadata: dict[str, Any] | None = None,
) -> None:
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        correlation_id=_correlation(request),
        metadata_safe=metadata or {},
    )


class Credentials(BaseModel):
    """Write-only credential payload; values are never returned by the API."""

    api_key: str | None = Field(default=None, min_length=1, max_length=4000)
    bearer_token: str | None = Field(default=None, min_length=1, max_length=4000)
    basic_username: str | None = Field(default=None, min_length=1, max_length=120)
    password: str | None = Field(default=None, min_length=1, max_length=4000)
    private_key: str | None = Field(default=None, min_length=1, max_length=20000)


class ConnectionData(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    connector_type: Literal["supplier_rest", "supplier_sftp", "manual_upload", "carrier_rest"]
    supplier_id: uuid.UUID | None = None
    enabled: bool = False
    base_url: str | None = Field(default=None, max_length=500)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    auth_method: Literal["none", "api_key", "bearer", "basic", "password", "private_key"] = "none"
    remote_directory: str | None = Field(default=None, max_length=500)
    file_patterns: list[str] = Field(default_factory=list, max_length=10)
    parser_profile: str = Field(default="supplier_catalog_v1", max_length=80)
    page_size: int = Field(default=100, ge=1, le=1000)
    request_timeout_seconds: int = Field(default=30, ge=1, le=300)
    max_retries: int = Field(default=3, ge=0, le=10)
    schedule_interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    known_hosts_path: str | None = Field(default=None, max_length=500)
    allow_private_network: bool = False
    api_key_header: str | None = Field(default=None, max_length=80)
    credentials: Credentials | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> "ConnectionData":
        if self.connector_type == "carrier_rest":
            if not self.base_url:
                raise ValueError("carrier connectors require a carrier API base URL")
            parts = urlsplit(self.base_url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError("carrier base URL must be an absolute http or https URL")
            if self.auth_method not in {"none", "api_key", "bearer"}:
                raise ValueError("carrier connectors support none, api_key or bearer auth")
        if self.connector_type == "supplier_rest":
            if not self.base_url:
                raise ValueError("REST connectors require a base URL")
            parts = urlsplit(self.base_url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError("base URL must be an absolute http or https URL")
            if self.auth_method in {"password", "private_key"}:
                raise ValueError("REST connectors cannot use SFTP authentication")
        if self.connector_type == "supplier_sftp":
            if not self.host:
                raise ValueError("SFTP connectors require a host")
            if self.auth_method not in {"password", "private_key"}:
                raise ValueError("SFTP connectors require password or private-key authentication")
            if not self.known_hosts_path:
                raise ValueError("SFTP connectors require a known_hosts path")
        if self.connector_type == "manual_upload" and self.auth_method != "none":
            raise ValueError("manual upload connectors do not authenticate")
        if self.auth_method in {"api_key", "bearer", "basic", "password"} and not self.credentials:
            raise ValueError("the selected authentication method requires a credential")
        if self.schedule_interval_seconds and not self.enabled:
            raise ValueError("a schedule requires the connector to be enabled")
        return self


class ConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    base_url: str | None = Field(default=None, max_length=500)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    auth_method: Literal["none", "api_key", "bearer", "basic", "password", "private_key"] | None = (
        None
    )
    remote_directory: str | None = Field(default=None, max_length=500)
    file_patterns: list[str] | None = Field(default=None, max_length=10)
    parser_profile: str | None = Field(default=None, max_length=80)
    page_size: int | None = Field(default=None, ge=1, le=1000)
    request_timeout_seconds: int | None = Field(default=None, ge=1, le=300)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    schedule_interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    known_hosts_path: str | None = Field(default=None, max_length=500)
    allow_private_network: bool | None = None
    api_key_header: str | None = Field(default=None, max_length=80)
    credentials: Credentials | None = None


class SyncRequest(BaseModel):
    mode: Literal["incremental", "full"] = "incremental"


class ResolutionRequest(BaseModel):
    action: Literal["accept", "reject", "dismiss"]
    comment: str | None = Field(default=None, max_length=500)


def connection_view(connection: IntegrationConnection) -> dict[str, Any]:
    """Project a connector without any credential material."""
    return {
        "id": connection.id,
        "name": connection.name,
        "connector_type": connection.connector_type,
        "supplier_id": connection.supplier_id,
        "partner_id": connection.partner_id,
        "enabled": connection.status == "enabled",
        "base_url": connection.base_url,
        "host": connection.host,
        "port": connection.port,
        "auth_method": connection.auth_method,
        "remote_directory": connection.remote_directory,
        "file_patterns": list(connection.file_patterns or []),
        "parser_profile": connection.parser_profile,
        "page_size": connection.page_size,
        "request_timeout_seconds": connection.request_timeout_seconds,
        "max_retries": connection.max_retries,
        "schedule_interval_seconds": connection.schedule_interval_seconds,
        "known_hosts_path": connection.known_hosts_path,
        "allow_private_network": connection.allow_private_network,
        "config_version": connection.config_version,
        "health_status": connection.health_status,
        "health_checked_at": connection.health_checked_at,
        "last_success_at": connection.last_success_at,
        "last_failure_at": connection.last_failure_at,
        "last_error_code": connection.last_error_code,
        "last_error_message": connection.last_error_message,
        "has_stored_credential": bool(connection.secret_ref),
        "created_at": connection.created_at,
        "updated_at": connection.updated_at,
    }


def execution_view(execution: IntegrationExecution) -> dict[str, Any]:
    return {
        "id": execution.id,
        "connection_id": execution.connection_id,
        "external_key": execution.external_key,
        "trigger_type": execution.trigger_type,
        "mode": execution.mode,
        "outcome": execution.outcome,
        "started_at": execution.started_at,
        "completed_at": execution.completed_at,
        "duration_ms": execution.duration_ms,
        "records_retrieved": execution.records_retrieved,
        "records_parsed": execution.records_parsed,
        "records_valid": execution.records_valid,
        "records_invalid": execution.records_invalid,
        "records_inserted": execution.records_inserted,
        "records_updated": execution.records_updated,
        "records_unchanged": execution.records_unchanged,
        "records_skipped": execution.records_skipped,
        "discrepancy_count": execution.discrepancy_count,
        "page_count": execution.page_count,
        "request_count": execution.request_count,
        "retry_count": execution.retry_count,
        "error_code": execution.error_code,
        "error_message": execution.error_message,
        "source_reference": execution.source_reference,
        "cursor_before": execution.cursor_before,
        "cursor_after": execution.cursor_after,
        "metrics": execution.metrics or {},
        "retry_of_id": execution.retry_of_id,
    }


def batch_view(batch: ImportBatch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "connection_id": batch.connection_id,
        "supplier_id": batch.supplier_id,
        "execution_id": batch.execution_id,
        "source_type": batch.source_type,
        "status": batch.status,
        "parser_profile": batch.parser_profile,
        "mode": batch.mode,
        "total_records": batch.total_records,
        "valid_records": batch.valid_records,
        "invalid_records": batch.invalid_records,
        "records_inserted": batch.records_inserted,
        "records_updated": batch.records_updated,
        "records_unchanged": batch.records_unchanged,
        "records_skipped": batch.records_skipped,
        "discrepancy_count": batch.discrepancy_count,
        "duplicate_of_id": batch.duplicate_of_id,
        "error_code": batch.error_code,
        "error_message": batch.error_message,
        "notes": batch.notes,
        "applied_at": batch.applied_at,
        "created_at": batch.created_at,
    }


def discrepancy_view(discrepancy: SupplierDiscrepancy) -> dict[str, Any]:
    return {
        "id": discrepancy.id,
        "batch_id": discrepancy.batch_id,
        "connection_id": discrepancy.connection_id,
        "supplier_id": discrepancy.supplier_id,
        "product_id": discrepancy.product_id,
        "supplier_sku": discrepancy.supplier_sku,
        "category": discrepancy.category,
        "severity": discrepancy.severity,
        "status": discrepancy.status,
        "original_value": discrepancy.original_value or {},
        "proposed_value": discrepancy.proposed_value or {},
        "resolution_action": discrepancy.resolution_action,
        "resolved_at": discrepancy.resolved_at,
        "resolved_by_id": discrepancy.resolved_by_id,
        "review_comment": discrepancy.review_comment,
        "detected_at": discrepancy.detected_at,
    }


def _supplier_or_404(
    db: Session, *, organization_id: uuid.UUID, supplier_id: uuid.UUID
) -> Supplier:
    return scoped(db, Supplier, organization_id, supplier_id)


def apply_payload(
    connection: IntegrationConnection, payload: ConnectionData | ConnectionUpdate
) -> None:
    """Copy validated configuration onto the entity, never onto credential columns."""
    fields = (
        "name",
        "base_url",
        "host",
        "port",
        "auth_method",
        "remote_directory",
        "file_patterns",
        "parser_profile",
        "page_size",
        "request_timeout_seconds",
        "max_retries",
        "schedule_interval_seconds",
        "known_hosts_path",
        "allow_private_network",
    )
    for field_name in fields:
        value = getattr(payload, field_name, None)
        if value is not None:
            setattr(connection, field_name, value)
    if isinstance(payload, ConnectionData):
        connection.connector_type = payload.connector_type
        connection.kind = payload.connector_type
        connection.status = "enabled" if payload.enabled else "disabled"
    elif payload.enabled is not None:
        connection.status = "enabled" if payload.enabled else "disabled"
    metadata = dict(connection.metadata_safe or {})
    if payload.api_key_header is not None:
        metadata["api_key_header"] = payload.api_key_header or None
    credentials = payload.credentials
    if credentials is not None and credentials.basic_username:
        metadata["basic_username"] = credentials.basic_username
    connection.metadata_safe = metadata


def store_credentials(
    db: Session,
    *,
    connection: IntegrationConnection,
    credentials: Credentials | None,
    actor_id: uuid.UUID,
) -> list[str]:
    """Encrypt and persist supplied credentials; returns the purposes written."""
    if credentials is None:
        return []
    written: list[str] = []
    for attribute, purpose in CREDENTIAL_FIELDS.items():
        value = getattr(credentials, attribute, None)
        if value:
            store_secret(
                db,
                connection=connection,
                purpose=purpose,
                plaintext=value,
                actor_id=actor_id,
            )
            written.append(purpose)
    if credentials.basic_username:
        password = credentials.password
        if password:
            store_secret(
                db,
                connection=connection,
                purpose="http_basic",
                plaintext=password,
                actor_id=actor_id,
            )
            written.append("http_basic")
    return written


def _connection_in_org(
    db: Session, *, organization_id: uuid.UUID, connection_id: uuid.UUID
) -> IntegrationConnection:
    return scoped(db, IntegrationConnection, organization_id, connection_id)


@router.get("/profiles")
def list_profiles(actor: Reader) -> dict[str, Any]:
    return {"profiles": profile_catalog()}


@router.get("/overview")
def overview(db: Annotated[Session, Depends(get_db)], actor: Reader) -> dict[str, Any]:
    """Authoritative server-side aggregation for the integration workspace."""
    org = actor.organization_id
    connections = db.scalars(
        select(IntegrationConnection).where(IntegrationConnection.organization_id == org)
    ).all()
    executions = db.execute(
        select(IntegrationExecution.outcome, func.count(IntegrationExecution.id))
        .where(IntegrationExecution.organization_id == org)
        .group_by(IntegrationExecution.outcome)
    ).all()
    batches = db.execute(
        select(ImportBatch.status, func.count(ImportBatch.id))
        .where(ImportBatch.organization_id == org)
        .group_by(ImportBatch.status)
    ).all()
    discrepancies = db.execute(
        select(SupplierDiscrepancy.severity, func.count(SupplierDiscrepancy.id))
        .where(
            SupplierDiscrepancy.organization_id == org,
            SupplierDiscrepancy.status == "open",
        )
        .group_by(SupplierDiscrepancy.severity)
    ).all()
    last_success = db.scalar(
        select(func.max(IntegrationExecution.completed_at)).where(
            IntegrationExecution.organization_id == org,
            IntegrationExecution.outcome == "succeeded",
        )
    )
    return {
        "connections": {
            "total": len(connections),
            "enabled": sum(1 for item in connections if item.status == "enabled"),
            "healthy": sum(1 for item in connections if item.health_status == "healthy"),
            "unreachable": sum(1 for item in connections if item.health_status == "unreachable"),
        },
        "executions": {outcome: count for outcome, count in executions},
        "active_executions": db.scalar(
            select(func.count(IntegrationExecution.id)).where(
                IntegrationExecution.organization_id == org,
                IntegrationExecution.outcome == "running",
            )
        )
        or 0,
        "queued_jobs": db.scalar(
            select(func.count(IntegrationSyncJob.id)).where(
                IntegrationSyncJob.organization_id == org,
                IntegrationSyncJob.status == "queued",
            )
        )
        or 0,
        "imports": {status: count for status, count in batches},
        "pending_imports": db.scalar(
            select(func.count(ImportBatch.id)).where(
                ImportBatch.organization_id == org,
                ImportBatch.status.in_(("review_required", "ready_to_apply")),
            )
        )
        or 0,
        "open_discrepancies": {severity: count for severity, count in discrepancies},
        "open_discrepancy_total": sum(count for _severity, count in discrepancies),
        "last_successful_execution_at": last_success,
        "recent_executions": [
            execution_view(item)
            for item in db.scalars(
                select(IntegrationExecution)
                .where(IntegrationExecution.organization_id == org)
                .order_by(IntegrationExecution.started_at.desc())
                .limit(5)
            ).all()
        ],
    }


@router.get("/connections")
def list_connections(
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
    page: Annotated[Page, Depends()],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    connector_type: str | None = None,
    supplier_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    query = select(IntegrationConnection).where(
        IntegrationConnection.organization_id == actor.organization_id
    )
    if status_filter:
        query = query.where(IntegrationConnection.status == status_filter)
    if connector_type:
        query = query.where(IntegrationConnection.connector_type == connector_type)
    if supplier_id:
        query = query.where(IntegrationConnection.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(IntegrationConnection.name).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [connection_view(row) for row in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/connections", status_code=201)
def create_connection(
    payload: ConnectionData,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: Writer,
) -> dict[str, Any]:
    supplier = None
    if payload.supplier_id is not None:
        supplier = _supplier_or_404(
            db, organization_id=actor.organization_id, supplier_id=payload.supplier_id
        )
    elif payload.connector_type != "carrier_rest":
        raise _error(422, "validation_error", "supplier_id is required for this connector type")
    connection = IntegrationConnection(
        organization_id=actor.organization_id,
        name=payload.name,
        supplier_id=supplier.id if supplier else None,
        connector_type=payload.connector_type,
        kind=payload.connector_type,
        partner_id=supplier.external_id if supplier else None,
        status="disabled",
        metadata_safe={},
    )
    apply_payload(connection, payload)
    db.add(connection)
    db.flush()
    written = store_credentials(
        db, connection=connection, credentials=payload.credentials, actor_id=actor.id
    )
    _audit(
        db,
        request,
        actor,
        "integration.connection.created",
        "integration_connection",
        connection.id,
        {
            "connector_type": connection.connector_type,
            "enabled": connection.status == "enabled",
            "credentials_written": written,
        },
    )
    db.commit()
    return connection_view(connection)


@router.get("/connections/{connection_id}")
def get_connection(
    connection_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
) -> dict[str, Any]:
    connection = _connection_in_org(
        db, organization_id=actor.organization_id, connection_id=connection_id
    )
    return connection_view(connection)


@router.patch("/connections/{connection_id}")
def update_connection(
    connection_id: uuid.UUID,
    payload: ConnectionUpdate,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: Writer,
) -> dict[str, Any]:
    connection = _connection_in_org(
        db, organization_id=actor.organization_id, connection_id=connection_id
    )
    previous_status = connection.status
    apply_payload(connection, payload)
    connection.config_version += 1
    written = store_credentials(
        db, connection=connection, credentials=payload.credentials, actor_id=actor.id
    )
    action = "integration.connection.updated"
    if previous_status != connection.status:
        action = (
            "integration.connection.enabled"
            if connection.status == "enabled"
            else "integration.connection.disabled"
        )
    _audit(
        db,
        request,
        actor,
        action,
        "integration_connection",
        connection.id,
        {"config_version": connection.config_version, "credentials_rotated": written},
    )
    db.commit()
    return connection_view(connection)


@router.post("/connections/{connection_id}/test")
def test_connection(
    connection_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: Executor,
) -> dict[str, Any]:
    connection = _connection_in_org(
        db, organization_id=actor.organization_id, connection_id=connection_id
    )
    try:
        outcome = registry.test_connectivity(db, connection)
    except IntegrationError as exc:
        connection.health_status = "unreachable"
        connection.health_checked_at = datetime.now(UTC)
        connection.last_error_code = exc.code[:60]
        connection.last_error_message = exc.message[:500]
        _audit(
            db,
            request,
            actor,
            "integration.connectivity.tested",
            "integration_connection",
            connection.id,
            {"result": "failed", "code": exc.code},
        )
        db.commit()
        raise _error(422, exc.code, exc.message) from exc
    connection.health_status = "healthy"
    connection.health_checked_at = datetime.now(UTC)
    connection.last_error_code = None
    connection.last_error_message = None
    _audit(
        db,
        request,
        actor,
        "integration.connectivity.tested",
        "integration_connection",
        connection.id,
        {"result": "ok", "duration_ms": outcome.get("duration_ms")},
    )
    db.commit()
    return {"result": "ok", **outcome}


@router.post("/connections/{connection_id}/synchronizations", status_code=202)
def start_synchronization(
    connection_id: uuid.UUID,
    payload: SyncRequest,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: Executor,
) -> dict[str, Any]:
    """Enqueue a synchronization; the worker executes the shared pipeline."""
    connection = _connection_in_org(
        db, organization_id=actor.organization_id, connection_id=connection_id
    )
    if connection.status != "enabled":
        raise _error(409, "connector_disabled", "enable the connector before synchronizing")
    try:
        queue.ensure_idle(db, connection_id=connection.id)
    except IntegrationError as exc:
        raise _error(409, exc.code, exc.message) from exc
    job = queue.enqueue(
        db,
        connection=connection,
        mode=payload.mode,
        trigger_type="manual",
        requested_by_id=actor.id,
        correlation_id=_correlation(request),
    )
    _audit(
        db,
        request,
        actor,
        "integration.synchronization.requested",
        "integration_sync_job",
        job.id,
        {"mode": payload.mode, "connection_id": str(connection.id)},
    )
    db.commit()
    return {"job_id": job.id, "status": job.status, "mode": job.mode}


@router.get("/executions")
def list_executions(
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
    page: Annotated[Page, Depends()],
    connection_id: uuid.UUID | None = None,
    outcome: str | None = None,
    sort: Annotated[str, Query(pattern=r"^-?(started_at|duration_ms|records_updated)$")] = (
        "-started_at"
    ),
) -> dict[str, Any]:
    query = select(IntegrationExecution).where(
        IntegrationExecution.organization_id == actor.organization_id
    )
    if connection_id:
        query = query.where(IntegrationExecution.connection_id == connection_id)
    if outcome:
        query = query.where(IntegrationExecution.outcome == outcome)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    descending = sort.startswith("-")
    column = getattr(IntegrationExecution, sort.lstrip("-"))
    ordered = column.desc() if descending else column.asc()
    rows = db.scalars(query.order_by(ordered).limit(page.limit).offset(page.offset)).all()
    return {
        "items": [execution_view(row) for row in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/executions/{execution_id}")
def get_execution(
    execution_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
) -> dict[str, Any]:
    execution = scoped(db, IntegrationExecution, actor.organization_id, execution_id)
    events = db.scalars(
        select(IntegrationExecutionEvent)
        .where(
            IntegrationExecutionEvent.organization_id == actor.organization_id,
            IntegrationExecutionEvent.execution_id == execution.id,
        )
        .order_by(IntegrationExecutionEvent.sequence)
    ).all()
    batches = db.scalars(
        select(ImportBatch).where(
            ImportBatch.organization_id == actor.organization_id,
            ImportBatch.execution_id == execution.id,
        )
    ).all()
    return {
        **execution_view(execution),
        "events": [
            {
                "sequence": event.sequence,
                "stage": event.stage,
                "level": event.level,
                "message": event.message,
                "detail": event.detail or {},
                "occurred_at": event.occurred_at,
            }
            for event in events
        ],
        "import_batches": [batch_view(batch) for batch in batches],
    }


@router.post("/executions/{execution_id}/retry", status_code=202)
def retry_execution(
    execution_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: Executor,
) -> dict[str, Any]:
    execution = scoped(db, IntegrationExecution, actor.organization_id, execution_id)
    connection = _connection_in_org(
        db, organization_id=actor.organization_id, connection_id=execution.connection_id
    )
    if execution.outcome not in {"failed", "cancelled"}:
        raise _error(409, "not_retryable", "only failed or cancelled executions can be retried")
    if execution.retry_count >= 3:
        raise _error(409, "retry_limit", "the retry limit for this execution was reached")
    try:
        queue.ensure_idle(db, connection_id=connection.id)
    except IntegrationError as exc:
        raise _error(409, exc.code, exc.message) from exc
    job = queue.enqueue(
        db,
        connection=connection,
        mode=execution.mode,
        trigger_type="retry",
        requested_by_id=actor.id,
        correlation_id=_correlation(request),
    )
    job.metrics = {"retry_of": str(execution.id), "retry_attempt": execution.retry_count + 1}
    execution.retry_count += 1
    _audit(
        db,
        request,
        actor,
        "integration.execution.retried",
        "integration_execution",
        execution.id,
        {"job_id": str(job.id), "retry_attempt": execution.retry_count},
    )
    db.commit()
    return {"job_id": job.id, "status": job.status, "retry_of": execution.id}


@router.get("/imports")
def list_imports(
    db: Annotated[Session, Depends(get_db)],
    actor: ImportReviewer,
    page: Annotated[Page, Depends()],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    supplier_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    query = select(ImportBatch).where(ImportBatch.organization_id == actor.organization_id)
    if status_filter:
        query = query.where(ImportBatch.status == status_filter)
    if supplier_id:
        query = query.where(ImportBatch.supplier_id == supplier_id)
    if connection_id:
        query = query.where(ImportBatch.connection_id == connection_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ImportBatch.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [batch_view(row) for row in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/imports/{batch_id}")
def get_import(
    batch_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: ImportReviewer,
) -> dict[str, Any]:
    batch = scoped(db, ImportBatch, actor.organization_id, batch_id)
    return {
        **batch_view(batch),
        "preview": staging.preview(db, batch=batch),
        "discrepancies": staging.discrepancy_summary(
            db, organization_id=actor.organization_id, batch_id=batch.id
        ),
    }


@router.post("/imports/{batch_id}/apply")
def apply_import(
    batch_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: ImportApprover,
) -> dict[str, Any]:
    batch = scoped(db, ImportBatch, actor.organization_id, batch_id)
    supplier = _supplier_or_404(
        db,
        organization_id=actor.organization_id,
        supplier_id=batch.supplier_id or uuid.uuid4(),
    )
    cursor_value: str | None = None
    if batch.execution_id is not None:
        execution = db.get(IntegrationExecution, batch.execution_id)
        if execution is not None:
            cursor_value = execution.cursor_after
    try:
        outcome = staging.approve_batch(
            db,
            batch=batch,
            supplier=supplier,
            actor_id=actor.id,
            cursor_resource="supplier_catalog" if batch.connection_id else None,
            cursor_value=cursor_value,
        )
    except IntegrationError as exc:
        db.rollback()
        raise _error(409, exc.code, exc.message) from exc
    _audit(
        db,
        request,
        actor,
        "integration.import.applied",
        "import_batch",
        batch.id,
        {
            "inserted": outcome.inserted,
            "updated": outcome.updated,
            "unchanged": outcome.unchanged,
            "skipped": outcome.skipped,
        },
    )
    db.commit()
    return {
        "batch_id": batch.id,
        "status": outcome.status,
        "inserted": outcome.inserted,
        "updated": outcome.updated,
        "unchanged": outcome.unchanged,
        "deactivated": outcome.deactivated,
        "skipped": outcome.skipped,
    }


@router.post("/imports/upload", status_code=201)
def upload_import(
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: ImportApprover,
    file: Annotated[UploadFile, File()],
    supplier_id: Annotated[uuid.UUID, Form()],
    connection_id: Annotated[uuid.UUID | None, Form()] = None,
    mode: Annotated[Literal["incremental", "full"], Form()] = "full",
) -> dict[str, Any]:
    """Manual CSV/XLSX upload through the same staging and reconciliation pipeline."""
    settings = get_settings()
    supplier = _supplier_or_404(db, organization_id=actor.organization_id, supplier_id=supplier_id)
    connection: IntegrationConnection | None = None
    if connection_id is not None:
        connection = _connection_in_org(
            db, organization_id=actor.organization_id, connection_id=connection_id
        )
    payload = file.file.read(settings.integration_max_file_bytes + 1)
    if len(payload) > settings.integration_max_file_bytes:
        raise _error(413, "file_too_large", "uploaded file exceeds the configured limit")
    filename = (file.filename or "upload.csv")[:255]
    if not filename.lower().endswith((".csv", ".xlsx", ".xlsm")):
        raise _error(422, "unsupported_file_type", "only CSV and XLSX uploads are accepted")
    outcome = staging.create_batch(
        db,
        connection=connection,
        supplier=supplier,
        organization_id=actor.organization_id,
        source_type="manual_upload",
        filename=filename,
        payload=payload,
        mode=mode,
        created_by_id=actor.id,
    )
    _audit(
        db,
        request,
        actor,
        "integration.import.uploaded",
        "import_batch",
        outcome.batch.id,
        {
            "filename": filename,
            "bytes": len(payload),
            "status": outcome.batch.status,
            "duplicate": outcome.duplicate_of is not None,
        },
    )
    db.commit()
    return {**batch_view(outcome.batch), "duplicate_of_id": outcome.duplicate_of}


@router.get("/discrepancies")
def list_discrepancies(
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
    page: Annotated[Page, Depends()],
    severity: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    supplier_id: uuid.UUID | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    query = select(SupplierDiscrepancy).where(
        SupplierDiscrepancy.organization_id == actor.organization_id
    )
    if severity:
        query = query.where(SupplierDiscrepancy.severity == severity)
    if status_filter:
        query = query.where(SupplierDiscrepancy.status == status_filter)
    if supplier_id:
        query = query.where(SupplierDiscrepancy.supplier_id == supplier_id)
    if category:
        query = query.where(SupplierDiscrepancy.category == category)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(SupplierDiscrepancy.detected_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [discrepancy_view(row) for row in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/discrepancies/{discrepancy_id}")
def get_discrepancy(
    discrepancy_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
) -> dict[str, Any]:
    discrepancy = scoped(db, SupplierDiscrepancy, actor.organization_id, discrepancy_id)
    return discrepancy_view(discrepancy)


@router.post("/discrepancies/{discrepancy_id}/resolve")
def resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    payload: ResolutionRequest,
    db: Annotated[Session, Depends(get_db)],
    request: Request,
    actor: DiscrepancyResolver,
) -> dict[str, Any]:
    discrepancy = scoped(db, SupplierDiscrepancy, actor.organization_id, discrepancy_id)
    if discrepancy.status != "open":
        raise _error(409, "already_resolved", "only open discrepancies can be resolved")
    if payload.action in {"accept", "reject"} and not payload.comment:
        raise _error(
            422, "comment_required", "accepting or rejecting a discrepancy requires a comment"
        )
    discrepancy.status = "dismissed" if payload.action == "dismiss" else "resolved"
    discrepancy.resolution_action = payload.action
    discrepancy.review_comment = payload.comment
    discrepancy.resolved_by_id = actor.id
    discrepancy.resolved_at = datetime.now(UTC)
    _audit(
        db,
        request,
        actor,
        "integration.discrepancy.resolved",
        "supplier_discrepancy",
        discrepancy.id,
        {
            "action": payload.action,
            "category": discrepancy.category,
            "severity": discrepancy.severity,
        },
    )
    db.commit()
    return discrepancy_view(discrepancy)


@router.get("/suppliers/{supplier_id}/catalog")
def supplier_catalog(
    supplier_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
    page: Annotated[Page, Depends()],
) -> dict[str, Any]:
    """Mapped supplier products with current terms and the linked connector."""
    _supplier_or_404(db, organization_id=actor.organization_id, supplier_id=supplier_id)
    query = (
        select(SupplierProduct, Product)
        .join(
            Product,
            (Product.id == SupplierProduct.product_id)
            & (Product.organization_id == SupplierProduct.organization_id),
        )
        .where(
            SupplierProduct.organization_id == actor.organization_id,
            SupplierProduct.supplier_id == supplier_id,
        )
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(SupplierProduct.supplier_sku).limit(page.limit).offset(page.offset)
    ).all()
    connection = db.scalar(
        select(IntegrationConnection)
        .where(
            IntegrationConnection.organization_id == actor.organization_id,
            IntegrationConnection.supplier_id == supplier_id,
        )
        .order_by(IntegrationConnection.last_success_at.desc().nulls_last())
    )
    items: list[dict[str, Any]] = []
    for mapping, product in rows:
        price = db.scalar(
            select(ProductPrice)
            .where(
                ProductPrice.organization_id == actor.organization_id,
                ProductPrice.supplier_product_id == mapping.id,
                ProductPrice.valid_to.is_(None),
            )
            .order_by(ProductPrice.valid_from.desc())
        )
        items.append(
            {
                "supplier_product_id": mapping.id,
                "product_id": product.id,
                "supplier_sku": mapping.supplier_sku,
                "internal_sku": product.sku,
                "description": product.description,
                "unit": product.unit,
                "hs_code": product.hs_code,
                "active": mapping.active,
                "product_active": product.active,
                "amount": price.amount if price else None,
                "currency_code": price.currency_code if price else None,
                "minimum_order_quantity": price.minimum_order_quantity if price else None,
                "lead_days": price.lead_days if price else None,
                "effective_from": price.valid_from if price else None,
                "recorded_at": price.updated_at if price else None,
            }
        )
    return {
        "items": items,
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
        "connection": connection_view(connection) if connection else None,
    }


@router.get("/price-history")
def price_history(
    db: Annotated[Session, Depends(get_db)],
    actor: Reader,
    supplier_product_id: uuid.UUID,
) -> dict[str, Any]:
    """Full price and lead-time revision history for one supplier product."""
    mapping = scoped(db, SupplierProduct, actor.organization_id, supplier_product_id)
    prices = db.scalars(
        select(ProductPrice)
        .where(
            ProductPrice.organization_id == actor.organization_id,
            ProductPrice.supplier_product_id == mapping.id,
        )
        .order_by(ProductPrice.valid_from.desc())
    ).all()
    return {
        "supplier_product_id": mapping.id,
        "supplier_sku": mapping.supplier_sku,
        "revisions": [
            {
                "amount": price.amount,
                "currency_code": price.currency_code,
                "minimum_order_quantity": price.minimum_order_quantity,
                "lead_days": price.lead_days,
                "valid_from": price.valid_from,
                "valid_to": price.valid_to,
                "recorded_at": price.created_at,
            }
            for price in prices
        ],
    }
