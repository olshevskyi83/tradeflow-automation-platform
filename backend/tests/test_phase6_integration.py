"""Phase 6 integration tests: procurement flows, supplier routing, ERP and FX over real HTTP."""

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalPolicy,
    AuditEvent,
    Currency,
    ExchangeRate,
    IntegrationConnection,
    Product,
    ProductPrice,
    PurchaseOrder,
    Role,
    Supplier,
    SupplierOrderRouting,
    SupplierProduct,
    User,
)
from backend.app.procurement import confirmations as confirmations_service
from backend.app.procurement import erp, fx, reconciliation, routing
from backend.app.procurement import orders as order_service
from backend.app.security.auth import hash_password
from backend.tests.simulators import running_app
from simulators.erp_api import app as erp_app
from simulators.supplier_api import app as supplier_app

PASSWORD = "Strong!TestPassword123"


@pytest.fixture(scope="module")
def supplier_url() -> Iterator[str]:
    with running_app(supplier_app.app) as base_url:
        yield base_url


@pytest.fixture(scope="module")
def erp_url() -> Iterator[str]:
    with running_app(erp_app.app) as base_url:
        yield base_url


@pytest.fixture(autouse=True)
def reset_scenarios() -> Iterator[None]:
    yield
    supplier_app._state["scenario"] = "ok"
    erp_app._state["scenario"] = "ok"
    erp_app._state["available"] = True


def _connection(
    db: Session, organization_id: uuid.UUID, base_url: str, kind: str = "supplier_rest"
) -> IntegrationConnection:
    connection = IntegrationConnection(
        organization_id=organization_id,
        name=f"{kind}-{uuid.uuid4().hex[:6]}",
        connector_type=kind,
        kind=kind,
        partner_id=f"REF-{uuid.uuid4().hex[:6]}",
        base_url=base_url,
        auth_method="none",
        request_timeout_seconds=5,
        max_retries=1,
        status="enabled",
    )
    db.add(connection)
    db.flush()
    return connection


def _catalog(db: Session, organization_id: uuid.UUID) -> tuple[Supplier, Product]:
    supplier = Supplier(
        organization_id=organization_id,
        name="Phase6 Supplier",
        external_id=f"SUP-{uuid.uuid4().hex[:6]}",
        country="HK",
        currency_code="USD",
        active=True,
    )
    product = Product(
        organization_id=organization_id,
        sku=f"SKU-{uuid.uuid4().hex[:6]}",
        description="Procured assembly",
        unit="PCS",
        active=True,
    )
    db.add_all([supplier, product])
    db.flush()
    mapping = SupplierProduct(
        organization_id=organization_id,
        supplier_id=supplier.id,
        product_id=product.id,
        supplier_sku="SUP-SKU-1",
        active=True,
    )
    db.add(mapping)
    db.flush()
    db.add(
        ProductPrice(
            organization_id=organization_id,
            supplier_product_id=mapping.id,
            amount=Decimal("25.0000"),
            currency_code="USD",
            valid_from=date(2026, 1, 1),
            minimum_order_quantity=Decimal("1"),
            lead_days=14,
        )
    )
    db.flush()
    return supplier, product


def _policy(db: Session, organization_id: uuid.UUID, name: str | None = None) -> ApprovalPolicy:
    policy = ApprovalPolicy(
        organization_id=organization_id,
        name=name or f"Standard {uuid.uuid4().hex[:6]}",
        min_amount=Decimal("0"),
        max_amount=None,
        currency_code="USD",
        required_role="Procurement Manager",
        required_approvals=1,
        enforce_separation=True,
        active=True,
    )
    db.add(policy)
    db.flush()
    return policy


def _approver(db: Session, organization_id: uuid.UUID) -> User:
    role = db.scalar(
        select(Role).where(
            Role.organization_id == organization_id, Role.name == "Procurement Manager"
        )
    )
    assert role is not None
    user = User(
        organization_id=organization_id,
        email=f"approver-{uuid.uuid4().hex[:6]}@example.invalid",
        display_name="Approver",
        password_hash=hash_password(PASSWORD),
    )
    user.roles = [role]
    db.add(user)
    db.flush()
    return user


