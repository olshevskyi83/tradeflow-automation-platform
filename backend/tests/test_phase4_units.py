"""Unit tests for ingestion, normalization, classification, extraction and validation."""

import io
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PIL import Image
from reportlab.pdfgen import canvas

from backend.app.documents.classification import classify
from backend.app.documents.extraction import build_lines, extract_header, extract_line_items
from backend.app.documents.ingest import IngestError, sanitize_filename, validate_upload
from backend.app.documents.normalization import (
    NormalizationError,
    normalize_currency,
    normalize_date,
    normalize_decimal,
    normalize_hs_code,
    normalize_sku,
    normalize_uom,
)
from backend.app.documents.profiles import PROFILES, get_profile, profile_catalog
from backend.app.documents.state import TransitionError, can_transition, transition
from backend.app.documents.storage import StorageError, document_key, validate_key
from backend.app.documents.text import PageText, TextBlock


def _pdf_bytes(lines: list[str]) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    y = 800
    for line in lines:
        pdf.drawString(40, y, line)
        y -= 16
    pdf.save()
    return buffer.getvalue()


def test_decimal_normalization_handles_both_conventions() -> None:
    assert normalize_decimal("1.234,56") == Decimal("1234.5600")
    assert normalize_decimal("1,234.56") == Decimal("1234.5600")
    assert normalize_decimal("755,00") == Decimal("755.0000")
    assert normalize_decimal("3.833,50") == Decimal("3833.5000")
    assert normalize_decimal("12.5") == Decimal("12.5000")
    assert normalize_decimal("(1,200.00)") == Decimal("-1200.0000")
    assert normalize_decimal("") is None
    with pytest.raises(NormalizationError):
        normalize_decimal("not-a-number")


def test_date_currency_and_identifier_normalization() -> None:
    assert normalize_date("2026-03-02") == date(2026, 3, 2)
    assert normalize_date("02/03/2026") == date(2026, 3, 2)
    assert normalize_date("2 Mar 2026") == date(2026, 3, 2)
    with pytest.raises(NormalizationError):
        normalize_date("31/31/2026")
    assert normalize_currency("US$") == "USD"
    assert normalize_currency("HK$") == "HKD"
    assert normalize_currency("rmb") == "CNY"
    assert normalize_currency("usd") == "USD"
    assert normalize_hs_code("8504.40.10") == "85044010"
    assert normalize_sku(" sz-1001 ") == "SZ-1001"
    assert normalize_uom("pcs") == "EA"
    assert normalize_uom("KGS") == "KG"


def test_classification_separates_reference_document_types() -> None:
    assert classify("COMMERCIAL INVOICE\nInvoice No: A-1\nTotal 100").document_type == (
        "commercial_invoice"
    )
    assert classify("PACKING LIST\nGross weight 12\nNet weight 10").document_type == "packing_list"
    assert classify("QUOTATION\nValid until 2026-04-01").document_type == "supplier_quotation"
    assert classify("PURCHASE ORDER\nPO Number 55").document_type == "purchase_order"
    assert classify("RECHNUNG\nRechnungsnummer 7").document_type == "commercial_invoice"
    unknown = classify("Some unrelated memo about office supplies")
    assert unknown.document_type == "unknown" and unknown.confidence == 0.0


def test_parser_profiles_expose_three_distinct_layouts() -> None:
    catalog = profile_catalog()
    assert {entry["name"] for entry in catalog} >= {
        "generic",
        "shenzhen-electronics",
        "hongkong-trading",
        "european-textile",
    }
    assert get_profile("european-textile").decimal_style == "european"
    assert get_profile("missing-profile").name == "generic"
    assert all(profile.version for profile in PROFILES.values())


