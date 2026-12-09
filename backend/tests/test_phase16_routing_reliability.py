"""Phase 16 reliability tests: durable routing claims, concurrent retries and crash recovery."""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import (
    AuditEvent,
    Currency,
    IntegrationConnection,
    Organization,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
    SupplierOrderRouting,
)
from backend.app.procurement import routing
from backend.tests.simulators import running_app
from simulators.supplier_api import app as supplier_app


@pytest.fixture(scope="module")
def supplier_url() -> Iterator[str]:
    with running_app(supplier_app.app) as base_url:
        yield base_url


@pytest.fixture(autouse=True)
def reset_scenario() -> Iterator[None]:
    yield
    supplier_app._state["scenario"] = "ok"


def _engine():
    settings = get_settings()
    if not settings.database_url or not settings.database_url.endswith("/tradeflow_test"):
        pytest.skip("requires the isolated tradeflow_test database")
    return create_engine(settings.database_url)


def _seed(engine, supplier_url: str) -> dict[str, uuid.UUID]:
    with Session(bind=engine) as setup:
        if not setup.get(Currency, "USD"):
            setup.add(Currency(code="USD", name="US Dollar", minor_units=2))
            setup.flush()
        org = Organization(
            name=f"Reliability org {uuid.uuid4().hex[:8]}", legal_id=f"REL-{uuid.uuid4()}"
        )
        setup.add(org)
        setup.flush()
        supplier = Supplier(
            organization_id=org.id,
            name="Reliability supplier",
            external_id=f"REL-SUP-{uuid.uuid4().hex[:6]}",
            country="HK",
            currency_code="USD",
            active=True,
        )
        setup.add(supplier)
        setup.flush()
        connection = IntegrationConnection(
            organization_id=org.id,
            name=f"rel-{uuid.uuid4().hex[:6]}",
            connector_type="supplier_rest",
            kind="supplier_rest",
            partner_id=f"REF-{uuid.uuid4().hex[:6]}",
            base_url=supplier_url,
            auth_method="none",
            request_timeout_seconds=5,
            max_retries=1,
            status="enabled",
        )
        order = PurchaseOrder(
            organization_id=org.id,
            order_number=f"PO-REL-{uuid.uuid4().hex[:6]}",
            supplier_id=supplier.id,
            status="approved",
            currency_code="USD",
            order_date=date(2026, 12, 8),
            subtotal=Decimal("10.00"),
            discount_total=Decimal("0"),
            charges_total=Decimal("0"),
            total_amount=Decimal("10.00"),
            revision=1,
        )
        setup.add_all([connection, order])
        setup.flush()
        setup.add(
            PurchaseOrderLine(
                organization_id=org.id,
                order_id=order.id,
                line_number=1,
                supplier_sku="REL-SKU",
                description="Reliability item",
                quantity=Decimal("1"),
                uom="PCS",
                unit_price=Decimal("10.00"),
                discount_percent=Decimal("0"),
                discount_amount=Decimal("0"),
                line_amount=Decimal("10.00"),
            )
        )
        setup.commit()
        return {"org": org.id, "order": order.id, "connection": connection.id}


def _cleanup(engine, org_id: uuid.UUID) -> None:
    with Session(bind=engine) as cleanup:
        cleanup.execute(delete(AuditEvent).where(AuditEvent.organization_id == org_id))
        cleanup.execute(
            delete(SupplierOrderRouting).where(SupplierOrderRouting.organization_id == org_id)
        )
        cleanup.execute(
            delete(PurchaseOrderLine).where(PurchaseOrderLine.organization_id == org_id)
        )
        cleanup.execute(delete(PurchaseOrder).where(PurchaseOrder.organization_id == org_id))
        cleanup.execute(
            delete(IntegrationConnection).where(IntegrationConnection.organization_id == org_id)
        )
        cleanup.execute(delete(Supplier).where(Supplier.organization_id == org_id))
        cleanup.execute(delete(Organization).where(Organization.id == org_id))
        cleanup.commit()


def _submissions() -> int:
    return int(supplier_app._state["purchase_order_submissions"])


def _objects(session: Session, ids: dict[str, uuid.UUID]) -> tuple[Any, Any]:
    return session.get(PurchaseOrder, ids["order"]), session.get(
        IntegrationConnection, ids["connection"]
    )


def _failed_attempt(engine, ids: dict[str, uuid.UUID]) -> None:
    """Seed a supplier rejection so the next submission is a retry of an existing attempt."""
    with Session(bind=engine) as setup:
        setup.add(
            SupplierOrderRouting(
                organization_id=ids["org"],
                order_id=ids["order"],
                connection_id=ids["connection"],
                order_revision=1,
                idempotency_key=f"{ids['order']}:1",
                status="failed",
                attempts=1,
                request_payload={},
                last_error_code="http_409",
                last_error_message="simulated supplier rejection",
            )
        )
        setup.commit()