def _order(
    db: Session,
    organization_id: uuid.UUID,
    actor: User,
    supplier: Supplier,
    product: Product,
    currency: str = "USD",
) -> PurchaseOrder:
    return order_service.create_order(
        db,
        organization_id=organization_id,
        actor_id=actor.id,
        payload={
            "supplier_id": supplier.id,
            "currency_code": currency,
            "order_date": date(2026, 12, 7),
            "requested_delivery_date": date(2026, 12, 20),
            "payment_terms": "Net 30",
            "incoterms": "FOB",
            "shipping_destination": "Hong Kong",
            "charges": "10.00",
            "lines": [
                {
                    "product_id": product.id,
                    "supplier_sku": "SUP-SKU-1",
                    "internal_sku": product.sku,
                    "description": "Procured assembly",
                    "quantity": "4",
                    "uom": "PCS",
                    "unit_price": "25.00",
                    "discount_percent": "10",
                }
            ],
        },
    )


def _approve(
    db: Session, order: PurchaseOrder, creator: User, approver: User
) -> tuple[object, str | None]:
    approval = order_service.submit_for_approval(db, order=order, actor_id=creator.id)
    blocked: str | None = None
    try:
        order_service.decide_approval(
            db,
            approval=approval,
            actor_id=creator.id,
            actor_roles={"Administrator", "Procurement Manager"},
            decision="approve",
            comment=None,
        )
    except order_service.OrderError as exc:
        blocked = exc.code
    decided = order_service.decide_approval(
        db,
        approval=approval,
        actor_id=approver.id,
        actor_roles={"Procurement Manager"},
        decision="approve",
        comment="approved in test",
    )
    return decided, blocked


def _ready_order(
    db: Session, organization_id: uuid.UUID, actor: User, currency: str = "USD"
) -> tuple[PurchaseOrder, dict]:
    supplier, product = _catalog(db, organization_id)
    _policy(db, organization_id)
    order = _order(db, organization_id, actor, supplier, product, currency)
    approver = _approver(db, organization_id)
    decided, blocked = _approve(db, order, actor, approver)
    assert getattr(decided, "status", None) == "approved", (decided, blocked, order.status)
    assert order.status == "approved", (order.status, blocked)
    return order, {"blocked": blocked, "approver": approver}


def test_order_totals_and_approval_separation(db: Session, client) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, info = _ready_order(db, org.id, user)
    assert info["blocked"] == "self_approval_blocked"
    assert order.status == "approved"
    assert order.subtotal == Decimal("100.0000")
    assert order.discount_total == Decimal("10.0000")
    assert order.total_amount == Decimal("100.0000")
    assert order.approved_snapshot is not None
    assert order.approved_snapshot["total_amount"] == "100.0000"
    validation = order_service.validate_order(db, order)
    assert validation["valid"] is True


def test_approved_snapshot_is_immutable_and_revision_required(db: Session, client) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    with pytest.raises(Exception) as excinfo:
        order_service.update_order(
            db, order=order, payload={"payment_terms": "Net 60"}, actor_id=user.id
        )
    assert "order_locked" in str(excinfo.value)
    revised = order_service.revise_order(
        db,
        order=order,
        payload={"charges": "25.00"},
        reason="Supplier surcharge",
        actor_id=user.id,
    )
    assert revised.revision == 2
    assert revised.status == "draft"
    assert revised.approved_snapshot is None
    assert revised.total_amount == Decimal("115.0000")


def test_supplier_routing_is_idempotent_over_real_http(
    db: Session, client, supplier_url: str
) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, supplier_url)
    first = routing.submit_order(db, order=order, connection=connection, actor_id=user.id)
    assert first.status == "acknowledged"
    assert first.external_order_id
    assert order.status == "sent"
    second = routing.submit_order(db, order=order, connection=connection, actor_id=user.id)
    assert second.id == first.id
    assert second.external_order_id == first.external_order_id
    assert second.attempts == 1


