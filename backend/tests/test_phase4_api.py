"""PostgreSQL integration tests for document processing, review and generation."""

import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from backend.app.documents.jobs import claim_next, enqueue, recover_stale
from backend.app.models import Document, Product, Role, Supplier, SupplierProduct, User
from backend.app.security.auth import hash_password
from backend.tests.conftest import PASSWORD, login

X = [34, 64, 170, 330, 380, 420, 460, 530]


def _invoice_pdf(
    *,
    number: str = "SZ-INV-T-001",
    currency: str = "USD",
    supplier_sku: str = "T-SKU-1",
    quantity: str = "10.00",
    unit_price: str = "3.25",
    amount: str = "32.50",
) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(34, height - 50, "COMMERCIAL INVOICE")
    pdf.setFont("Helvetica", 9)
    pdf.drawString(34, height - 96, f"Invoice No.: {number}")
    pdf.drawString(300, height - 96, "Invoice Date: 2026-03-02")
    pdf.drawString(34, height - 110, f"Currency: {currency}")
    pdf.drawString(300, height - 110, "Incoterms: FOB")
    pdf.setFont("Helvetica", 8)
    headers = [
        "#",
        "Item No.",
        "Description of goods",
        "HS Code",
        "Qty (PCS)",
        "Unit",
        "Unit Price",
        "Amount",
    ]
    for index, label in enumerate(headers):
        pdf.drawString(X[index], height - 150, label)
    values = ["1", supplier_sku, "Test widget", "850440", quantity, "EA", unit_price, amount]
    for index, value in enumerate(values):
        pdf.drawString(X[index], height - 170, value)
    pdf.drawString(380, height - 200, f"Subtotal: {amount}")
    pdf.drawString(380, height - 214, f"TOTAL AMOUNT: {amount}")
    pdf.save()
    return buffer.getvalue()


def _image_only_pdf() -> bytes:
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader

    image = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(image)
    y = 80
    for line in ("COMMERCIAL INVOICE", "Invoice No.: OCR-1", "Currency: USD"):
        draw.text((80, y), line, fill="black")
        y += 60
    source = io.BytesIO()
    image.save(source, format="PNG")
    source.seek(0)
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.drawImage(ImageReader(source), 0, 0, width=A4[0], height=A4[1])
    pdf.save()
    return buffer.getvalue()


def _catalog(db: Session, organization_id: uuid.UUID) -> tuple[Supplier, Product, SupplierProduct]:
    supplier = Supplier(
        organization_id=organization_id,
        name="Test Supplier Ltd",
        external_id=f"SUP-{uuid.uuid4().hex[:6]}",
        country="CN",
        currency_code="USD",
    )
    db.add(supplier)
    db.flush()
    product = Product(
        organization_id=organization_id,
        sku=f"T-SKU-{uuid.uuid4().hex[:6]}",
        description="Test widget",
        unit="EA",
        hs_code="850440",
    )
    db.add(product)
    db.flush()
    mapping = SupplierProduct(
        organization_id=organization_id,
        supplier_id=supplier.id,
        product_id=product.id,
        supplier_sku=f"T-SUP-{uuid.uuid4().hex[:6]}",
    )
    db.add(mapping)
    db.flush()
    return supplier, product, mapping


