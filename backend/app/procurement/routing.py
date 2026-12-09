"""Supplier purchase-order routing, ambiguity resolution and confirmation processing.

Delivery semantics: a routing attempt and its stable idempotency key are committed *before* the
supplier request is dispatched, and the attempt row is locked while it is claimed, so a crash or a
concurrent retry cannot dispatch twice unnoticed. An attempt whose outcome is unknown (a timeout, a
lost response, or a claim left behind by a killed process) is never resubmitted directly: it has to
be reconciled with a supplier lookup first. The supplier contract offers no verified idempotency
guarantee for repeated POSTs, so external delivery is at-least-once with lookup-before-resubmit, not
exactly-once.
"""

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import (
    IntegrationConnection,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
    SupplierOrderRouting,
)
from backend.app.procurement.orders import OrderError, order_lines
from backend.app.procurement.service import audit, order_snapshot, utc_now

SCHEMA_VERSION = "1.0"
# A claim older than the connector timeout plus this grace cannot still be a live request: the
# process that made it was interrupted, so the attempt is ambiguous and needs reconciliation.
IN_FLIGHT_GRACE_SECONDS = 30


class RouteAttemptError(OrderError):
    """A routing attempt whose durable record must survive the caller's rollback.

    A timed-out or unreachable POST may already have been accepted by the supplier, so the
    attempt, its ambiguity status and its audit event are written and committed by the API
    error path instead of being discarded with the failed transaction.
    """

    def __init__(self, code: str, message: str, *, routing_id: uuid.UUID) -> None:
        super().__init__(code, message)
        self.routing_id = routing_id


def build_order_payload(
    order: PurchaseOrder, lines: list[PurchaseOrderLine], supplier: Supplier
) -> dict[str, Any]:
    """Reference purchase_order 1.0 envelope built from the approved snapshot."""
    snapshot = order.approved_snapshot or order_snapshot(order, lines)
    return {
        "schema_version": SCHEMA_VERSION,
        "tradeflow_po_id": str(order.id),
        "revision": order.revision,
        "supplier_id": supplier.external_id,
        "currency": order.currency_code,
        "lines": [
            {
                "line_id": line["line_id"],
                "sku": line["supplier_sku"] or line["internal_sku"] or "UNKNOWN",
                "quantity": line["quantity"],
                "unit": line["uom"],
                "unit_price": line["unit_price"],
            }
            for line in snapshot["lines"]
        ],
        "total": snapshot["total_amount"],
        "approved_at_utc": snapshot["approved_at_utc"],
    }


def _request(
    connection: IntegrationConnection, method: str, path: str, payload: dict | None = None
):
    if not connection.base_url:
        raise OrderError("configuration_invalid", "connector has no base URL")
    url = f"{connection.base_url.rstrip('/')}{path}"
    timeout = httpx.Timeout(connection.request_timeout_seconds)
    started = time.perf_counter()
    try:
        if method == "POST":
            response = httpx.post(url, json=payload, timeout=timeout)
        else:
            response = httpx.get(url, timeout=timeout)
    except httpx.TimeoutException as exc:
        raise OrderError("supplier_timeout", "supplier did not answer in time") from exc
    except httpx.HTTPError as exc:
        raise OrderError(
            "supplier_unreachable", f"supplier request failed: {type(exc).__name__}"
        ) from exc
    return response, int((time.perf_counter() - started) * 1000)


def idempotency_key(order: PurchaseOrder) -> str:
    """One stable key per order revision; every attempt of that revision is recorded under it."""
    return f"{order.id}:{order.revision}"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def dispatch_deadline(routing: SupplierOrderRouting, connection: IntegrationConnection) -> datetime:
    """When a claimed attempt can no longer be a live request of this process."""
    timeout = max(int(connection.request_timeout_seconds or 0), 1)
    started = _aware(routing.submitted_at) or _aware(routing.created_at) or utc_now()
    return started + timedelta(seconds=timeout + IN_FLIGHT_GRACE_SECONDS)


def is_in_flight(
    routing: SupplierOrderRouting,
    connection: IntegrationConnection,
    *,
    now: datetime | None = None,
) -> bool:
    """A claimed attempt that may still be dispatched by a live process."""
    if routing.status != "pending":
        return False
    return (now or utc_now()) < dispatch_deadline(routing, connection)


def _attempt_for_update(
    db: Session, organization_id: uuid.UUID, key: str
) -> SupplierOrderRouting | None:
    """Read the attempt under a row lock so retries of the same revision are serialized."""
    return db.scalar(
        select(SupplierOrderRouting)
        .where(
            SupplierOrderRouting.organization_id == organization_id,
            SupplierOrderRouting.idempotency_key == key,
        )
        .with_for_update()
    )