def test_supplier_rejection_is_recorded(db: Session, client, supplier_url: str) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, supplier_url)
    supplier_app._state["scenario"] = "po_reject"
    row = routing.submit_order(db, order=order, connection=connection, actor_id=user.id)
    assert row.status == "failed"
    assert row.last_error_code == "http_409"
    assert order.status == "approved"


def test_lost_response_is_recovered_by_lookup(db: Session, client, supplier_url: str) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, supplier_url)
    supplier_app._state["scenario"] = "po_lost_response"
    row = routing.submit_order(db, order=order, connection=connection, actor_id=user.id)
    assert row.status == "ambiguous"
    assert row.last_error_code == "http_504"
    supplier_app._state["scenario"] = "ok"
    recovered = routing.resolve_ambiguous(db, routing=row, connection=connection, actor_id=user.id)
    assert recovered.status == "acknowledged"
    assert recovered.external_order_id
    assert order.status == "sent"


def test_lost_response_is_recovered_through_the_api(db: Session, client, supplier_url: str) -> None:
    """An accepted order whose response was lost is recovered by the documented lookup path."""
    from backend.tests.conftest import login

    login(client, db, 1)
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, supplier_url)
    supplier_app._state["scenario"] = "po_lost_response"
    submitted = client.post(
        f"/api/v1/procurement/purchase-orders/{order.id}/route",
        params={"connection_id": connection.id},
    )
    assert submitted.status_code == 201, submitted.text
    assert submitted.json()["status"] == "ambiguous"

    # A gateway timeout may follow acceptance: a second POST must require lookup first.
    blocked = client.post(
        f"/api/v1/procurement/purchase-orders/{order.id}/route",
        params={"connection_id": connection.id},
    )
    assert blocked.status_code == 409
    assert "routing_ambiguous" in blocked.json()["error"]["message"]

    supplier_app._state["scenario"] = "ok"
    resolved = client.post(f"/api/v1/procurement/purchase-orders/{order.id}/route/resolve")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "acknowledged"
    assert resolved.json()["external_order_id"]
    assert db.get(PurchaseOrder, order.id).status == "sent"


def test_supplier_timeout_persists_ambiguity_and_recovers_through_the_api(
    db: Session, client, supplier_url: str
) -> None:
    """An actual timeout must not erase the ambiguity record the recovery path depends on."""
    from backend.tests.conftest import login

    login(client, db, 1)
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, supplier_url)
    connection.request_timeout_seconds = 2
    db.flush()
    # The simulator accepts and stores the order, then withholds the response until the client
    # times out: the supplier holds an order the caller never saw acknowledged.
    supplier_app._state["scenario"] = "po_accepted_timeout"
    timed_out = client.post(
        f"/api/v1/procurement/purchase-orders/{order.id}/route",
        params={"connection_id": connection.id},
    )
    assert timed_out.status_code == 422, timed_out.text
    assert "supplier_timeout" in timed_out.json()["error"]["message"]

    # The ambiguity record and its audit event survive the failed request, including a later
    # rollback in another unit of work.
    db.rollback()
    recorded = db.scalar(
        select(SupplierOrderRouting).where(SupplierOrderRouting.order_id == order.id)
    )
    assert recorded is not None
    assert recorded.status == "ambiguous"
    assert recorded.attempts == 1
    assert recorded.last_error_code == "supplier_timeout"
    failures = db.scalars(
        select(AuditEvent).where(
            AuditEvent.entity_id == recorded.id,
            AuditEvent.action == "procurement.routing.failed",
        )
    ).all()
    assert len(failures) == 1

    # Resubmitting an unresolved attempt is refused so no duplicate supplier order can be created.
    duplicate = client.post(
        f"/api/v1/procurement/purchase-orders/{order.id}/route",
        params={"connection_id": connection.id},
    )
    assert duplicate.status_code == 409
    assert "routing_ambiguous" in duplicate.json()["error"]["message"]
    db.refresh(recorded)
    assert recorded.attempts == 1

    # Lookup recovery acknowledges the order the supplier already accepted.
    supplier_app._state["scenario"] = "ok"
    resolved = client.post(f"/api/v1/procurement/purchase-orders/{order.id}/route/resolve")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "acknowledged"
    external_order_id = resolved.json()["external_order_id"]
    assert external_order_id
    assert db.get(PurchaseOrder, order.id).status == "sent"

    # A repeat submission of the acknowledged revision stays idempotent.
    repeat = client.post(
        f"/api/v1/procurement/purchase-orders/{order.id}/route",
        params={"connection_id": connection.id},
    )
    assert repeat.status_code == 201, repeat.text
    assert repeat.json()["external_order_id"] == external_order_id
    assert repeat.json()["attempts"] == 1


