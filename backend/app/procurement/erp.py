"""Reference ERP connector and durable synchronization engine."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.integrations import registry
from backend.app.integrations.types import IntegrationError
from backend.app.models import (
    ERPRecordMapping,
    ERPSynchronizationRecord,
    IntegrationConnection,
    PurchaseOrder,
    Supplier,
)
from backend.app.procurement.discrepancies import raise_discrepancy
from backend.app.procurement.financial import to_decimal
from backend.app.procurement.orders import OrderError, order_lines
from backend.app.procurement.service import audit, order_snapshot, utc_now


class ErpError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _headers(db: Session, connection: IntegrationConnection) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    try:
        credentials = registry.load_credentials(db, connection)
    except IntegrationError:
        return headers
    if "http_bearer" in credentials:
        headers["Authorization"] = f"Bearer {credentials['http_bearer']}"
    if "http_api_key" in credentials:
        header = (connection.metadata_safe or {}).get("api_key_header") or "X-API-Key"
        headers[header] = credentials["http_api_key"]
    return headers


def _call(
    db: Session,
    connection: IntegrationConnection,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any], int]:
    if not connection.base_url:
        raise ErpError("configuration_invalid", "ERP connection has no base URL")
    url = f"{connection.base_url.rstrip('/')}{path}"
    timeout = httpx.Timeout(connection.request_timeout_seconds)
    started = datetime.now(UTC)
    try:
        response = httpx.request(
            method,
            url,
            json=payload,
            headers=_headers(db, connection),
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise ErpError("erp_timeout", "ERP did not answer before the timeout") from exc
    except httpx.HTTPError as exc:
        raise ErpError("erp_unreachable", f"ERP request failed: {type(exc).__name__}") from exc
    duration = int((datetime.now(UTC) - started).total_seconds() * 1000)
    try:
        body = response.json() if response.content else {}
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}, duration


def test_connection(
    db: Session, *, connection: IntegrationConnection, actor_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Verify ERP connectivity through a real HTTP health request."""
    status, body, duration = _call(db, connection, "GET", "/health")
    audit(
        db,
        organization_id=connection.organization_id,
        actor_id=actor_id,
        action="procurement.erp.connectivity_tested",
        entity_type="integration_connection",
        entity_id=connection.id,
        correlation_id=None,
        outcome="success" if status == 200 else "failure",
        metadata={"status_code": status, "duration_ms": duration},
    )
    return {
        "reachable": status == 200,
        "status_code": status,
        "body": body,
        "duration_ms": duration,
    }


def _payload(db: Session, order: PurchaseOrder) -> dict[str, Any]:
    supplier = db.get(Supplier, order.supplier_id)
    snapshot = order.approved_snapshot or order_snapshot(order, order_lines(db, order))
    return {
        "schema_version": "1.0",
        "tradeflow_po_id": str(order.id),
        "revision": order.revision,
        "supplier_id": supplier.external_id if supplier else "UNKNOWN",
        "currency": order.currency_code,
        "lines": [
            {
                "line_id": line["line_id"],
                "sku": line["supplier_sku"] or line["internal_sku"],
                "quantity": line["quantity"],
                "unit": line["uom"],
                "unit_price": line["unit_price"],
            }
            for line in snapshot["lines"]
        ],
        "total": snapshot["total_amount"],
        "approved_at_utc": snapshot["approved_at_utc"],
    }


def _record(
    db: Session,
    *,
    connection: IntegrationConnection,
    order: PurchaseOrder,
    direction: str,
    status: str,
    idempotency_key: str,
    request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None = None,
    conflict: bool = False,
    error_code: str | None = None,
    error_message: str | None = None,
    duration_ms: int | None = None,
    revision_before: str | None = None,
    revision_after: str | None = None,
    mapping_id=None,
) -> ERPSynchronizationRecord:
    record = ERPSynchronizationRecord(
        organization_id=connection.organization_id,
        connection_id=connection.id,
        order_id=order.id,
        mapping_id=mapping_id,
        direction=direction,
        status=status,
        idempotency_key=idempotency_key,
        erp_revision_before=revision_before,
        erp_revision_after=revision_after,
        request_payload=request_payload,
        response_payload=response_payload or {},
        conflict=conflict,
        error_code=error_code,
        error_message=(error_message or None) and error_message[:500],
        duration_ms=duration_ms,
        started_at=utc_now(),
        completed_at=utc_now(),
    )
    db.add(record)
    db.flush()
    return record


