"""Reference carrier REST adapter: connectivity, registration and tracking retrieval."""

import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations import registry
from backend.app.integrations.security import validate_outbound_url
from backend.app.integrations.types import IntegrationError
from backend.app.logistics.shipments import ShipmentError, audit_event, transition
from backend.app.logistics.tracking import ingest_events
from backend.app.models import (
    CarrierRegistration,
    IntegrationConnection,
    IntegrationExecution,
    IntegrationExecutionEvent,
    Shipment,
)

MODE_CODES = {"ocean": "OCEAN", "air": "AIR", "road": "ROAD", "rail": "RAIL"}


def _url(connection: IntegrationConnection, path: str) -> str:
    if not connection.base_url:
        raise ShipmentError("configuration_invalid", "carrier connection has no base URL")
    candidate = f"{connection.base_url.rstrip('/')}{path}"
    try:
        return validate_outbound_url(
            candidate, allow_private_network=connection.allow_private_network
        )
    except IntegrationError as exc:
        raise ShipmentError(exc.code, exc.message) from exc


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
    url = _url(connection, path)
    started = time.perf_counter()
    try:
        response = httpx.request(
            method,
            url,
            json=payload,
            headers=_headers(db, connection),
            timeout=httpx.Timeout(connection.request_timeout_seconds),
            follow_redirects=False,
        )
    except httpx.TimeoutException as exc:
        raise ShipmentError("carrier_timeout", "carrier did not answer in time") from exc
    except httpx.HTTPError as exc:
        raise ShipmentError(
            "carrier_unreachable", f"carrier request failed: {type(exc).__name__}"
        ) from exc
    duration = int((time.perf_counter() - started) * 1000)
    try:
        body = response.json() if response.content else {}
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}, duration