def _routed_order(
    db: Session, organization_id: uuid.UUID, actor: User, supplier_url: str
) -> tuple[PurchaseOrder, IntegrationConnection]:
    order, _ = _ready_order(db, organization_id, actor)
    connection = _connection(db, organization_id, supplier_url)
    routing.submit_order(db, order=order, connection=connection, actor_id=actor.id)
    return order, connection


def test_complete_confirmation_confirms_order(db: Session, client, supplier_url: str) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, connection = _routed_order(db, org.id, user, supplier_url)
    routing_row = db.query(routing.SupplierOrderRouting).filter_by(order_id=order.id).one()
    result = confirmations_service.fetch_and_process(
        db,
        order=order,
        routing=routing_row,
        connection=connection,
        actor_id=user.id,
    )
    assert result is not None
    assert result["status"] == "complete"
    assert result["order_status"] == "confirmed"
    assert result["discrepancies"] == 0


def test_partial_confirmation_does_not_confirm_order(
    db: Session, client, supplier_url: str
) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    supplier_app._state["scenario"] = "po_partial"
    order, connection = _routed_order(db, org.id, user, supplier_url)
    routing_row = db.query(routing.SupplierOrderRouting).filter_by(order_id=order.id).one()
    result = confirmations_service.fetch_and_process(
        db, order=order, routing=routing_row, connection=connection, actor_id=user.id
    )
    assert result is not None
    assert result["order_status"] == "partially_confirmed"


def test_price_discrepancy_blocks_and_requires_reapproval(
    db: Session, client, supplier_url: str
) -> None:
    from backend.app.models import ProcurementDiscrepancy

    user = db.info["user1"]
    org = db.info["org1"]
    supplier_app._state["scenario"] = "po_price_diff"
    order, connection = _routed_order(db, org.id, user, supplier_url)
    routing_row = db.query(routing.SupplierOrderRouting).filter_by(order_id=order.id).one()
    result = confirmations_service.fetch_and_process(
        db, order=order, routing=routing_row, connection=connection, actor_id=user.id
    )
    assert result is not None
    assert result["order_status"] == "discrepancy_detected"
    discrepancy = (
        db.query(ProcurementDiscrepancy)
        .filter_by(order_id=order.id, category="price_mismatch")
        .one()
    )
    assert discrepancy.severity == "blocking"
    assert discrepancy.requires_reapproval is True


def test_duplicate_confirmation_is_detected(db: Session, client, supplier_url: str) -> None:
    from backend.app.models import ProcurementDiscrepancy

    user = db.info["user1"]
    org = db.info["org1"]
    order, connection = _routed_order(db, org.id, user, supplier_url)
    routing_row = db.query(routing.SupplierOrderRouting).filter_by(order_id=order.id).one()
    first = confirmations_service.fetch_and_process(
        db, order=order, routing=routing_row, connection=connection, actor_id=user.id
    )
    second = confirmations_service.fetch_and_process(
        db, order=order, routing=routing_row, connection=connection, actor_id=user.id
    )
    assert first is not None and second is not None
    assert second["duplicate"] is True
    duplicate = (
        db.query(ProcurementDiscrepancy)
        .filter_by(order_id=order.id, category="duplicate_confirmation")
        .first()
    )
    assert duplicate is not None


