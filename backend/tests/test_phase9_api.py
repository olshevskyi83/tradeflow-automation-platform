"""Phase 9 API tests: notifications, operations health, retention and authorization."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.models import Notification, Role, User
from backend.app.notifications import service as notification_service
from backend.app.security.auth import hash_password
from backend.tests.conftest import PASSWORD, login


def test_notifications_require_authentication(client: TestClient, db: Session) -> None:
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.get("/api/v1/operations/health").status_code == 401
    assert client.get("/api/v1/operations/tasks").status_code == 401


def test_inbox_and_summary_return_tenant_notifications(client: TestClient, db: Session) -> None:
    login(client, db)
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="logistics",
        severity="high",
        title="Delay requires review",
        body="Shipment SHP-1 is delayed",
        dedupe_key=f"api:{uuid.uuid4()}",
    )
    db.commit()
    listing = client.get("/api/v1/notifications").json()
    assert any(item["id"] == str(notification.id) for item in listing)
    summary = client.get("/api/v1/notifications/summary").json()
    assert summary["unread"] >= 1
    assert set(summary["by_severity"]) == {"info", "low", "medium", "high", "critical"}


def test_read_and_acknowledge_flow(client: TestClient, db: Session) -> None:
    login(client, db)
    org = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org,
        category="operations",
        severity="high",
        title="Dead letter",
        body="job failed",
        dedupe_key=f"ack-api:{uuid.uuid4()}",
    )
    db.commit()
    read = client.post(f"/api/v1/notifications/{notification.id}/read")
    assert read.status_code == 200
    assert read.json()["read_at"] is not None
    acknowledged = client.post(f"/api/v1/notifications/{notification.id}/acknowledge")
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "acknowledged"


def test_other_organization_cannot_read_notification(client: TestClient, db: Session) -> None:
    org1 = db.info["org1"].id
    notification, _ = notification_service.publish(
        db,
        organization_id=org1,
        category="logistics",
        severity="medium",
        title="Org1 only",
        body="not visible cross tenant",
        dedupe_key=f"tenant:{uuid.uuid4()}",
    )
    db.commit()
    login(client, db, no=2)
    response = client.post(f"/api/v1/notifications/{notification.id}/read")
    assert response.status_code == 404
    assert db.get(Notification, notification.id) is not None


def test_schedules_are_seeded_and_configurable(client: TestClient, db: Session) -> None:
    login(client, db)
    tasks = client.get("/api/v1/operations/tasks").json()
    kinds = {task["kind"] for task in tasks}
    assert {
        "supplier_sync",
        "shipment_tracking",
        "fx_rates",
        "report_schedule",
        "notification_dispatch",
        "retention_cleanup",
    } <= kinds
    target = next(task for task in tasks if task["kind"] == "notification_dispatch")
    updated = client.patch(
        f"/api/v1/operations/tasks/{target['id']}",
        json={"enabled": False, "interval_seconds": 600},
    )
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False
    assert updated.json()["interval_seconds"] == 600


def test_manual_run_creates_execution_record(client: TestClient, db: Session) -> None:
    login(client, db)
    tasks = client.get("/api/v1/operations/tasks").json()
    target = next(task for task in tasks if task["kind"] == "notification_dispatch")
    response = client.post(f"/api/v1/operations/tasks/{target['id']}/run")
    assert response.status_code == 200
    body = response.json()
    assert body["trigger"] == "manual"
    assert body["status"] in {"succeeded", "pending", "dead_letter"}
    assert body["attempts"] >= 1
    jobs = client.get("/api/v1/operations/jobs").json()
    assert any(job["id"] == body["id"] for job in jobs)
    summary = client.get("/api/v1/operations/jobs/summary").json()
    assert "counts" in summary and "dead_letters" in summary


def test_health_reports_operational_checks(client: TestClient, db: Session) -> None:
    login(client, db)
    response = client.get("/api/v1/operations/health")
    assert response.status_code == 200
    body = response.json()
    names = {check["name"] for check in body["checks"]}
    expected = {"scheduler", "worker", "jobs", "notifications", "integrations", "storage", "backup"}
    assert expected <= names
    assert body["status"] in {"ok", "degraded", "fail"}
    storage = client.get("/api/v1/operations/export-storage")
    assert storage.status_code == 200
    assert "documents" in storage.json()["roots"]


def test_retention_api_enforces_safe_defaults(client: TestClient, db: Session) -> None:
    login(client, db)
    created = client.post(
        "/api/v1/operations/retention/policies",
        json={
            "name": f"api-policy-{uuid.uuid4().hex[:6]}",
            "retain_days": 90,
            "mode": "document_types",
            "document_types": ["commercial_invoice"],
        },
    )
    assert created.status_code == 200
    policy = created.json()
    assert policy["enabled"] is False
    assert policy["allow_deletion"] is False
    evaluated = client.post(f"/api/v1/operations/retention/policies/{policy['id']}/evaluate")
    assert evaluated.status_code == 200
    assert evaluated.json()["dry_run"] is True
    destructive = client.post(
        f"/api/v1/operations/retention/policies/{policy['id']}/evaluate?dry_run=false"
    )
    assert destructive.status_code == 409
    assert client.get("/api/v1/operations/retention/policies").status_code == 200


def test_operations_manage_permission_is_enforced(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    viewer_role = db.query(Role).filter_by(organization_id=org, name="Management Viewer").one()
    viewer = User(
        organization_id=org,
        email="viewer@example.invalid",
        display_name="Viewer",
        password_hash=hash_password(PASSWORD),
    )
    viewer.roles = [viewer_role]
    db.add(viewer)
    db.commit()
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization": db.info["org1"].legal_id,
            "email": "viewer@example.invalid",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    assert client.get("/api/v1/operations/health").status_code == 200
    tasks = client.get("/api/v1/operations/tasks").json()
    target = tasks[0]
    forbidden = client.patch(
        f"/api/v1/operations/tasks/{target['id']}", json={"interval_seconds": 900}
    )
    assert forbidden.status_code == 403
    assert client.post("/api/v1/notifications/dispatch").status_code == 403