def test_concurrent_retries_of_a_failed_attempt_dispatch_once(
    supplier_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retried rejection is serialized: a second retry cannot dispatch while one is in flight."""
    engine = _engine()
    ids = _seed(engine, supplier_url)
    _failed_attempt(engine, ids)
    original = routing._request
    dispatch_started = threading.Event()
    release_dispatch = threading.Event()

    def gated(connection, method, path, payload=None):
        if method == "POST":
            dispatch_started.set()
            assert release_dispatch.wait(timeout=30), "gate was never released"
        return original(connection, method, path, payload)

    monkeypatch.setattr(routing, "_request", gated)
    before = _submissions()
    outcomes: list[str] = []

    def retry() -> None:
        with Session(bind=engine) as session:
            order, connection = _objects(session, ids)
            try:
                row = routing.submit_order(
                    session, order=order, connection=connection, actor_id=None
                )
                session.commit()
                outcomes.append(row.status)
            except routing.OrderError as exc:
                session.rollback()
                outcomes.append(exc.code)

    first = threading.Thread(target=retry)
    first.start()
    assert dispatch_started.wait(timeout=30), "the first retry never dispatched"
    # The first claim is committed and its POST is still open, so the second retry is refused.
    with Session(bind=engine) as session:
        order, connection = _objects(session, ids)
        with pytest.raises(routing.OrderError) as excinfo:
            routing.submit_order(session, order=order, connection=connection, actor_id=None)
        session.rollback()
        assert excinfo.value.code == "routing_in_progress"
    release_dispatch.set()
    first.join(timeout=30)
    assert not first.is_alive()
    assert outcomes == ["acknowledged"], outcomes
    assert _submissions() - before == 1
    with Session(bind=engine) as check:
        row = check.scalar(
            select(SupplierOrderRouting).where(SupplierOrderRouting.order_id == ids["order"])
        )
        assert row is not None
        assert row.status == "acknowledged"
        assert row.attempts == 2
        assert row.external_order_id
    _cleanup(engine, ids["org"])
    engine.dispose()


def test_crash_after_dispatch_leaves_a_recoverable_attempt(supplier_url: str) -> None:
    """A process killed after dispatching (before recording the outcome) stays recoverable."""
    engine = _engine()
    ids = _seed(engine, supplier_url)
    before = _submissions()
    with Session(bind=engine) as crashed:
        order, connection = _objects(crashed, ids)
        claim = routing.claim_attempt(crashed, order=order, connection=connection, actor_id=None)
        # The durable claim exists before the request is dispatched.
        crashed.commit()
        claim_id = claim.id
        payload = dict(claim.request_payload)
        assert claim.status == "pending"
        assert claim.idempotency_key == f"{ids['order']}:1"
        # Dispatch actually reaches the supplier and is accepted, then the process dies without
        # recording the outcome (no flush, no commit, no restart hook).
        response = httpx.post(f"{supplier_url}/reference/purchase-orders", json=payload, timeout=10)
        assert response.status_code == 201
        crashed.close()
    assert _submissions() - before == 1

    with Session(bind=engine) as recovered:
        row = recovered.get(SupplierOrderRouting, claim_id)
        assert row is not None
        assert row.status == "pending"
        assert row.attempts == 1
        assert row.external_order_id is None
        dispatches = recovered.scalars(
            select(AuditEvent).where(
                AuditEvent.entity_id == claim_id,
                AuditEvent.action == "procurement.routing.dispatching",
            )
        ).all()
        assert len(dispatches) == 1
        order, connection = _objects(recovered, ids)
        # While the claim can still be a live request it is neither resubmitted nor reconciled.
        with pytest.raises(routing.OrderError) as in_flight:
            routing.submit_order(recovered, order=order, connection=connection, actor_id=None)
        assert in_flight.value.code == "routing_in_progress"
        with pytest.raises(routing.OrderError) as resolving:
            routing.resolve_ambiguous(recovered, routing=row, connection=connection, actor_id=None)
        assert resolving.value.code == "routing_in_progress"
        assert _submissions() - before == 1
        recovered.commit()

    # The claim is now past the connector timeout plus grace: the attempt is ambiguous, and a
    # resubmission has to be replaced by a supplier lookup.
    with Session(bind=engine) as stale:
        stale.execute(
            update(SupplierOrderRouting)
            .where(SupplierOrderRouting.id == claim_id)
            .values(submitted_at=datetime.now(UTC) - timedelta(minutes=10))
        )
        stale.commit()
        order, connection = _objects(stale, ids)
        with pytest.raises(routing.OrderError) as ambiguous:
            routing.submit_order(stale, order=order, connection=connection, actor_id=None)
        stale.rollback()
        assert ambiguous.value.code == "routing_ambiguous"
        assert _submissions() - before == 1

        row = stale.get(SupplierOrderRouting, claim_id)
        resolved = routing.resolve_ambiguous(
            stale, routing=row, connection=connection, actor_id=None
        )
        stale.commit()
        assert resolved.status == "acknowledged"
        assert resolved.external_order_id
        assert resolved.attempts == 1
        assert stale.get(PurchaseOrder, ids["order"]).status == "sent"

    # The acknowledged revision stays idempotent and no second POST is issued.
    with Session(bind=engine) as repeat:
        order, connection = _objects(repeat, ids)
        again = routing.submit_order(repeat, order=order, connection=connection, actor_id=None)
        repeat.commit()
        assert again.id == claim_id
        assert again.attempts == 1
    assert _submissions() - before == 1
    _cleanup(engine, ids["org"])
    engine.dispose()
