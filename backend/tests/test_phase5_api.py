"""PostgreSQL integration tests for supplier connectors, imports and discrepancies."""

import base64
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.integrations import queue, scheduler
from backend.app.integrations.synchronization import run_synchronization
from backend.app.models import (
    AuditEvent,
    IntegrationConnection,
    Supplier,
    SupplierDiscrepancy,
    SupplierProduct,
)
from backend.tests.conftest import login

CATALOG_CSV = (
    "supplier_sku,description,unit,unit_price,currency,lead_days,effective_date,"
    "minimum_order_quantity,available\n"
    "IT-001,Widget one,PCS,10.5000,USD,14,2026-09-01,5.000,true\n"
    "IT-002,Widget two,PCS,20.2500,USD,21,2026-09-01,10.000,true\n"
    "IT-003,Widget three,BOX,99.9900,HKD,30,2026-09-01,1.000,false\n"
)
UPDATED_CSV = (
    "supplier_sku,description,unit,unit_price,currency,lead_days,effective_date,"
    "minimum_order_quantity,available\n"
    "IT-001,Widget one,PCS,14.7000,USD,14,2026-10-01,5.000,true\n"
    "IT-002,Widget two,PCS,20.2500,USD,45,2026-10-01,10.000,true\n"
    "IT-004,Widget four,SET,5.0000,USD,7,2026-10-01,2.000,true\n"
)


@pytest.fixture
def secret_key(monkeypatch: pytest.MonkeyPatch) -> str:
    value = base64.b64encode(b"p" * 32).decode()
    monkeypatch.setenv("TRADEFLOW_INTEGRATION_SECRET_KEY", value)
    monkeypatch.setenv("TRADEFLOW_INTEGRATION_ROOT", "/tmp/tradeflow-integration-test")
    get_settings.cache_clear()
    yield value
    get_settings.cache_clear()


def supplier_of(db: Session, *, organization_id: uuid.UUID, name: str = "API Supplier") -> Supplier:
    supplier = Supplier(
        organization_id=organization_id,
        name=name,
        external_id=f"SUP-{uuid.uuid4().hex[:8]}",
        country="HK",
        currency_code="USD",
    )
    db.add(supplier)
    db.flush()
    return supplier


def connection_for(
    db: Session,
    *,
    organization_id: uuid.UUID,
    supplier: Supplier,
    connector_type: str = "manual_upload",
    enabled: bool = True,
    **overrides: object,
) -> IntegrationConnection:
    connection = IntegrationConnection(
        organization_id=organization_id,
        name=f"Connector {uuid.uuid4().hex[:6]}",
        supplier_id=supplier.id,
        connector_type=connector_type,
        kind=connector_type,
        partner_id=supplier.external_id,
        status="enabled" if enabled else "disabled",
        parser_profile="supplier_catalog_v1",
        metadata_safe={},
        **overrides,  # type: ignore[arg-type]
    )
    db.add(connection)
    db.flush()
    return connection