def synchronize_order(
    db: Session,
    *,
    order: PurchaseOrder,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Export or update an approved purchase order in the reference ERP idempotently."""
    allowed = {
        "approved",
        "sent",
        "awaiting_confirmation",
        "confirmed",
        "partially_confirmed",
        "discrepancy_detected",
    }
    if order.status not in allowed:
        raise OrderError("order_not_approved", "only approved orders can be synchronized")
    payload = _payload(db, order)
    mapping = db.scalar(
        select(ERPRecordMapping).where(
            ERPRecordMapping.organization_id == order.organization_id,
            ERPRecordMapping.connection_id == connection.id,
            ERPRecordMapping.order_id == order.id,
        )
    )
    revision_before = mapping.erp_revision if mapping else None
    base_key = f"erp:{connection.id}:{order.id}:{order.revision}"
    attempts = (
        db.scalar(
            select(func.count(ERPSynchronizationRecord.id)).where(
                ERPSynchronizationRecord.organization_id == order.organization_id,
                ERPSynchronizationRecord.idempotency_key.like(f"{base_key}%"),
            )
        )
        or 0
    )
    key = base_key if attempts == 0 else f"{base_key}:attempt-{attempts + 1}"
    previous = db.scalar(
        select(ERPSynchronizationRecord).where(
            ERPSynchronizationRecord.organization_id == order.organization_id,
            ERPSynchronizationRecord.idempotency_key == base_key,
            ERPSynchronizationRecord.status == "succeeded",
        )
    )
    if previous is not None and mapping is not None:
        # A repeated export of the same revision is idempotent and must not duplicate records.
        return {
            "record_id": str(previous.id),
            "erp_order_id": mapping.external_id,
            "erp_revision": mapping.erp_revision,
            "status": "succeeded",
            "idempotent_replay": True,
        }
    try:
        status, body, duration = _call(db, connection, "POST", "/erp/purchase-orders", payload)
    except ErpError as exc:
        _record(
            db,
            connection=connection,
            order=order,
            direction="outbound",
            status="failed",
            idempotency_key=key,
            request_payload=payload,
            error_code=exc.code,
            error_message=exc.message,
            revision_before=revision_before,
        )
        audit(
            db,
            organization_id=order.organization_id,
            actor_id=actor_id,
            action="procurement.erp.sync_failed",
            entity_type="purchase_order",
            entity_id=order.id,
            correlation_id=correlation_id,
            outcome="failure",
            metadata={"code": exc.code},
        )
        raise
    if status == 409:
        _record(
            db,
            connection=connection,
            order=order,
            direction="outbound",
            status="conflict",
            idempotency_key=key,
            request_payload=payload,
            response_payload=body,
            conflict=True,
            error_code="erp_version_conflict",
            error_message="ERP reports a conflicting version",
            duration_ms=duration,
            revision_before=revision_before,
        )
        if mapping is not None:
            mapping.sync_status = "conflict"
        raise_discrepancy(
            db,
            order=order,
            category="erp_version_conflict",
            severity="blocking",
            original={"erp_revision": revision_before},
            confirmed={"detail": body.get("detail")},
        )
        raise ErpError("erp_version_conflict", "ERP holds a conflicting version of this order")
    if status >= 400:
        code = "erp_unauthorized" if status in {401, 403} else f"erp_http_{status}"
        _record(
            db,
            connection=connection,
            order=order,
            direction="outbound",
            status="failed",
            idempotency_key=key,
            request_payload=payload,
            response_payload=body,
            error_code=code,
            error_message=str(body.get("detail", "ERP failure")),
            duration_ms=duration,
        )
        audit(
            db,
            organization_id=order.organization_id,
            actor_id=actor_id,
            action="procurement.erp.sync_failed",
            entity_type="purchase_order",
            entity_id=order.id,
            correlation_id=correlation_id,
            outcome="failure",
            metadata={"status_code": status},
        )
        raise ErpError(code, "ERP synchronization failed")
    external_id = str(body.get("erp_order_id") or "")
    if not external_id:
        raise ErpError("invalid_response_schema", "ERP response has no external identifier")
    if mapping is None:
        mapping = ERPRecordMapping(
            organization_id=order.organization_id,
            connection_id=connection.id,
            order_id=order.id,
            external_id=external_id,
            sync_status="synced",
        )
        db.add(mapping)
        db.flush()
    mapping.external_id = external_id
    mapping.erp_revision = str(body.get("erp_revision") or mapping.erp_revision)
    mapping.erp_status = str(body.get("status") or mapping.erp_status)
    mapping.sync_status = "synced"
    mapping.last_synced_at = utc_now()
    order.erp_synced_at = mapping.last_synced_at
    db.flush()
    record = _record(
        db,
        connection=connection,
        order=order,
        direction="outbound",
        status="succeeded",
        idempotency_key=key,
        request_payload=payload,
        response_payload=body,
        duration_ms=duration,
        revision_before=revision_before,
        revision_after=mapping.erp_revision,
        mapping_id=mapping.id,
    )
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.erp.synchronized",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={
            "erp_order_id": external_id,
            "erp_revision": mapping.erp_revision,
            "record_id": str(record.id),
        },
    )
    return {
        "record_id": str(record.id),
        "erp_order_id": external_id,
        "erp_revision": mapping.erp_revision,
        "status": "succeeded",
    }


def pull_status(
    db: Session,
    *,
    order: PurchaseOrder,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Read the ERP record, compare versions and totals, and raise reviewable discrepancies."""
    mapping = db.scalar(
        select(ERPRecordMapping).where(
            ERPRecordMapping.organization_id == order.organization_id,
            ERPRecordMapping.connection_id == connection.id,
            ERPRecordMapping.order_id == order.id,
        )
    )
    if mapping is None:
        raise ErpError("not_mapped", "order has no ERP mapping yet")
    status, body, duration = _call(db, connection, "GET", f"/erp/purchase-orders/{order.id}")
    key = f"erp-status:{connection.id}:{order.id}:{utc_now().isoformat()}"
    if status != 200:
        _record(
            db,
            connection=connection,
            order=order,
            direction="status",
            status="failed",
            idempotency_key=key,
            request_payload={"order": str(order.id)},
            response_payload=body,
            error_code=f"erp_http_{status}",
            error_message=str(body.get("detail", "status lookup failed")),
            duration_ms=duration,
            mapping_id=mapping.id,
        )
        raise ErpError(f"erp_http_{status}", "ERP status lookup failed")
    erp_revision = str(body.get("erp_revision") or "")
    conflicts = 0
    if erp_revision and mapping.erp_revision and erp_revision != mapping.erp_revision:
        if raise_discrepancy(
            db,
            order=order,
            category="erp_version_conflict",
            severity="blocking",
            original={"erp_revision": mapping.erp_revision},
            confirmed={"erp_revision": erp_revision},
        ):
            conflicts += 1
        mapping.sync_status = "conflict"
    erp_total_raw = body.get("total")
    if erp_total_raw not in (None, ""):
        erp_total = to_decimal(erp_total_raw, field="total")
        snapshot_total = Decimal(str((order.approved_snapshot or {}).get("total_amount", "0")))
        if erp_total != snapshot_total:
            if raise_discrepancy(
                db,
                order=order,
                category="erp_financial_mismatch",
                severity="high",
                original={"total": str(snapshot_total)},
                confirmed={"total": str(erp_total)},
                difference=erp_total - snapshot_total,
            ):
                conflicts += 1
    if body.get("currency") and body["currency"] != order.currency_code:
        if raise_discrepancy(
            db,
            order=order,
            category="erp_financial_mismatch",
            severity="high",
            original={"currency": order.currency_code},
            confirmed={"currency": body["currency"]},
        ):
            conflicts += 1
    mapping.erp_status = str(body.get("status") or mapping.erp_status)
    _record(
        db,
        connection=connection,
        order=order,
        direction="status",
        status="conflict" if conflicts else "succeeded",
        idempotency_key=key,
        request_payload={"order": str(order.id)},
        response_payload=body,
        conflict=bool(conflicts),
        duration_ms=duration,
        revision_before=mapping.erp_revision,
        revision_after=erp_revision or mapping.erp_revision,
        mapping_id=mapping.id,
    )
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.erp.status_pulled",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        outcome="success" if not conflicts else "conflict",
        metadata={"erp_status": mapping.erp_status, "conflicts": conflicts},
    )
    return {
        "erp_order_id": mapping.external_id,
        "erp_status": mapping.erp_status,
        "erp_revision": mapping.erp_revision,
        "conflicts": conflicts,
    }


def recover_after_failure(
    db: Session,
    *,
    order: PurchaseOrder,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Retry a failed synchronization without creating a duplicate ERP order."""
    failed = db.scalar(
        select(ERPSynchronizationRecord)
        .where(
            ERPSynchronizationRecord.organization_id == order.organization_id,
            ERPSynchronizationRecord.order_id == order.id,
            ERPSynchronizationRecord.connection_id == connection.id,
            ERPSynchronizationRecord.status == "failed",
        )
        .order_by(ERPSynchronizationRecord.created_at.desc())
    )
    if failed is None:
        raise ErpError("no_failure", "no failed synchronization to recover")
    result = synchronize_order(
        db,
        order=order,
        connection=connection,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.erp.recovered",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={"failed_record_id": str(failed.id), "status": result["status"]},
    )
    return result