def test_erp_synchronization_is_idempotent(db: Session, client, erp_url: str) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, erp_url, kind="reference_erp")
    first = erp.synchronize_order(db, order=order, connection=connection, actor_id=user.id)
    second = erp.synchronize_order(db, order=order, connection=connection, actor_id=user.id)
    assert first["erp_order_id"] == second["erp_order_id"]
    assert order.erp_synced_at is not None
    history = erp_status = erp.pull_status(db, order=order, connection=connection, actor_id=user.id)
    assert erp_status["conflicts"] == 0
    assert history["erp_status"] == "posted"


def test_erp_version_conflict_raises_blocking_discrepancy(
    db: Session, client, erp_url: str
) -> None:
    from backend.app.models import ProcurementDiscrepancy

    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, erp_url, kind="reference_erp")
    erp.synchronize_order(db, order=order, connection=connection, actor_id=user.id)
    order.revision += 1
    db.flush()
    erp_app._state["scenario"] = "version_conflict"
    with pytest.raises(erp.ErpError) as excinfo:
        erp.synchronize_order(db, order=order, connection=connection, actor_id=user.id)
    assert excinfo.value.code == "erp_version_conflict"
    conflict = (
        db.query(ProcurementDiscrepancy)
        .filter_by(order_id=order.id, category="erp_version_conflict")
        .one()
    )
    assert conflict.severity == "blocking"


def test_erp_failure_then_recovery(db: Session, client, erp_url: str) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    connection = _connection(db, org.id, erp_url, kind="reference_erp")
    erp_app._state["scenario"] = "server_error"
    with pytest.raises(erp.ErpError):
        erp.synchronize_order(db, order=order, connection=connection, actor_id=user.id)
    erp_app._state["scenario"] = "ok"
    recovered = erp.recover_after_failure(db, order=order, connection=connection, actor_id=user.id)
    assert recovered["status"] == "succeeded"
    assert recovered["erp_order_id"]


def test_fx_ingestion_is_idempotent_and_detects_stale_rates(db: Session, client) -> None:
    org = db.info["org1"]
    record = fx.ingest(
        db,
        organization_id=org.id,
        effective_date=date(2026, 12, 7),
        provider_name="reference",
        currencies=["USD", "HKD", "CNY"],
        mode="manual",
    )
    assert record.status == "succeeded"
    assert record.rate_count > 0
    duplicate = fx.ingest(
        db,
        organization_id=org.id,
        effective_date=date(2026, 12, 7),
        provider_name="reference",
        currencies=["USD", "HKD", "CNY"],
        mode="manual",
    )
    assert duplicate.rate_count == 0
    assert duplicate.status == "skipped"
    fresh = fx.rate_for(db, base="USD", quote="HKD", on_date=date(2026, 12, 8))
    assert fresh.stale is False
    stale = fx.rate_for(db, base="USD", quote="HKD", on_date=date(2026, 12, 20))
    assert stale.stale is True


def _stored_rates(
    db: Session, rows: list[tuple[str, str, str, date]], codes: tuple[str, ...] = ()
) -> None:
    """Replace stored rates for the given currencies so cross-leg dates are deterministic."""
    if db.get(Currency, "EUR") is None:
        db.add(Currency(code="EUR", name="Euro", minor_units=2))
        db.flush()
    involved = {"USD", "HKD", "CNY", "EUR", *codes}
    for left in involved:
        for right in involved:
            if left == right:
                continue
            db.query(ExchangeRate).filter(
                ExchangeRate.base_code == left, ExchangeRate.quote_code == right
            ).delete(synchronize_session=False)
    for base, quote, rate, effective in rows:
        db.add(
            ExchangeRate(
                base_code=base,
                quote_code=quote,
                rate=Decimal(rate),
                effective_date=effective,
                source="reference",
            )
        )
    db.flush()