def test_ingestion_rejects_unsafe_or_malformed_uploads() -> None:
    with pytest.raises(IngestError) as unsupported:
        validate_upload("legacy.docx", "application/msword", b"PK\x03\x04fake")
    assert unsupported.value.code == "unsupported_extension"
    with pytest.raises(IngestError) as empty:
        validate_upload("empty.pdf", "application/pdf", b"")
    assert empty.value.code == "empty_document"
    with pytest.raises(IngestError) as mismatch:
        validate_upload("report.pdf", "application/pdf", b"\x89PNG\r\n\x1a\nnotapdf")
    assert mismatch.value.code == "signature_mismatch"
    with pytest.raises(IngestError) as malformed:
        validate_upload("broken.pdf", "application/pdf", b"%PDF-1.7\n1 0 obj\nbroken")
    assert malformed.value.code == "malformed_document"
    with pytest.raises(IngestError) as workbook:
        validate_upload("broken.xlsx", "application/zip", b"PK\x03\x04 not a workbook")
    assert workbook.value.code == "malformed_document"
    with pytest.raises(IngestError) as declared:
        validate_upload("photo.pdf", "image/png", _pdf_bytes(["hello"]))
    assert declared.value.code == "mime_mismatch"


def test_ingestion_accepts_supported_documents_and_sanitizes_names() -> None:
    pdf = _pdf_bytes(["COMMERCIAL INVOICE", "Invoice No: A-1"])
    validated = validate_upload("../../etc/pass wd.pdf", "application/pdf", pdf)
    assert validated.extension == ".pdf" and validated.page_count == 1
    assert "/" not in validated.filename and " " not in validated.filename
    assert validated.sha256 == __import__("hashlib").sha256(pdf).hexdigest()
    assert sanitize_filename("invoice.pdf", ".pdf") == "invoice.pdf"
    csv = b"Item No.,Description,Qty,Unit Price\nSZ-1,Widget,10,3.25\n"
    assert validate_upload("prices.csv", "text/csv", csv).extension == ".csv"
    image = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(image, format="PNG")
    assert validate_upload("scan.png", "image/png", image.getvalue()).page_count == 1


def test_storage_keys_block_traversal_and_scope_by_organization(tmp_path) -> None:
    from backend.app.documents.storage import LocalStorage

    storage = LocalStorage(tmp_path)
    organization = uuid.uuid4()
    key = document_key(organization, uuid.uuid4(), ".pdf")
    assert key.startswith(f"documents/{organization}/")
    storage.save(key, b"payload")
    assert storage.read(key) == b"payload"
    assert storage.exists(key)
    storage.delete(key)
    assert not storage.exists(key)
    for bad in ("../etc/passwd", "/absolute/path", "documents/../../x", "documents\\x"):
        with pytest.raises(StorageError):
            validate_key(bad)


def test_line_extraction_reads_header_and_rows_from_layout() -> None:
    blocks = []
    rows = [
        ("Invoice No:", 40, 700),
        ("SZ-INV-1", 140, 700),
        ("Currency:", 300, 700),
        ("USD", 380, 700),
        ("#", 40, 600),
        ("Item No.", 70, 600),
        ("Description", 140, 600),
        ("Qty", 420, 600),
        ("Unit Price", 470, 600),
        ("Amount", 560, 600),
        ("1", 40, 620),
        ("SZ-1001", 70, 620),
        ("Widget", 140, 620),
        ("10", 420, 620),
        ("3.25", 470, 620),
        ("32.50", 560, 620),
    ]
    for index, (text, x, y) in enumerate(rows):
        blocks.append(
            TextBlock(text=text, page=1, x=float(x), y=float(y), width=len(text) * 4.0, height=8.0)
        )
        del index
    page = PageText(page_number=1, text="", source="native", blocks=blocks, width=595, height=842)
    lines = build_lines([page])
    header = extract_header(lines, get_profile("shenzhen-electronics"))
    assert header["document_number"].value == "SZ-INV-1"
    assert header["currency"].value == "USD"
    items = extract_line_items(lines, get_profile("shenzhen-electronics"), "commercial_invoice")
    assert len(items) == 1
    assert items[0].values["supplier_sku"] == "SZ-1001"
    assert items[0].values["quantity"] == "10.0000"
    assert items[0].values["line_amount"] == "32.5000"


def test_state_machine_blocks_invalid_transitions() -> None:
    assert can_transition("uploaded", "queued")
    assert can_transition("processing", "extracted")
    assert not can_transition("approved", "approved")
    document = SimpleNamespace(status="uploaded")
    transition(document, "queued")
    assert document.status == "queued"
    with pytest.raises(TransitionError):
        transition(document, "approved")