def _upload(
    client: TestClient, name: str, payload: bytes, content_type: str = "application/pdf"
) -> dict:
    response = client.post(
        "/api/v1/documents",
        files={"file": (name, payload, content_type)},
        data={"auto_process": "true"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_upload_process_review_and_generation_flow(client: TestClient, db: Session) -> None:
    login(client, db)
    supplier, product, mapping = _catalog(db, db.info["org1"].id)
    created = _upload(client, "invoice.pdf", _invoice_pdf(supplier_sku=mapping.supplier_sku))
    document_id = created["document"]["id"]
    processed = client.post(f"/api/v1/documents/{document_id}/process?run_inline=true")
    assert processed.status_code == 200, processed.text
    detail = client.get(f"/api/v1/documents/{document_id}").json()
    assert detail["document_type"] == "commercial_invoice"
    assert detail["extraction"]["text_engine"] == "pdf-native"
    names = {field["field_name"] for field in detail["fields"]}
    assert {"document_number", "currency", "document_date"} <= names
    assert detail["lines"], detail
    assert detail["lines"][0]["supplier_sku"] == mapping.supplier_sku.upper()
    assert Decimal(str(detail["lines"][0]["line_amount"])) == Decimal("32.50")
    for issue in detail["issues"]:
        assert issue["rule_id"] and issue["severity"] in {"error", "warning", "info"}
    review = client.post(
        f"/api/v1/documents/{document_id}/review",
        json={
            "decision": "approve",
            "comments": "checked against source",
            "override_justification": "verified with the supplier by phone on 2026-03-02",
        },
    )
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "approved"
    invoice = client.post(f"/api/v1/documents/{document_id}/invoices", json={})
    assert invoice.status_code == 201, invoice.text
    invoice_payload = invoice.json()
    assert Decimal(invoice_payload["data"]["totals"]["total"]) == Decimal("32.5000")
    invoice_id = invoice_payload["invoice"]["id"]
    pdf_response = client.get(f"/api/v1/invoices/{invoice_id}/file")
    assert pdf_response.status_code == 200 and pdf_response.content.startswith(b"%PDF-")
    exported = client.get(f"/api/v1/invoices/{invoice_id}/export?format=json")
    assert exported.status_code == 200 and exported.json()["invoice_number"]
    packing = client.post(
        f"/api/v1/documents/{document_id}/packing-lists", json={"invoice_id": invoice_id}
    )
    assert packing.status_code == 422 or packing.status_code == 201
    assert supplier.id and product.id


def test_duplicate_upload_is_rejected(client: TestClient, db: Session) -> None:
    login(client, db)
    payload = _invoice_pdf(number="SZ-INV-DUP-1")
    assert _upload(client, "dup.pdf", payload)["document"]["id"]
    duplicate = client.post(
        "/api/v1/documents", files={"file": ("dup2.pdf", payload, "application/pdf")}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_document"


def test_cross_organization_access_is_denied(client: TestClient, db: Session) -> None:
    login(client, db, no=1)
    document_id = _upload(client, "org1.pdf", _invoice_pdf(number="ORG1-1"))["document"]["id"]
    client.post("/api/v1/auth/logout")
    login(client, db, no=2)
    assert client.get(f"/api/v1/documents/{document_id}").status_code == 404
    assert client.get(f"/api/v1/documents/{document_id}/file").status_code == 404
    assert client.get(f"/api/v1/documents/{document_id}/pages/1/image").status_code == 404


def test_review_requires_justification_for_blocking_issues(client: TestClient, db: Session) -> None:
    login(client, db)
    created = _upload(client, "unknown-sku.pdf", _invoice_pdf(supplier_sku="UNKNOWN-SKU-9"))
    document_id = created["document"]["id"]
    client.post(f"/api/v1/documents/{document_id}/process?run_inline=true")
    detail = client.get(f"/api/v1/documents/{document_id}").json()
    assert any(issue["severity"] == "error" for issue in detail["issues"])
    blocked = client.post(f"/api/v1/documents/{document_id}/review", json={"decision": "approve"})
    assert blocked.status_code == 409
    assert "blocking_validation_issues" in blocked.text
    override = client.post(
        f"/api/v1/documents/{document_id}/review",
        json={
            "decision": "approve",
            "override_justification": (
                "supplier confirmed this is a new product not yet in the catalog"
            ),
        },
    )
    assert override.status_code == 200, override.text
    assert override.json()["reviews"][-1]["override_used"] is True


def test_scanned_document_uses_real_ocr(client: TestClient, db: Session) -> None:
    login(client, db)
    created = _upload(client, "scan.pdf", _image_only_pdf())
    document_id = created["document"]["id"]
    processed = client.post(f"/api/v1/documents/{document_id}/process?run_inline=true")
    assert processed.status_code == 200, processed.text
    detail = client.get(f"/api/v1/documents/{document_id}").json()
    assert detail["pages"][0]["text_source"] == "ocr"
    assert detail["pages"][0]["ocr_confidence"] is not None
    assert detail["ocr_engine"] == "tesseract"
    page_text = client.get(f"/api/v1/documents/{document_id}").json()
    assert page_text["pages"][0]["char_count"] > 10
    image = client.get(f"/api/v1/documents/{document_id}/pages/1/image")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")


def test_spreadsheet_upload_produces_price_list(client: TestClient, db: Session) -> None:
    login(client, db)
    csv = (
        b"Item No.,Description,HS Code,Qty,Unit,Unit Price,Currency\n"
        b"T-SUP-X,Widget,850440,10,EA,3.25,USD\n"
        b"T-SUP-Y,Gadget,850440,5,EA,7.10,USD\n"
    )
    created = _upload(client, "prices.csv", csv, "text/csv")
    document_id = created["document"]["id"]
    client.post(f"/api/v1/documents/{document_id}/process?run_inline=true")
    detail = client.get(f"/api/v1/documents/{document_id}").json()
    assert detail["document_type"] == "supplier_price_list"
    assert detail["extraction"]["text_engine"] == "spreadsheet"
    assert len(detail["lines"]) == 2
    assert detail["lines"][0]["quantity"] == 10.0


def test_job_claim_retry_and_stale_recovery(client: TestClient, db: Session) -> None:
    login(client, db)
    created = _upload(client, "jobs.pdf", _invoice_pdf(number="SZ-JOB-1"))
    document_id = created["document"]["id"]
    document = db.get(Document, uuid.UUID(document_id))
    job = enqueue(db, document=document, requested_by_id=None, reason="test")
    db.flush()
    claimed = claim_next(db, worker_id="test-worker")
    assert claimed is not None and claimed.id == job.id and claimed.status == "running"
    claimed.lock_expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db.flush()
    assert recover_stale(db) == 1
    db.refresh(job)
    assert job.status == "queued" and job.stage == "recovered"
    db.rollback()


def test_management_viewer_cannot_upload_documents(client: TestClient, db: Session) -> None:
    login(client, db)
    viewer_role = (
        db.query(Role).filter_by(organization_id=db.info["org1"].id, name="Management Viewer").one()
    )
    viewer = User(
        organization_id=db.info["org1"].id,
        email=f"viewer-{uuid.uuid4().hex[:6]}@example.invalid",
        display_name="Viewer",
        password_hash=hash_password(PASSWORD),
    )
    viewer.roles = [viewer_role]
    db.add(viewer)
    db.flush()
    client.post("/api/v1/auth/logout")
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization": db.info["org1"].legal_id,
            "email": viewer.email,
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    upload = client.post(
        "/api/v1/documents", files={"file": ("x.pdf", _invoice_pdf(), "application/pdf")}
    )
    assert upload.status_code == 403
    assert client.get("/api/v1/documents").status_code == 200