def test_cross_currency_freshness_is_bounded_by_the_oldest_leg(db: Session, client) -> None:
    """A current leg must not make an older stale cross-rate leg appear fresh."""
    today = date(2026, 12, 8)
    _stored_rates(db, [("EUR", "USD", "1.0800", today), ("EUR", "HKD", "8.4200", today)])
    fresh = fx.rate_for(db, base="USD", quote="HKD", on_date=today)
    assert fresh.path.startswith("cross:")
    assert fresh.stale is False
    assert fresh.age_days == 0
    assert str(fresh.rate) == "7.7962962963"
    assert {leg["pair"] for leg in fresh.legs} == {"USD/EUR", "EUR/HKD"}
    assert {leg["effective_date"] for leg in fresh.legs} == {"2026-12-08"}

    # fresh base leg + stale quote leg
    _stored_rates(
        db, [("EUR", "USD", "1.0800", today), ("EUR", "HKD", "8.4200", date(2026, 11, 20))]
    )
    stale_quote = fx.rate_for(db, base="USD", quote="HKD", on_date=today)
    assert stale_quote.stale is True
    assert stale_quote.effective_date == date(2026, 11, 20)
    assert stale_quote.age_days == 18
    legs = {leg["pair"]: leg for leg in stale_quote.legs}
    assert legs["EUR/HKD"]["effective_date"] == "2026-11-20"
    assert legs["USD/EUR"]["effective_date"] == "2026-12-08"
    assert legs["USD/EUR"]["inverted"] is True
    assert legs["EUR/HKD"]["inverted"] is False
    with pytest.raises(fx.FxError) as excinfo:
        fx.rate_for(db, base="USD", quote="HKD", on_date=today, allow_stale=False)
    assert excinfo.value.code == "stale_rate"

    # stale base leg + fresh quote leg must not be concealed either
    _stored_rates(
        db, [("EUR", "USD", "1.0800", date(2026, 11, 25)), ("EUR", "HKD", "8.4200", today)]
    )
    stale_base = fx.rate_for(db, base="USD", quote="HKD", on_date=today)
    assert stale_base.stale is True
    assert stale_base.effective_date == date(2026, 11, 25)
    assert stale_base.age_days == 13
    assert {leg["effective_date"] for leg in stale_base.legs} == {"2026-11-25", "2026-12-08"}


def test_direct_and_inverse_resolution_respect_allow_stale(db: Session, client) -> None:
    """``allow_stale=False`` must reject an old direct or inverse rate, not just a cross rate."""
    today = date(2026, 12, 8)
    _stored_rates(
        db,
        [
            ("USD", "HKD", "7.8000", date(2026, 11, 20)),
            ("USD", "HKD", "7.9000", date(2026, 12, 20)),
        ],
    )
    direct = fx.rate_for(db, base="USD", quote="HKD", on_date=today)
    # The historical rate effective on the requested date is used, never the later one.
    assert direct.path == "direct"
    assert direct.effective_date == date(2026, 11, 20)
    assert direct.age_days == 18
    assert direct.stale is True
    assert str(direct.rate) == "7.8000000000"
    with pytest.raises(fx.FxError) as excinfo:
        fx.rate_for(db, base="USD", quote="HKD", on_date=today, allow_stale=False)
    assert excinfo.value.code == "stale_rate"
    fresh_direct = fx.rate_for(
        db, base="USD", quote="HKD", on_date=date(2026, 11, 20), allow_stale=False
    )
    assert fresh_direct.stale is False
    assert str(fresh_direct.rate) == "7.8000000000"

    _stored_rates(db, [("HKD", "USD", "0.125", date(2026, 11, 20))])
    inverse = fx.rate_for(db, base="USD", quote="HKD", on_date=today)
    assert inverse.path == "inverse"
    assert inverse.effective_date == date(2026, 11, 20)
    assert inverse.age_days == 18
    assert inverse.stale is True
    assert str(inverse.rate) == "8.0000000000"
    assert isinstance(inverse.rate, Decimal)
    with pytest.raises(fx.FxError) as excinfo:
        fx.rate_for(db, base="USD", quote="HKD", on_date=today, allow_stale=False)
    assert excinfo.value.code == "stale_rate"
    fresh_inverse = fx.rate_for(
        db, base="USD", quote="HKD", on_date=date(2026, 11, 20), allow_stale=False
    )
    assert fresh_inverse.stale is False
    assert str(fresh_inverse.rate) == "8.0000000000"