def claim_attempt(
    db: Session,
    *,
    order: PurchaseOrder,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> SupplierOrderRouting:
    """Claim this order revision for one dispatch, atomically and durably.

    The returned row is locked and marked ``pending`` with its attempt number and dispatch time, and
    the caller commits it before the supplier request is made. An already acknowledged revision is
    returned untouched; an unresolved or in-flight attempt raises instead of dispatching.
    """
    key = idempotency_key(order)
    existing = _attempt_for_update(db, order.organization_id, key)
    # Repeat submissions of the same revision are idempotent before the state check.
    if existing is not None and existing.status == "acknowledged":
        return existing
    # An ambiguous attempt means the supplier may already hold this order; it must be looked up
    # before any resubmission so that a retry cannot create a duplicate supplier order.
    if existing is not None and existing.status == "ambiguous":
        raise OrderError(
            "routing_ambiguous",
            "a previous submission is unresolved; resolve it with the lookup endpoint first",
        )
    if existing is not None and existing.status == "pending":
        if is_in_flight(existing, connection):
            raise OrderError(
                "routing_in_progress",
                "another submission of this order revision is in progress",
            )
        # The claim was never resolved by the process that made it (crash, kill, host restart).
        raise OrderError(
            "routing_ambiguous",
            "a previous submission has no recorded outcome; "
            "resolve it with the lookup endpoint first",
        )
    if order.status != "approved":
        raise OrderError("order_not_approved", "only approved orders can be routed")
    supplier = db.get(Supplier, order.supplier_id)
    if supplier is None:
        raise OrderError("supplier_not_found", "supplier not found")
    payload = build_order_payload(order, order_lines(db, order), supplier)
    if existing is None:
        existing = SupplierOrderRouting(
            organization_id=order.organization_id,
            order_id=order.id,
            connection_id=connection.id,
            order_revision=order.revision,
            idempotency_key=key,
            status="pending",
            request_payload=payload,
            attempts=0,
        )
        # The unique constraint on (organization_id, idempotency_key) is the final arbiter: a
        # competing insert is rolled back to a savepoint and re-read under its lock.
        savepoint = db.begin_nested()
        try:
            db.add(existing)
            db.flush()
            savepoint.commit()
        except IntegrityError:
            savepoint.rollback()
            concurrent = _attempt_for_update(db, order.organization_id, key)
            if concurrent is None:
                raise
            if concurrent.status == "acknowledged":
                return concurrent
            raise OrderError(
                "routing_in_progress",
                "another submission of this order revision is in progress",
            ) from None
    existing.connection_id = connection.id
    existing.order_revision = order.revision
    existing.request_payload = payload
    existing.status = "pending"
    existing.attempts += 1
    existing.submitted_at = utc_now()
    existing.last_error_code = None
    existing.last_error_message = None
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.routing.dispatching",
        entity_type="supplier_order_routing",
        entity_id=existing.id,
        correlation_id=correlation_id,
        metadata={
            "idempotency_key": key,
            "attempts": existing.attempts,
            "order_revision": existing.order_revision,
        },
    )
    return existing


