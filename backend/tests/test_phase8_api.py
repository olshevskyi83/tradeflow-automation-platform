"""Phase 8 KPI correctness tests against a deterministic synthetic dataset."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalPolicy,
    ApprovalRequest,
    Document,
    DocumentExtraction,
    DocumentProcessingJob,
    ExchangeRate,
    ImportBatch,
    IntegrationConnection,
    IntegrationExecution,
    LogisticsDiscrepancy,
    ProcurementDiscrepancy,
    Product,
    PurchaseOrder,
    PurchaseRequest,
    ReconciliationRecord,
    ReportDefinition,
    Shipment,
    ShipmentCostLine,
    Supplier,
    SupplierCatalogSnapshot,
    SupplierConfirmation,
    SupplierOrderRouting,
    SupplierProduct,
)
from backend.app.reporting import drilldown, service
from backend.app.reporting.aggregations import Filters
from backend.app.reporting.periods import Period

TODAY = datetime.now(UTC).date()
PERIOD = Period(TODAY - timedelta(days=29), TODAY, "last_30_days")
PRIOR = Period(TODAY - timedelta(days=59), TODAY - timedelta(days=30), "previous")
IN_PERIOD = datetime.now(UTC) - timedelta(days=3)
IN_PRIOR = datetime.now(UTC) - timedelta(days=40)


def _order(
    db: Session,
    org: uuid.UUID,
    supplier: Supplier,
    number: str,
    *,
    status: str = "approved",
    currency: str = "USD",
    amount: str = "100.00",
    created_at: datetime | None = None,
) -> PurchaseOrder:
    moment = created_at or IN_PERIOD
    order = PurchaseOrder(
        organization_id=org,
        order_number=number,
        supplier_id=supplier.id,
        status=status,
        currency_code=currency,
        order_date=moment.date(),
        subtotal=Decimal(amount),
        discount_total=Decimal("0"),
        charges_total=Decimal("0"),
        total_amount=Decimal(amount),
        revision=1,
        created_at=moment,
    )
    db.add(order)
    db.flush()
    return order


@pytest.fixture()
def dataset(db: Session) -> dict[str, object]:
    """120 in-period orders, 3 prior-period orders and exact known KPI values."""
    org = db.info["org1"].id
    supplier = Supplier(
        organization_id=org,
        name="KPI Supplier",
        external_id=f"KPI-{uuid.uuid4().hex[:6]}",
        country="HK",
        currency_code="USD",
        active=True,
    )
    inactive = Supplier(
        organization_id=org,
        name="Dormant Supplier",
        external_id=f"DOR-{uuid.uuid4().hex[:6]}",
        country="HK",
        currency_code="USD",
        active=False,
    )
    db.add_all([supplier, inactive])
    db.flush()
    statuses = ["approved"] * 60 + ["confirmed"] * 40 + ["cancelled"] * 20
    orders: list[PurchaseOrder] = []
    for index, status in enumerate(statuses):
        orders.append(
            _order(
                db,
                org,
                supplier,
                f"KPI-{index:04d}",
                status=status,
                currency="HKD" if index >= 100 else "USD",
            )
        )
    for index in range(3):
        _order(
            db,
            org,
            supplier,
            f"PRIOR-{index:04d}",
            status="approved",
            amount="50.00",
            created_at=IN_PRIOR,
        )
    for index in range(2):
        db.add(
            PurchaseRequest(
                organization_id=org,
                request_number=f"REQ-{index:04d}",
                currency_code="USD",
                status="submitted",
                created_at=IN_PERIOD,
            )
        )
    policy = ApprovalPolicy(
        organization_id=org,
        name=f"KPI policy {uuid.uuid4().hex[:6]}",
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
    policy_id = policy.id
    for order in orders[:2]:
        db.add(
            ApprovalRequest(
                organization_id=org,
                order_id=order.id,
                policy_id=policy_id,
                order_revision=1,
                status="pending",
                approvals_count=0,
                required_approvals=1,
                created_at=IN_PERIOD,
            )
        )
    for hours in (2, 4, 6):
        db.add(
            ApprovalRequest(
                organization_id=org,
                order_id=orders[2].id,
                policy_id=policy_id,
                order_revision=1,
                status="approved",
                approvals_count=1,
                required_approvals=1,
                created_at=IN_PERIOD - timedelta(hours=hours),
                decided_at=IN_PERIOD,
            )
        )
    db.flush()
    connection = IntegrationConnection(
        organization_id=org,
        name="KPI supplier REST",
        connector_type="supplier_rest",
        kind="supplier_rest",
        partner_id="KPI-REST",
        base_url="http://kpi.invalid",
        status="enabled",
    )
    db.add(connection)
    db.flush()
    for index in range(5):
        db.add(
            SupplierOrderRouting(
                organization_id=org,
                order_id=orders[index].id,
                connection_id=connection.id,
                order_revision=1,
                idempotency_key=f"route-{index}-{uuid.uuid4().hex[:6]}",
                status="acknowledged",
                created_at=IN_PERIOD,
            )
        )
    for index in range(4):
        db.add(
            SupplierConfirmation(
                organization_id=org,
                order_id=orders[index].id,
                external_confirmation_id=f"CONF-{index}",
                po_revision=1,
                status="complete",
                currency_code="USD",
                total_amount=Decimal("100.00"),
                received_at=IN_PERIOD,
                processed_at=IN_PERIOD,
                created_at=IN_PERIOD,
            )
        )
    db.add(
        SupplierConfirmation(
            organization_id=org,
            order_id=orders[4].id,
            external_confirmation_id="CONF-PARTIAL",
            po_revision=1,
            status="partial",
            currency_code="USD",
            total_amount=Decimal("60.00"),
            received_at=IN_PERIOD,
            processed_at=IN_PERIOD,
            created_at=IN_PERIOD,
        )
    )
    for index, status in enumerate(("open", "open", "accepted")):
        db.add(
            ProcurementDiscrepancy(
                organization_id=org,
                order_id=orders[index].id,
                category="price_mismatch",
                severity="high",
                status=status,
                dedupe_key=f"kpi-disc-{index}-{uuid.uuid4().hex[:6]}",
                detected_at=IN_PERIOD,
            )
        )
    product = Product(
        organization_id=org,
        sku=f"KPI-CAT-{uuid.uuid4().hex[:6]}",
        description="KPI catalog item",
        unit="PCS",
        active=True,
    )
    db.add(product)
    db.flush()
    mapping = SupplierProduct(
        organization_id=org,
        supplier_id=supplier.id,
        product_id=product.id,
        supplier_sku="KPI-SKU",
        active=True,
    )
    batch = ImportBatch(
        organization_id=org,
        source_type="rest",
        parser_profile="supplier_catalog_v1",
        idempotency_key=f"kpi-batch-{uuid.uuid4().hex[:6]}",
    )
    db.add_all([mapping, batch])
    db.flush()
    batch_id = batch.id
    supplier_product_id = mapping.id
    for index, (amount, lead_days) in enumerate([("10.00", 10), ("12.00", 10), ("12.00", 14)]):
        db.add(
            SupplierCatalogSnapshot(
                organization_id=org,
                batch_id=batch_id,
                supplier_product_id=supplier_product_id,
                amount=Decimal(amount),
                currency_code="USD",
                minimum_order_quantity=Decimal("1"),
                lead_days=lead_days,
                available=True,
                captured_at=IN_PERIOD + timedelta(minutes=index),
            )
        )
    delivered_on_time = Shipment(
        organization_id=org,
        shipment_number=f"KPI-SHP-A-{uuid.uuid4().hex[:4]}",
        mode="ocean",
        supplier_id=supplier.id,
        status="delivered",
        currency_code="USD",
        planned_arrival=TODAY - timedelta(days=10),
        actual_arrival=TODAY - timedelta(days=12),
        actual_departure=TODAY - timedelta(days=20),
        delivered_at=datetime.now(UTC) - timedelta(days=12),
        created_at=IN_PERIOD,
    )
    delivered_late = Shipment(
        organization_id=org,
        shipment_number=f"KPI-SHP-B-{uuid.uuid4().hex[:4]}",
        mode="air",
        supplier_id=supplier.id,
        status="delivered",
        currency_code="USD",
        planned_arrival=TODAY - timedelta(days=20),
        actual_arrival=TODAY - timedelta(days=15),
        actual_departure=TODAY - timedelta(days=25),
        delivered_at=datetime.now(UTC) - timedelta(days=15),
        created_at=IN_PERIOD,
    )
    delayed = Shipment(
        organization_id=org,
        shipment_number=f"KPI-SHP-C-{uuid.uuid4().hex[:4]}",
        mode="ocean",
        supplier_id=supplier.id,
        status="in_transit",
        currency_code="USD",
        planned_arrival=TODAY - timedelta(days=2),
        created_at=IN_PERIOD,
    )
    cancelled = Shipment(
        organization_id=org,
        shipment_number=f"KPI-SHP-D-{uuid.uuid4().hex[:4]}",
        mode="ocean",
        supplier_id=supplier.id,
        status="cancelled",
        currency_code="USD",
        created_at=IN_PERIOD,
    )
    db.add_all([delivered_on_time, delivered_late, delayed, cancelled])
    db.flush()

    db.add_all(
        [
            ShipmentCostLine(
                organization_id=org,
                shipment_id=delivered_on_time.id,
                sequence=1,
                cost_type="freight",
                amount=Decimal("100.00"),
                currency_code="USD",
                created_at=IN_PERIOD,
            ),
            ShipmentCostLine(
                organization_id=org,
                shipment_id=delivered_late.id,
                sequence=1,
                cost_type="freight",
                amount=Decimal("700.00"),
                currency_code="CNY",
                created_at=IN_PERIOD,
            ),
            LogisticsDiscrepancy(
                organization_id=org,
                shipment_id=delayed.id,
                category="transit_delay",
                severity="high",
                status="open",
                summary="Delayed shipment",
                dedupe_key=f"kpi-log-{uuid.uuid4().hex[:6]}",
                detected_at=IN_PERIOD,
            ),
        ]
    )
    db.add(
        ReconciliationRecord(
            organization_id=org,
            order_id=orders[10].id,
            reconciliation_number=f"REC-{uuid.uuid4().hex[:6]}",
            base_currency="USD",
            report_currency="USD",
            rate_date=PERIOD.end,
            status="balanced",
            order_total=Decimal("100.00"),
            confirmed_total=Decimal("100.00"),
            erp_total=Decimal("100.00"),
            converted_total=Decimal("100.00"),
            expected_total=Decimal("100.00"),
            difference=Decimal("0.00"),
            difference_percent=Decimal("0.00"),
            tolerance_percent=Decimal("0.50"),
            created_at=IN_PERIOD,
        )
    )
    db.add(
        ExchangeRate(
            base_code="CNY",
            quote_code="USD",
            rate=Decimal("0.1400000000"),
            effective_date=PERIOD.end - timedelta(days=1),
            source="reference",
        )
    )
    documents: list[Document] = []
    for index, status in enumerate(("ready_for_review", "ready_for_review", "approved")):
        document = Document(
            organization_id=org,
            filename=f"kpi-{index}.pdf",
            content_type="application/pdf",
            extension="pdf",
            size_bytes=1024,
            sha256=(uuid.uuid4().hex + uuid.uuid4().hex)[:64],
            storage_key=f"kpi/{index}.pdf",
            source="upload",
            document_type="invoice",
            status=status,
            page_count=1,
            created_at=IN_PERIOD,
        )
        db.add(document)
        documents.append(document)
    db.flush()
    for index, status in enumerate(("succeeded", "succeeded", "failed")):
        db.add(
            DocumentExtraction(
                organization_id=org,
                document_id=documents[index].id,
                revision=1,
                status=status,
                document_type="invoice",
            )
        )
    db.add(
        DocumentProcessingJob(
            organization_id=org,
            document_id=documents[2].id,
            status="failed",
            stage="extract",
            attempts=3,
            max_attempts=3,
            idempotency_key=f"kpi-job-{uuid.uuid4().hex[:6]}",
            created_at=IN_PERIOD,
        )
    )
    for outcome in ("succeeded", "succeeded", "succeeded", "failed"):
        db.add(
            IntegrationExecution(
                organization_id=org,
                connection_id=connection.id,
                external_key=f"kpi-{uuid.uuid4().hex[:6]}",
                outcome=outcome,
                trigger_type="manual",
                mode="catalog",
                started_at=IN_PERIOD,
                completed_at=IN_PERIOD,
                created_at=IN_PERIOD,
            )
        )
    db.flush()
    return {
        "org": org,
        "supplier": supplier,
        "orders": orders,
        "documents": documents,
        "shipments": [delivered_on_time, delivered_late, delayed, cancelled],
    }


def _dashboard(db: Session, org: uuid.UUID, period: Period = PERIOD) -> dict:
    return service.dashboard(db, organization_id=org, period=period, filters=Filters(), today=TODAY)


def test_dashboard_kpis_match_the_deterministic_dataset(db: Session, client, dataset) -> None:
    payload = _dashboard(db, dataset["org"])
    groups = payload["groups"]
    procurement = groups["procurement"]["metrics"]
    assert procurement["procurement.requests"]["value"] == 2
    assert procurement["procurement.orders"]["value"] == 120
    assert procurement["procurement.pending_approvals"]["value"] == 2
    assert procurement["procurement.value_by_currency"]["value"] == {
        "HKD": "2000.00",
        "USD": "10000.00",
    }
    assert procurement["procurement.avg_approval_hours"]["value"] == 4.0
    assert procurement["procurement.confirmation_rate"]["value"]["value"] == 0.8
    assert procurement["procurement.open_discrepancies"]["value"] == 2
    assert procurement["procurement.orders"]["change"]["absolute"] == 117.0

    suppliers = groups["suppliers"]["metrics"]
    assert suppliers["suppliers.active"]["value"] == 1
    assert suppliers["suppliers.catalog_items"]["value"]["available"] == 3
    assert suppliers["suppliers.price_changes"]["value"] == 1
    assert suppliers["suppliers.lead_time_changes"]["value"] == 1
    assert suppliers["suppliers.confirmation_accuracy"]["value"]["value"] == 0.8
    assert suppliers["suppliers.integration_success_rate"]["value"]["value"] == 0.75

    logistics = groups["logistics"]["metrics"]
    assert logistics["logistics.active_shipments"]["value"] == 1
    assert logistics["logistics.shipments_by_mode"]["value"] == {"air": 1, "ocean": 3}
    assert logistics["logistics.on_time_delivery_rate"]["value"]["value"] == 0.5
    assert logistics["logistics.delayed_shipments"]["value"] == 1
    assert logistics["logistics.avg_transit_days"]["value"] == 9.0
    assert logistics["logistics.transport_cost_by_currency"]["value"] == {
        "CNY": "700.00",
        "USD": "100.00",
    }
    assert logistics["logistics.open_discrepancies"]["value"] == 1

    finance = groups["finance"]["metrics"]
    assert finance["finance.reconciled_orders"]["value"] == 1
    assert finance["finance.unreconciled_orders"]["value"] == 39
    assert finance["finance.financial_discrepancies"]["value"] == 0
    assert finance["finance.rate_coverage"]["value"] == {"resolved": 1, "missing": 1, "stale": 0}
    normalized = finance["finance.normalized_total"]["value"]
    assert normalized["total"] == "10000.00"
    assert normalized["unconverted_currencies"] == ["HKD"]
    assert normalized["complete"] is False

    documents = groups["documents"]["metrics"]
    assert documents["documents.processed"]["value"] == {"approved": 1, "ready_for_review": 2}
    assert documents["documents.ocr_success_rate"]["value"]["value"] == 0.6667
    assert documents["documents.awaiting_review"]["value"] == 2
    assert documents["documents.failed_jobs"]["value"] == 1

    integrations = groups["integrations"]["metrics"]
    assert integrations["integrations.success_rate"]["value"]["value"] == 0.75
    assert integrations["integrations.recent_failures"]["value"] == 1
    assert groups["exceptions"]["metrics"]["exceptions.open_total"]["value"] == 4


def test_previous_period_and_boundaries(db: Session, client, dataset) -> None:
    org = dataset["org"]
    payload = _dashboard(db, org)
    assert payload["previous_period"]["start"] == PRIOR.start.isoformat()
    procurement = payload["groups"]["procurement"]["metrics"]["procurement.orders"]
    assert procurement["value"] == 120
    assert procurement["previous_value"] == 3
    prior_payload = _dashboard(db, org, PRIOR)
    assert prior_payload["groups"]["procurement"]["metrics"]["procurement.orders"]["value"] == 3
    edge = Period(TODAY - timedelta(days=3), TODAY - timedelta(days=3), "single_day")
    single = service.dashboard(db, organization_id=org, period=edge, filters=Filters(), today=TODAY)
    assert single["completeness"]["state"] == "complete"
    future = Period(TODAY + timedelta(days=1), TODAY + timedelta(days=5), "future")
    empty = service.dashboard(
        db, organization_id=org, period=future, filters=Filters(), today=TODAY
    )
    assert empty["groups"]["procurement"]["metrics"]["procurement.orders"]["value"] == 0
    assert (
        empty["groups"]["logistics"]["metrics"]["logistics.on_time_delivery_rate"]["value"][
            "reason"
        ]
        == "no_data"
    )


def test_drilldown_totals_match_dashboard_values(db: Session, client, dataset) -> None:
    org = dataset["org"]
    outcome = drilldown.orders(
        db, org, PERIOD, Filters(), limit=200, offset=0, sort="created_at", direction="desc"
    )
    assert outcome.total == 120
    assert len(outcome.rows) == 120
    first_page = drilldown.orders(
        db, org, PERIOD, Filters(), limit=50, offset=100, sort="total_amount", direction="asc"
    )
    assert first_page.total == 120
    assert len(first_page.rows) == 20
    approval_rows = drilldown.pending_approvals(
        db, org, PERIOD, Filters(), limit=25, offset=0, sort="created_at", direction="desc"
    )
    assert approval_rows.total == 2
    shipment_rows = drilldown.shipments(
        db, org, PERIOD, Filters(), limit=25, offset=0, sort="created_at", direction="desc"
    )
    assert shipment_rows.total == 4
    filters = Filters(currency="HKD")
    hkd = drilldown.orders(
        db, org, PERIOD, filters, limit=200, offset=0, sort="created_at", direction="desc"
    )
    assert hkd.total == 20
    with pytest.raises(drilldown.DrilldownError):
        drilldown.orders(
            db, org, PERIOD, Filters(), limit=10, offset=0, sort="drop", direction="desc"
        )


def test_reporting_api_dashboard_and_workspaces(db: Session, client, dataset) -> None:
    from backend.tests.conftest import login

    login(client, db)
    overview = client.get("/api/v1/reporting/overview", params={"preset": "last_30_days"})
    assert overview.status_code == 200, overview.text
    payload = overview.json()
    assert payload["groups"]["procurement"]["metrics"]["procurement.orders"]["value"] == 120
    assert payload["freshness"]["purchase_orders_updated_at"] is not None
    assert payload["metric_catalog"]
    analytics = client.get("/api/v1/reporting/analytics/shipment_performance")
    assert analytics.status_code == 200
    assert "logistics" in analytics.json()["groups"]
    transport = client.get("/api/v1/reporting/analytics/transport_costs")
    assert transport.status_code == 200
    assert {"logistics", "finance"} <= set(transport.json()["groups"])
    assert client.get("/api/v1/reporting/analytics/unknown_workspace").status_code == 404
    metrics = client.get("/api/v1/reporting/metrics")
    assert metrics.status_code == 200
    assert any(item["id"] == "logistics.on_time_delivery_rate" for item in metrics.json()["items"])
    drill = client.get(
        "/api/v1/reporting/drilldown",
        params={"metric": "procurement.orders", "limit": 50, "offset": 100},
    )
    assert drill.status_code == 200
    assert drill.json()["total"] == 120
    assert len(drill.json()["items"]) == 20
    unavailable = client.get("/api/v1/reporting/drilldown", params={"metric": "suppliers.active"})
    assert unavailable.status_code == 422


def test_report_generation_exports_and_execution_history(db: Session, client, dataset) -> None:
    from backend.tests.conftest import login

    login(client, db)
    for export_format in ("json", "csv", "xlsx", "pdf"):
        response = client.post(
            "/api/v1/reporting/reports",
            json={
                "kind": "dashboard_summary",
                "export_format": export_format,
                "preset": "last_30_days",
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "succeeded"
        assert body["trigger"] == "manual"
        assert body["row_count"] > 10
        download = client.get(f"/api/v1/reporting/reports/executions/{body['id']}/download")
        assert download.status_code == 200
        assert download.headers["x-report-checksum"] == body["checksum"]
        if export_format == "csv":
            assert "procurement.orders" in download.text
        if export_format == "pdf":
            assert download.content.startswith(b"%PDF")
        if export_format == "xlsx":
            assert download.content[:2] == b"PK"
    history = client.get("/api/v1/reporting/reports/executions")
    assert history.status_code == 200
    assert history.json()["total"] >= 4


def test_report_definitions_schedule_and_download(db: Session, client, dataset) -> None:
    from backend.tests.conftest import login

    login(client, db)
    created = client.post(
        "/api/v1/reporting/definitions",
        json={
            "name": "Weekly logistics summary",
            "kind": "shipment_performance",
            "export_format": "csv",
            "period_days": 7,
            "cron_interval_hours": 24,
            "schedule_enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    definition = created.json()
    assert definition["schedule_enabled"] is True
    assert definition["next_run_at"] is not None
    duplicate = client.post(
        "/api/v1/reporting/definitions",
        json={"name": "Weekly logistics summary", "kind": "shipment_performance"},
    )
    assert duplicate.status_code == 409
    definition_row = db.get(ReportDefinition, uuid.UUID(definition["id"]))
    assert definition_row is not None
    definition_row.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    run = client.post(f"/api/v1/reporting/definitions/{definition['id']}/run")
    assert run.status_code == 201
    assert run.json()["definition_id"] == definition["id"]
    forced = client.post("/api/v1/reporting/schedules/run")
    assert forced.status_code == 200
    assert forced.json()["generated"] >= 1
    scheduled = forced.json()["items"][0]
    assert scheduled["trigger"] == "scheduled"
    download = client.get(f"/api/v1/reporting/reports/executions/{scheduled['id']}/download")
    assert download.status_code == 200
    repeat = client.post("/api/v1/reporting/schedules/run")
    assert repeat.json()["generated"] == 0


def test_reporting_permissions_and_tenant_isolation(db: Session, client, dataset) -> None:
    from backend.app.models import Role, User
    from backend.app.security.auth import hash_password
    from backend.tests.conftest import PASSWORD, login

    org = db.info["org1"]
    role = db.scalar(
        select(Role).where(Role.organization_id == org.id, Role.name == "Management Viewer")
    )
    assert role is not None
    viewer = User(
        organization_id=org.id,
        email=f"phase8-viewer-{uuid.uuid4().hex[:6]}@example.invalid",
        display_name="Phase 8 Viewer",
        password_hash=hash_password(PASSWORD),
    )
    viewer.roles = [role]
    db.add(viewer)
    db.commit()
    client.post(
        "/api/v1/auth/login",
        json={"organization": org.legal_id, "email": viewer.email, "password": PASSWORD},
    )
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    assert client.get("/api/v1/reporting/overview").status_code == 200
    blocked_export = client.post(
        "/api/v1/reporting/reports", json={"kind": "dashboard_summary", "export_format": "csv"}
    )
    assert blocked_export.status_code == 403
    blocked_definition = client.post(
        "/api/v1/reporting/definitions",
        json={"name": "Viewer report", "kind": "dashboard_summary"},
    )
    assert blocked_definition.status_code == 403
    assert client.get("/api/v1/reporting/reports/executions").json()["total"] == 0
    login(client, db, no=2)
    other = client.get("/api/v1/reporting/overview")
    assert other.status_code == 200
    assert other.json()["groups"]["procurement"]["metrics"]["procurement.orders"]["value"] == 0
    other_drill = client.get("/api/v1/reporting/drilldown", params={"metric": "procurement.orders"})
    assert other_drill.status_code == 200
    assert other_drill.json()["total"] == 0
    assert client.get("/api/v1/reporting/reports/executions").json()["total"] == 0