def test_cross_currency_rate_requires_both_legs(db: Session, client) -> None:
    """A missing leg is a missing rate, never a silently partial conversion."""
    today = date(2026, 12, 8)
    _stored_rates(db, [("EUR", "HKD", "8.4200", today)])
    with pytest.raises(fx.FxError) as excinfo:
        fx.rate_for(db, base="CNY", quote="HKD", on_date=today)
    assert excinfo.value.code == "missing_rate"


def test_reconciliation_snapshot_keeps_the_oldest_cross_currency_leg(db: Session, client) -> None:
    """The frozen reconciliation snapshot records both legs and the age of the older one."""
    user = db.info["user1"]
    org = db.info["org1"]
    today = date(2026, 12, 8)
    _stored_rates(
        db, [("EUR", "USD", "1.0800", today), ("EUR", "HKD", "8.4200", date(2026, 11, 20))]
    )
    order, _ = _ready_order(db, org.id, user, currency="USD")
    record = reconciliation.create_reconciliation(
        db, order=order, actor_id=user.id, report_currency="HKD", rate_date=today
    )
    snapshot = record.rate_snapshot
    assert record.status == "stale_rate"
    assert snapshot["path"].startswith("cross:")
    assert snapshot["effective_date"] == "2026-11-20"
    assert snapshot["stale"] is True
    assert snapshot["rate"] == "7.7962962963"
    assert {leg["effective_date"] for leg in snapshot["legs"]} == {"2026-11-20", "2026-12-08"}

    again = reconciliation.create_reconciliation(
        db, order=order, actor_id=user.id, report_currency="HKD", rate_date=today
    )
    assert again.rate_snapshot["rate"] == snapshot["rate"]
    assert again.rate_snapshot["legs"] == snapshot["legs"]


def test_reconciliation_across_currencies_is_reproducible(db: Session, client) -> None:
    user = db.info["user1"]
    org = db.info["org1"]
    fx.ingest(
        db,
        organization_id=org.id,
        effective_date=date(2026, 12, 7),
        provider_name="reference",
        currencies=["USD", "HKD", "CNY"],
        mode="manual",
    )
    for currency in ("USD", "HKD", "CNY"):
        order, _ = _ready_order(db, org.id, user, currency=currency)
        record = reconciliation.create_reconciliation(
            db, order=order, actor_id=user.id, report_currency="USD", rate_date=date(2026, 12, 7)
        )
        assert record.status in {"balanced", "stale_rate"}
        assert record.rate_snapshot["rate"]
        first_rate = record.rate_snapshot["rate"]
        again = reconciliation.create_reconciliation(
            db, order=order, actor_id=user.id, report_currency="USD", rate_date=date(2026, 12, 7)
        )
        assert again.rate_snapshot["rate"] == first_rate


def test_tenant_isolation_blocks_cross_organization_access(client, db: Session) -> None:
    from backend.tests.conftest import login

    user = db.info["user1"]
    org = db.info["org1"]
    order, _ = _ready_order(db, org.id, user)
    login(client, db, 2)
    response = client.get(f"/api/v1/procurement/purchase-orders/{order.id}")
    assert response.status_code == 404


