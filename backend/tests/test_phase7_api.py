"""Phase 7 API tests: authorization, tenant isolation, export and document comparison."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    Document,
    DocumentExtraction,
    ExtractedField,
    ExtractedLineItem,
    LogisticsDiscrepancy,
    Role,
    User,
)
from backend.app.security.auth import hash_password
from backend.tests.conftest import login
from backend.tests.test_phase7_units import confirmed_order_rows, create_test_shipment

PASSWORD = "Strong!TestPassword123"


def _viewer(db: Session, organization_id: uuid.UUID) -> User:
    role = db.scalar(
        select(Role).where(
            Role.organization_id == organization_id, Role.name == "Management Viewer"
        )
    )
    assert role is not None
    user = User(
        organization_id=organization_id,
        email=f"p7-viewer-{uuid.uuid4().hex[:6]}@example.invalid",
        display_name="Phase 7 Viewer",
        password_hash=hash_password(PASSWORD),
    )
    user.roles = [role]
    db.add(user)
    db.flush()
    return user


def test_shipment_api_rejects_over_allocation(db: Session, client) -> None:
    login(client, db)
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id, quantity="10")
    db.commit()
    response = client.post(
        "/api/v1/logistics/shipments",
        json={
            "mode": "ocean",
            "order_ids": [str(order.id)],
            "lines": [{"order_id": str(order.id), "order_line_id": str(line.id), "quantity": "11"}],
        },
    )
    assert response.status_code == 422
    assert "quantity_exceeds_confirmed" in response.json()["error"]["message"]
    accepted = client.post(
        "/api/v1/logistics/shipments",
        json={
            "mode": "ocean",
            "order_ids": [str(order.id)],
            "lines": [{"order_id": str(order.id), "order_line_id": str(line.id), "quantity": "4"}],
            "origin_location": "Shenzhen",
            "destination_location": "Singapore",
        },
    )
    assert accepted.status_code == 201, accepted.text
    shipment_id = accepted.json()["id"]
    detail = client.get(f"/api/v1/logistics/shipments/{shipment_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["status"] == "draft"
    assert payload["allocated_quantity"] == "4.000"
    assert "booked" in payload["available_transitions"]
    registry = client.get("/api/v1/logistics/shipments", params={"search": "SHP-"})
    assert registry.status_code == 200
    assert registry.json()["total"] >= 1
    overview = client.get("/api/v1/logistics/overview")
    assert overview.status_code == 200
    assert overview.json()["total_shipments"] >= 1


def test_shipment_api_exports_structured_data_and_pdf(db: Session, client) -> None:
    login(client, db)
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    csv_response = client.get(f"/api/v1/logistics/shipments/{shipment.id}/export?format=csv")
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert shipment.shipment_number in csv_response.text
    json_response = client.get(f"/api/v1/logistics/shipments/{shipment.id}/export?format=json")
    assert json_response.status_code == 200
    body = json_response.json()
    assert body["document_class"] == "internal_reference_summary"
    assert body["shipment_number"] == shipment.shipment_number
    pdf_response = client.get(f"/api/v1/logistics/shipments/{shipment.id}/pdf")
    assert pdf_response.status_code == 200
    assert pdf_response.headers["content-type"] == "application/pdf"
    assert pdf_response.content.startswith(b"%PDF")
    assert len(pdf_response.headers["X-Document-SHA256"]) == 64


def test_shipment_visibility_is_organization_scoped(db: Session, client) -> None:
    login(client, db)
    org1 = db.info["org1"]
    order, line = confirmed_order_rows(db, org1.id)
    shipment = create_test_shipment(db, org1.id, order, line)
    assert client.get(f"/api/v1/logistics/shipments/{shipment.id}").status_code == 200
    login(client, db, no=2)
    assert client.get(f"/api/v1/logistics/shipments/{shipment.id}").status_code == 404
    listing = client.get("/api/v1/logistics/shipments")
    assert listing.status_code == 200
    assert listing.json()["total"] == 0


def test_read_only_role_cannot_mutate_shipments(db: Session, client) -> None:
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    viewer = _viewer(db, org.id)
    client.post(
        "/api/v1/auth/login",
        json={
            "organization": org.legal_id,
            "email": viewer.email,
            "password": PASSWORD,
        },
    )
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    assert client.get(f"/api/v1/logistics/shipments/{shipment.id}").status_code == 200
    blocked = client.post(
        f"/api/v1/logistics/shipments/{shipment.id}/transition",
        json={"status": "booked"},
    )
    assert blocked.status_code == 403
    created = client.post(
        "/api/v1/logistics/shipments",
        json={
            "mode": "ocean",
            "order_ids": [str(order.id)],
            "lines": [{"order_id": str(order.id), "order_line_id": str(line.id), "quantity": "1"}],
        },
    )
    assert created.status_code == 403


def _packing_list(db: Session, organization_id: uuid.UUID, order, quantity: str) -> Document:
    document = Document(
        organization_id=organization_id,
        filename=f"packing-list-{uuid.uuid4().hex[:6]}.pdf",
        content_type="application/pdf",
        extension="pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        storage_key=f"documents/{uuid.uuid4().hex}.pdf",
        source="upload",
        document_type="packing_list",
        status="ready_for_review",
    )
    db.add(document)
    db.flush()
    extraction = DocumentExtraction(
        organization_id=organization_id,
        document_id=document.id,
        revision=1,
        status="succeeded",
        document_type="packing_list",
        header_data={},
        normalized_data={},
        preprocessing={},
        warnings=[],
    )
    db.add(extraction)
    db.flush()
    for name, value in (
        ("po_number", order.order_number),
        ("package_count", "99"),
        ("container_number", "CONT-MISMATCH-1"),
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
            supplier_sku="SUP-SKU-1",
            description="Shipped assembly",
            quantity=Decimal(quantity),
            uom="PCS",
        )
    )
    db.flush()
    return document


def test_document_link_records_comparison_and_discrepancy(db: Session, client) -> None:
    login(client, db)
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id, quantity="10")
    shipment = create_test_shipment(db, org.id, order, line, quantity="4")
    shipment.package_count = 3
    shipment.container_number = "CONT-ACTUAL-1"
    db.flush()
    document = _packing_list(db, org.id, order, quantity="4")
    response = client.post(
        f"/api/v1/logistics/shipments/{shipment.id}/documents",
        json={"document_id": str(document.id), "link_type": "packing_list"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    codes = {finding["code"] for finding in body["comparison"]["findings"]}
    assert "package_count_mismatch" in codes
    assert "container_mismatch" in codes
    assert "quantity_mismatch" not in codes
    assert body["status"] == "discrepancies"
    discrepancies = client.get(f"/api/v1/logistics/shipments/{shipment.id}/discrepancies")
    assert discrepancies.status_code == 200
    categories = {row["category"] for row in discrepancies.json()["items"]}
    assert "document_mismatch" in categories
    detail = client.get(f"/api/v1/logistics/shipments/{shipment.id}").json()
    assert detail["documents"][0]["filename"] == document.filename
    assert detail["documents"][0]["status"] == "discrepancies"


def test_discrepancy_resolution_api_enforces_review_rules(db: Session, client) -> None:
    login(client, db)
    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    shipment = create_test_shipment(db, org.id, order, line)
    row = LogisticsDiscrepancy(
        organization_id=org.id,
        shipment_id=shipment.id,
        category="transit_delay",
        severity="high",
        status="open",
        summary="Shipment past planned arrival",
        original_value={"planned_arrival": date.today().isoformat()},
        observed_value={"status": shipment.status},
        dedupe_key=f"{shipment.id}:transit_delay:api",
    )
    db.add(row)
    db.commit()
    missing_comment = client.post(
        f"/api/v1/logistics/discrepancies/{row.id}/resolve",
        json={"action": "reject", "comment": ""},
    )
    assert missing_comment.status_code == 422
    resolved = client.post(
        f"/api/v1/logistics/discrepancies/{row.id}/resolve",
        json={"action": "accept", "comment": "carrier confirmed delay"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "accepted"
    listing = client.get("/api/v1/logistics/discrepancies", params={"status": "all"})
    assert listing.status_code == 200
    assert listing.json()["total"] >= 1
    repeated = client.post(
        f"/api/v1/logistics/discrepancies/{row.id}/resolve",
        json={"action": "accept", "comment": "again"},
    )
    assert repeated.status_code == 422