def resolve_ambiguous(
    db: Session,
    *,
    routing: SupplierOrderRouting,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> SupplierOrderRouting:
    """Look the order up before any resubmission after a lost or timed-out response."""
    if routing.status not in {"ambiguous", "failed", "pending"}:
        raise OrderError("not_ambiguous", "routing does not need ambiguity resolution")
    if routing.status == "pending":
        # A live claim is still allowed to be in flight; reconciling it would race that request.
        if is_in_flight(routing, connection):
            raise OrderError(
                "routing_in_progress", "the submission is still in progress; retry the lookup later"
            )
        routing.status = "ambiguous"
    order = db.get(PurchaseOrder, routing.order_id)
    response, duration_ms = _request(
        connection,
        "GET",
        f"/reference/purchase-orders/{routing.request_payload['tradeflow_po_id']}",
    )
    body = response.json() if response.content else {}
    routing.response_payload = body if isinstance(body, dict) else {}
    if response.status_code == 200 and body.get("external_order_id"):
        routing.status = "acknowledged"
        routing.external_order_id = str(body["external_order_id"])
        routing.accepted_revision = int(body.get("accepted_revision") or routing.order_revision)
        routing.acknowledged_at = utc_now()
        routing.last_error_code = None
        routing.last_error_message = None
        if order is not None:
            order.status = "sent"
            order.sent_at = order.sent_at or utc_now()
    elif response.status_code == 404:
        routing.status = "failed"
        routing.last_error_code = "not_accepted"
        routing.last_error_message = "supplier has no record of this order; safe to resubmit"
    else:
        routing.last_error_code = f"lookup_http_{response.status_code}"
    db.flush()
    audit(
        db,
        organization_id=routing.organization_id,
        actor_id=actor_id,
        action="procurement.routing.reconciled",
        entity_type="supplier_order_routing",
        entity_id=routing.id,
        correlation_id=correlation_id,
        metadata={"status": routing.status, "duration_ms": duration_ms},
    )
    return routing


def submit_order(
    db: Session,
    *,
    order: PurchaseOrder,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> SupplierOrderRouting:
    """Send an approved order with durable, ambiguity-aware semantics.

    The attempt and its idempotency key are committed before the POST, so a process killed between
    dispatch and response still leaves a recoverable attempt. Everything after the POST (outcome,
    acknowledgement, error state and audit event) belongs to the caller's transaction; the route
    endpoint commits it, including on the failure path.
    """
    routing = claim_attempt(
        db,
        order=order,
        connection=connection,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
    if routing.status == "acknowledged":
        return routing
    # Durable intent: after this commit the attempt, its idempotency key and the dispatch audit
    # event exist even if the process dies while the supplier request is in flight.
    db.commit()
    payload = routing.request_payload
    duration_ms = 0
    try:
        response, duration_ms = _request(connection, "POST", "/reference/purchase-orders", payload)
        body = response.json() if response.content else {}
    except OrderError as exc:
        # A connection error can occur after the supplier received the POST.
        routing.status = "ambiguous"
        routing.last_error_code = exc.code
        routing.last_error_message = exc.message[:500]
        db.flush()
        audit(
            db,
            organization_id=order.organization_id,
            actor_id=actor_id,
            action="procurement.routing.failed",
            entity_type="supplier_order_routing",
            entity_id=routing.id,
            correlation_id=correlation_id,
            outcome="failure",
            metadata={"code": exc.code, "attempts": routing.attempts},
        )
        # The attempt and its audit event must reach the database even though the request fails:
        # the supplier may have accepted an order whose response never arrived.
        raise RouteAttemptError(exc.code, exc.message, routing_id=routing.id) from exc
    routing.response_payload = body if isinstance(body, dict) else {}
    duplicate = response.status_code == 409 and bool(body.get("external_order_id"))
    if response.status_code in {200, 201} or duplicate:
        routing.status = "acknowledged"
        routing.external_order_id = str(body.get("external_order_id") or "")
        routing.accepted_revision = int(body.get("accepted_revision") or order.revision)
        routing.acknowledged_at = utc_now()
        routing.last_error_code = None
        routing.last_error_message = None
        order.status = "sent"
        order.sent_at = order.sent_at or utc_now()
    else:
        # A gateway or upstream server error does not prove that the order was rejected.
        routing.status = "ambiguous" if response.status_code >= 500 else "failed"
        routing.last_error_code = f"http_{response.status_code}"
        routing.last_error_message = str(body.get("detail") or "supplier rejected the order")[:500]
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action=(
            "procurement.routing.submitted"
            if routing.status == "acknowledged"
            else "procurement.routing.failed"
        ),
        entity_type="supplier_order_routing",
        entity_id=routing.id,
        correlation_id=correlation_id,
        outcome="success" if routing.status == "acknowledged" else "failure",
        metadata={
            "order_number": order.order_number,
            "external_order_id": routing.external_order_id,
            "status": routing.status,
            "attempts": routing.attempts,
            "duration_ms": duration_ms,
        },
    )
    return routing


def fetch_confirmation(
    db: Session,
    *,
    order: PurchaseOrder,
    routing: SupplierOrderRouting,
    connection: IntegrationConnection,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> dict[str, Any] | None:
    """Retrieve the supplier confirmation payload for a routed order."""
    if not routing.external_order_id:
        raise OrderError("not_routed", "order has no supplier reference yet")
    response, _duration = _request(
        connection,
        "GET",
        f"/reference/purchase-orders/{routing.request_payload['tradeflow_po_id']}/confirmation",
    )
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise OrderError(
            f"http_{response.status_code}", "supplier confirmation could not be retrieved"
        )
    body = response.json()
    if not isinstance(body, dict):
        raise OrderError("invalid_response_schema", "confirmation payload is not an object")
    return body