def upload(
    client: TestClient,
    *,
    supplier_id: uuid.UUID,
    content: str = CATALOG_CSV,
    filename: str = "catalog.csv",
    mode: str = "full",
) -> dict:
    response = client.post(
        "/api/v1/integrations/imports/upload",
        files={"file": (filename, content.encode(), "text/csv")},
        data={"supplier_id": str(supplier_id), "mode": mode},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_rest_connection_masks_credentials(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    response = client.post(
        "/api/v1/integrations/connections",
        json={
            "name": "Reference REST",
            "connector_type": "supplier_rest",
            "supplier_id": str(supplier.id),
            "enabled": True,
            "base_url": "https://supplier.example.invalid/api",
            "auth_method": "bearer",
            "page_size": 25,
            "credentials": {"bearer_token": "super-secret-token"},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["has_stored_credential"] is True
    assert "super-secret-token" not in response.text
    fetched = client.get(f"/api/v1/integrations/connections/{body['id']}")
    assert fetched.status_code == 200
    assert "super-secret-token" not in fetched.text
    assert "bearer_token" not in fetched.text


def test_rest_connector_requires_base_url(client: TestClient, db: Session, secret_key: str) -> None:
    login(client, db)
    supplier = supplier_of(db, organization_id=db.info["org1"].id)
    db.commit()
    response = client.post(
        "/api/v1/integrations/connections",
        json={
            "name": "Broken REST",
            "connector_type": "supplier_rest",
            "supplier_id": str(supplier.id),
            "auth_method": "none",
        },
    )
    assert response.status_code == 422


def test_ssrf_blocked_destination_fails_connectivity(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(
        db,
        organization_id=org.id,
        supplier=supplier,
        connector_type="supplier_rest",
        base_url="http://169.254.169.254/latest",
        auth_method="none",
    )
    db.commit()
    response = client.post(f"/api/v1/integrations/connections/{connection.id}/test")
    assert response.status_code == 422
    assert "blocked_destination" in response.text or "blocked_scheme" in response.text
    db.refresh(connection)
    assert connection.health_status == "unreachable"


def test_manual_upload_stages_and_applies(client: TestClient, db: Session, secret_key: str) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    batch = upload(client, supplier_id=supplier.id)
    assert batch["status"] == "ready_to_apply"
    assert batch["total_records"] == 3
    assert batch["valid_records"] == 3
    preview = client.get(f"/api/v1/integrations/imports/{batch['id']}")
    assert preview.status_code == 200
    body = preview.json()
    assert body["preview"]["counts"]["new"] == 3
    applied = client.post(f"/api/v1/integrations/imports/{batch['id']}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["inserted"] == 3
    assert applied.json()["status"] == "applied"
    assert db.query(SupplierProduct).filter_by(organization_id=org.id).count() == 3


def test_reupload_is_detected_as_duplicate(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    second = upload(client, supplier_id=supplier.id)
    assert second["status"] == "cancelled"
    assert second["error_code"] == "duplicate_source_file"
    assert second["duplicate_of_id"] == first["id"]
    assert db.query(SupplierProduct).filter_by(organization_id=org.id).count() == 3


def test_price_history_records_revisions(client: TestClient, db: Session, secret_key: str) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    second = upload(client, supplier_id=supplier.id, content=UPDATED_CSV, mode="incremental")
    assert second["status"] in {"ready_to_apply", "review_required"}
    client.post(f"/api/v1/integrations/imports/{second['id']}/apply")
    mapping = (
        db.query(SupplierProduct).filter_by(organization_id=org.id, supplier_sku="IT-001").one()
    )
    history = client.get(
        "/api/v1/integrations/price-history",
        params={"supplier_product_id": str(mapping.id)},
    )
    assert history.status_code == 200
    revisions = history.json()["revisions"]
    assert len(revisions) >= 2
    amounts = {Decimal(str(item["amount"])) for item in revisions}
    assert Decimal("10.5000") in amounts
    assert Decimal("14.7000") in amounts


def test_lead_time_change_creates_discrepancy(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    second = upload(client, supplier_id=supplier.id, content=UPDATED_CSV, mode="incremental")
    categories = {
        item["category"]
        for item in client.get(
            "/api/v1/integrations/discrepancies", params={"status": "open"}
        ).json()["items"]
    }
    assert "unexpected_lead_time_increase" in categories
    assert "unexpected_price_increase" in categories
    assert second["status"] == "review_required"


def test_discrepancy_resolution_requires_comment_and_audits(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    upload(client, supplier_id=supplier.id, content=UPDATED_CSV, mode="incremental")
    discrepancy = db.query(SupplierDiscrepancy).filter_by(organization_id=org.id).first()
    assert discrepancy is not None
    without_comment = client.post(
        f"/api/v1/integrations/discrepancies/{discrepancy.id}/resolve",
        json={"action": "accept"},
    )
    assert without_comment.status_code == 422
    resolved = client.post(
        f"/api/v1/integrations/discrepancies/{discrepancy.id}/resolve",
        json={"action": "accept", "comment": "Confirmed with supplier by email"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"
    actions = {event.action for event in db.query(AuditEvent).filter_by(organization_id=org.id)}
    assert "integration.discrepancy.resolved" in actions


def test_invalid_rows_are_reported_and_not_applied(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    broken = (
        "supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        "IT-100,Good row,PCS,5.0000,USD,10,2026-09-01\n"
        "IT-101,Bad price,PCS,abc,USD,10,2026-09-01\n"
        "IT-102,Missing currency,PCS,5.0000,,10,2026-09-01\n"
    )
    batch = upload(client, supplier_id=supplier.id, content=broken)
    assert batch["invalid_records"] == 2
    detail = client.get(f"/api/v1/integrations/imports/{batch['id']}").json()
    rules = {issue["rule_id"] for issue in detail["preview"]["issues"]}
    assert "invalid_price" in rules
    assert "missing_currency" in rules
    applied = client.post(f"/api/v1/integrations/imports/{batch['id']}/apply")
    assert applied.status_code == 200
    assert applied.json()["inserted"] == 1


def test_full_snapshot_deactivates_missing_products(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    partial = (
        "supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        "IT-001,Widget one,PCS,10.5000,USD,14,2026-09-01\n"
    )
    second = upload(client, supplier_id=supplier.id, content=partial, mode="full")
    client.post(f"/api/v1/integrations/imports/{second['id']}/apply")
    inactive = db.query(SupplierProduct).filter_by(organization_id=org.id, active=False).all()
    assert len(inactive) == 2
    assert db.query(SupplierProduct).filter_by(organization_id=org.id).count() == 3


def test_incremental_snapshot_does_not_deactivate(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    first = upload(client, supplier_id=supplier.id)
    client.post(f"/api/v1/integrations/imports/{first['id']}/apply")
    partial = (
        "supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        "IT-001,Widget one,PCS,10.5000,USD,14,2026-09-01\n"
    )
    second = upload(client, supplier_id=supplier.id, content=partial, mode="incremental")
    client.post(f"/api/v1/integrations/imports/{second['id']}/apply")
    assert db.query(SupplierProduct).filter_by(organization_id=org.id, active=False).count() == 0


PASSWORD_LOCAL = "Strong!TestPassword123"


def _role_user(db: Session, *, org_no: int, role_name: str) -> None:
    from backend.app.models import Role, User
    from backend.app.security.auth import hash_password

    org = db.info[f"org{org_no}"]
    role = db.query(Role).filter_by(organization_id=org.id, name=role_name).one()
    user = User(
        organization_id=org.id,
        email=f"{role_name.lower().replace(' ', '-')}{org_no}@example.invalid",
        display_name=role_name,
        password_hash=hash_password(PASSWORD_LOCAL),
    )
    user.roles = [role]
    db.add(user)
    db.flush()


def test_read_only_role_cannot_modify_connections(
    client: TestClient, db: Session, secret_key: str
) -> None:
    _role_user(db, org_no=1, role_name="Management Viewer")
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    db.commit()
    client.post("/api/v1/auth/logout")
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization": org.legal_id,
            "email": "management-viewer1@example.invalid",
            "password": PASSWORD_LOCAL,
        },
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    denied = client.post(
        "/api/v1/integrations/connections",
        json={
            "name": "Forbidden",
            "connector_type": "manual_upload",
            "supplier_id": str(supplier.id),
        },
    )
    assert denied.status_code == 403
    allowed = client.get("/api/v1/integrations/connections")
    assert allowed.status_code == 200


def test_cross_organization_access_is_refused(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db, no=1)
    org1 = db.info["org1"]
    supplier = supplier_of(db, organization_id=org1.id)
    connection = connection_for(db, organization_id=org1.id, supplier=supplier)
    db.commit()
    client.post("/api/v1/auth/logout")
    login(client, db, no=2)
    response = client.get(f"/api/v1/integrations/connections/{connection.id}")
    assert response.status_code == 404


def test_synchronization_requires_enabled_connector(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(db, organization_id=org.id, supplier=supplier, enabled=False)
    db.commit()
    response = client.post(
        f"/api/v1/integrations/connections/{connection.id}/synchronizations",
        json={"mode": "full"},
    )
    assert response.status_code == 409
    assert "connector_disabled" in response.text


def test_concurrent_synchronizations_are_refused(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(db, organization_id=org.id, supplier=supplier)
    db.commit()
    first = client.post(
        f"/api/v1/integrations/connections/{connection.id}/synchronizations",
        json={"mode": "full"},
    )
    assert first.status_code == 202, first.text
    second = client.post(
        f"/api/v1/integrations/connections/{connection.id}/synchronizations",
        json={"mode": "full"},
    )
    assert second.status_code == 409
    assert "synchronization_in_progress" in second.text


def test_failed_execution_records_events_and_health(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(
        db,
        organization_id=org.id,
        supplier=supplier,
        connector_type="supplier_rest",
        base_url="http://127.0.0.1:9/unreachable",
        auth_method="none",
        request_timeout_seconds=1,
        max_retries=0,
    )
    db.commit()
    execution = run_synchronization(
        db, connection=connection, trigger_type="manual", mode="incremental"
    )
    db.commit()
    assert execution.outcome == "failed"
    assert execution.error_code in {"connection_error", "blocked_destination", "blocked_scheme"}
    detail = client.get(f"/api/v1/integrations/executions/{execution.id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["outcome"] == "failed"
    stages = [event["stage"] for event in payload["events"]]
    assert "started" in stages
    assert "failed" in stages
    db.refresh(connection)
    assert connection.health_status == "unreachable"


def test_scheduler_enqueues_due_connectors(
    client: TestClient, db: Session, secret_key: str
) -> None:
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(
        db,
        organization_id=org.id,
        supplier=supplier,
        schedule_interval_seconds=600,
        last_success_at=datetime.now(UTC) - timedelta(hours=2),
    )
    not_due = connection_for(
        db,
        organization_id=org.id,
        supplier=supplier,
        schedule_interval_seconds=600,
        last_success_at=datetime.now(UTC),
    )
    db.flush()
    created = scheduler.enqueue_due(db)
    db.flush()
    queued_for = {job.connection_id for job in created}
    assert connection.id in queued_for
    assert not_due.id not in queued_for
    again = scheduler.enqueue_due(db)
    assert all(job.connection_id != connection.id for job in again)


def test_queue_recovery_requeues_expired_jobs(
    client: TestClient, db: Session, secret_key: str
) -> None:
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection = connection_for(db, organization_id=org.id, supplier=supplier)
    job = queue.enqueue(
        db,
        connection=connection,
        mode="full",
        trigger_type="manual",
        requested_by_id=None,
        correlation_id="test",
    )
    db.flush()
    claimed = queue.claim_next(db, worker_id="worker-test")
    assert claimed is not None
    claimed.lock_expires_at = datetime.now(UTC) - timedelta(minutes=5)
    db.flush()
    recovered = queue.recover_stale(db)
    db.flush()
    assert recovered >= 1
    db.refresh(job)
    assert job.status == "queued"


def test_overview_aggregation_is_server_side(
    client: TestClient, db: Session, secret_key: str
) -> None:
    login(client, db)
    org = db.info["org1"]
    supplier = supplier_of(db, organization_id=org.id)
    connection_for(db, organization_id=org.id, supplier=supplier)
    db.commit()
    upload(client, supplier_id=supplier.id)
    response = client.get("/api/v1/integrations/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["connections"]["total"] >= 1
    assert body["connections"]["enabled"] >= 1
    assert body["pending_imports"] >= 1