def _document(
    db: Session,
    organization_id: uuid.UUID,
    supplier: Supplier,
    *,
    po_number: str,
    sku: str,
    quantity: str,
    unit_price: str,
    currency: str,
    total: str,
) -> object:
    from backend.app.models import (
        Document,
        DocumentExtraction,
        ExtractedField,
        ExtractedLineItem,
    )

    document = Document(
        organization_id=organization_id,
        supplier_id=supplier.id,
        filename=f"invoice-{uuid.uuid4().hex[:6]}.pdf",
        content_type="application/pdf",
        extension="pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        storage_key=f"documents/{uuid.uuid4().hex}.pdf",
        source="upload",
        document_type="commercial_invoice",
        status="extracted",
        page_count=1,
    )
    db.add(document)
    db.flush()
    extraction = DocumentExtraction(
        organization_id=organization_id,
        document_id=document.id,
        revision=1,
        status="succeeded",
        document_type="commercial_invoice",
        profile_name="generic",
        profile_version="1",
        text_engine="pypdf",
        header_data={},
        normalized_data={},
        preprocessing={},
        warnings=[],
    )
    db.add(extraction)
    db.flush()
    for name, value in (
        ("po_number", po_number),
        ("currency", currency),
        ("total_amount", total),
    ):
        db.add(
            ExtractedField(
                organization_id=organization_id,
                document_id=document.id,
                extraction_id=extraction.id,
                field_name=name,
                raw_value=value,
                normalized_value=value,
            )
        )
    db.add(
        ExtractedLineItem(
            organization_id=organization_id,
            document_id=document.id,
            extraction_id=extraction.id,
            line_number=1,
            supplier_sku=sku,
            internal_sku=None,
            description="Procured assembly",
            quantity=Decimal(quantity),
            uom="PCS",
            unit_price=Decimal(unit_price),
            line_amount=Decimal(quantity) * Decimal(unit_price),
            currency_code=currency,
            raw={},
            corrected=False,
        )
    )
    db.flush()
    return document


def test_document_association_verifies_matching_invoice(db: Session, client) -> None:
    from backend.app.procurement import document_link

    user = db.info["user1"]
    org = db.info["org1"]
    supplier, product = _catalog(db, org.id)
    _policy(db, org.id)
    order = _order(db, org.id, user, supplier, product)
    approver = _approver(db, org.id)
    _approve(db, order, user, approver)
    document = _document(
        db,
        org.id,
        supplier,
        po_number=order.order_number,
        sku="SUP-SKU-1",
        quantity="4",
        unit_price="25.0000",
        currency="USD",
        total="100.0000",
    )
    link = document_link.link_document(
        db, order=order, document=document, link_type="commercial_invoice", actor_id=user.id
    )
    assert link.status == "verified"
    assert link.supplier_match is True
    assert link.comparison["blocking_count"] == 0
    assert link.document_checksum == document.sha256
    listed = document_link.list_links(db, order=order)
    assert len(listed) == 1
    assert listed[0]["filename"] == document.filename


def test_document_association_detects_price_and_reference_mismatch(db: Session, client) -> None:
    from backend.app.procurement import document_link

    user = db.info["user1"]
    org = db.info["org1"]
    supplier, product = _catalog(db, org.id)
    _policy(db, org.id)
    order = _order(db, org.id, user, supplier, product)
    approver = _approver(db, org.id)
    _approve(db, order, user, approver)
    document = _document(
        db,
        org.id,
        supplier,
        po_number="PO-OTHER-000001",
        sku="SUP-SKU-1",
        quantity="4",
        unit_price="30.0000",
        currency="HKD",
        total="120.0000",
    )
    link = document_link.link_document(
        db, order=order, document=document, link_type="commercial_invoice", actor_id=user.id
    )
    codes = {finding["code"] for finding in link.comparison["findings"]}
    assert link.status == "discrepancies"
    assert "unit_price_mismatch" in codes
    assert "currency_mismatch" in codes
    assert "missing_purchase_order_reference" in codes