def test_connection(
    db: Session, *, connection: IntegrationConnection, actor_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Verify carrier connectivity with a real HTTP health request."""
    status, body, duration = _call(db, connection, "GET", "/health")
    audit_event(
        db,
        organization_id=connection.organization_id,
        actor_id=actor_id,
        action="logistics.carrier.connectivity_tested",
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


def _record_execution(
    db: Session,
    *,
    connection: IntegrationConnection,
    shipment: Shipment,
    outcome: str,
    trigger: str,
    records: int,
    duration_ms: int,
    actor_id: uuid.UUID | None,
    correlation_id: str | None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> IntegrationExecution:
    """Record one tracking execution attempt against the durable per-shipment key.

    The Phase 5 execution table keeps a single row per connection and external key, so
    every additional attempt increments the retry counter and appends a sequenced event
    instead of inserting a competing row.
    """
    key = f"shipment:{shipment.shipment_number}"
    execution = db.scalar(
        select(IntegrationExecution).where(
            IntegrationExecution.organization_id == connection.organization_id,
            IntegrationExecution.connection_id == connection.id,
            IntegrationExecution.external_key == key,
        )
    )
    now = datetime.now(UTC)
    if execution is None:
        execution = IntegrationExecution(
            organization_id=connection.organization_id,
            connection_id=connection.id,
            external_key=key,
            outcome=outcome,
            retry_count=0,
            trigger_type=trigger,
            mode="tracking",
            started_at=now,
            completed_at=now,
            duration_ms=duration_ms,
            records_retrieved=records,
            records_parsed=records,
            request_count=1,
            error_code=error_code,
            error_message=error_message,
            requested_by_id=actor_id,
            correlation_id=correlation_id,
            source_reference=shipment.shipment_number,
            metrics={"shipment_id": str(shipment.id)},
        )
        db.add(execution)
        db.flush()
        sequence = 1
    else:
        execution.retry_count += 1
        execution.outcome = outcome
        execution.trigger_type = trigger
        execution.started_at = now
        execution.completed_at = now
        execution.duration_ms = duration_ms
        execution.records_retrieved = records
        execution.records_parsed = records
        execution.request_count += 1
        execution.error_code = error_code
        execution.error_message = error_message
        execution.correlation_id = correlation_id
        sequence = execution.retry_count + 1
    db.add(
        IntegrationExecutionEvent(
            organization_id=connection.organization_id,
            execution_id=execution.id,
            sequence=sequence,
            stage="tracking",
            level="info" if outcome == "succeeded" else "error",
            message=f"{trigger} tracking {outcome}"[:300],
            detail={
                "records": records,
                "duration_ms": duration_ms,
                "error_code": error_code,
                "shipment_number": shipment.shipment_number,
            },
            occurred_at=now,
        )
    )
    db.flush()
    return execution


def registration_payload(shipment: Shipment) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "shipment_reference": shipment.shipment_number,
        "mode": MODE_CODES[shipment.mode],
        "origin": shipment.origin_location,
        "destination": shipment.destination_location,
        "packages": shipment.package_count,
        "tracking_number": shipment.tracking_number,
        "carrier_reference": shipment.carrier_reference,
    }


def register_shipment(
    db: Session,
    *,
    shipment: Shipment,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> CarrierRegistration:
    """Register a shipment with the carrier exactly once, even across ambiguous failures."""
    key = f"{connection.id}:{shipment.id}:{shipment.mode}"
    registration = db.scalar(
        select(CarrierRegistration).where(
            CarrierRegistration.organization_id == shipment.organization_id,
            CarrierRegistration.idempotency_key == key,
        )
    )
    if registration is not None and registration.status == "registered":
        return registration
    if registration is None:
        registration = CarrierRegistration(
            organization_id=shipment.organization_id,
            shipment_id=shipment.id,
            connection_id=connection.id,
            idempotency_key=key,
            status="pending",
            request_payload=registration_payload(shipment),
        )
        db.add(registration)
        db.flush()
    registration.attempts += 1
    registration.submitted_at = datetime.now(UTC)
    try:
        status, body, duration = _call(
            db, connection, "POST", "/carrier/shipments", registration_payload(shipment)
        )
    except ShipmentError as exc:
        registration.status = "ambiguous" if exc.code == "carrier_timeout" else "failed"
        registration.last_error_code = exc.code
        registration.last_error_message = exc.message[:500]
        _record_execution(
            db,
            connection=connection,
            shipment=shipment,
            outcome="failed",
            trigger="manual",
            records=0,
            duration_ms=0,
            actor_id=actor_id,
            correlation_id=correlation_id,
            error_code=exc.code,
            error_message=exc.message,
        )
        audit_event(
            db,
            organization_id=shipment.organization_id,
            actor_id=actor_id,
            action="logistics.carrier.registration_failed",
            entity_type="shipment",
            entity_id=shipment.id,
            correlation_id=correlation_id,
            outcome="failure",
            metadata={"code": exc.code},
        )
        db.flush()
        raise
    registration.response_payload = body
    duplicate = status == 409 and bool(body.get("carrier_reference"))
    if status in {200, 201} or duplicate:
        registration.status = "registered"
        registration.external_reference = str(body.get("carrier_reference") or "")
        registration.tracking_number = str(body.get("tracking_number") or "")
        registration.registered_at = datetime.now(UTC)
        registration.last_error_code = None
        registration.last_error_message = None
        shipment.carrier_reference = registration.external_reference or shipment.carrier_reference
        shipment.tracking_number = registration.tracking_number or shipment.tracking_number
        shipment.registered_at = registration.registered_at
        if shipment.status == "draft":
            transition(
                db,
                shipment=shipment,
                target="booked",
                actor_id=actor_id,
                note="Registered with carrier",
                source="system",
                correlation_id=correlation_id,
            )
    elif status == 504:
        registration.status = "ambiguous"
        registration.last_error_code = "carrier_lost_response"
        registration.last_error_message = "carrier did not confirm the registration response"
    else:
        registration.status = "failed"
        registration.last_error_code = f"http_{status}"
        registration.last_error_message = str(
            body.get("detail") or "carrier rejected the shipment"
        )[:500]
    _record_execution(
        db,
        connection=connection,
        shipment=shipment,
        outcome="succeeded" if registration.status == "registered" else "failed",
        trigger="manual",
        records=1 if registration.status == "registered" else 0,
        duration_ms=duration,
        actor_id=actor_id,
        correlation_id=correlation_id,
        error_code=registration.last_error_code,
        error_message=registration.last_error_message,
    )
    db.flush()
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action=(
            "logistics.carrier.registered"
            if registration.status == "registered"
            else "logistics.carrier.registration_failed"
        ),
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        outcome="success" if registration.status == "registered" else "failure",
        metadata={
            "status": registration.status,
            "carrier_reference": registration.external_reference,
            "attempts": registration.attempts,
        },
    )
    return registration


def resolve_registration(
    db: Session,
    *,
    shipment: Shipment,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> CarrierRegistration:
    """Look up the carrier record before any resubmission after an ambiguous failure."""
    registration = db.scalar(
        select(CarrierRegistration)
        .where(
            CarrierRegistration.organization_id == shipment.organization_id,
            CarrierRegistration.shipment_id == shipment.id,
        )
        .order_by(CarrierRegistration.created_at.desc())
    )
    if registration is None:
        raise ShipmentError("no_registration", "shipment has no carrier registration attempt")
    if registration.status == "registered":
        return registration
    status, body, duration = _call(
        db, connection, "GET", f"/carrier/shipments/{shipment.shipment_number}"
    )
    if status == 200 and body.get("carrier_reference"):
        registration.status = "registered"
        registration.external_reference = str(body["carrier_reference"])
        registration.tracking_number = str(body.get("tracking_number") or "")
        registration.registered_at = datetime.now(UTC)
        registration.last_error_code = None
        registration.last_error_message = None
        shipment.carrier_reference = registration.external_reference
        shipment.tracking_number = registration.tracking_number or shipment.tracking_number
        shipment.registered_at = registration.registered_at
        if shipment.status == "draft":
            transition(
                db,
                shipment=shipment,
                target="booked",
                actor_id=actor_id,
                note="Registration recovered from carrier lookup",
                source="system",
                correlation_id=correlation_id,
            )
    elif status == 404:
        registration.status = "failed"
        registration.last_error_code = "not_registered"
        registration.last_error_message = "carrier has no record; safe to register again"
    else:
        registration.last_error_code = f"lookup_http_{status}"
    _record_execution(
        db,
        connection=connection,
        shipment=shipment,
        outcome="succeeded" if registration.status == "registered" else "failed",
        trigger="manual",
        records=1 if registration.status == "registered" else 0,
        duration_ms=duration,
        actor_id=actor_id,
        correlation_id=correlation_id,
        error_code=registration.last_error_code,
        error_message=registration.last_error_message,
    )
    db.flush()
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.carrier.registration_resolved",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={"status": registration.status},
    )
    return registration


def sync_tracking(
    db: Session,
    *,
    shipment: Shipment,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    trigger: str = "manual",
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Retrieve carrier tracking, normalize events and record the execution."""
    reference = shipment.carrier_reference or shipment.shipment_number
    try:
        status, body, duration = _call(
            db, connection, "GET", f"/carrier/shipments/{reference}/tracking"
        )
    except ShipmentError as exc:
        _record_execution(
            db,
            connection=connection,
            shipment=shipment,
            outcome="failed",
            trigger=trigger,
            records=0,
            duration_ms=0,
            actor_id=actor_id,
            correlation_id=correlation_id,
            error_code=exc.code,
            error_message=exc.message,
        )
        audit_event(
            db,
            organization_id=shipment.organization_id,
            actor_id=actor_id,
            action="logistics.tracking.failed",
            entity_type="shipment",
            entity_id=shipment.id,
            correlation_id=correlation_id,
            outcome="failure",
            metadata={"code": exc.code},
        )
        db.flush()
        raise
    if status != 200:
        code = "tracking_not_found" if status == 404 else f"http_{status}"
        _record_execution(
            db,
            connection=connection,
            shipment=shipment,
            outcome="failed",
            trigger=trigger,
            records=0,
            duration_ms=duration,
            actor_id=actor_id,
            correlation_id=correlation_id,
            error_code=code,
            error_message=str(body.get("detail") or "carrier tracking unavailable")[:500],
        )
        db.flush()
        raise ShipmentError(code, "carrier tracking could not be retrieved")
    events = [event for event in (body.get("events") or []) if isinstance(event, dict)]
    stats = ingest_events(
        db,
        shipment=shipment,
        events=events,
        connection_id=connection.id,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
    _record_execution(
        db,
        connection=connection,
        shipment=shipment,
        outcome="succeeded",
        trigger=trigger,
        records=len(events),
        duration_ms=duration,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
    db.flush()
    return {"status": shipment.status, "provider_status": body.get("status"), **stats}
