"""Processing pipeline: storage → text/OCR → classification → extraction → validation."""

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.documents import spreadsheet as spreadsheet_module
from backend.app.documents.classification import classify
from backend.app.documents.extraction import (
    StructuredResult,
    extract_from_spreadsheet,
    extract_structured,
)
from backend.app.documents.ingest import IMAGE_EXTENSIONS, SPREADSHEET_EXTENSIONS
from backend.app.documents.jobs import heartbeat
from backend.app.documents.preprocess import PreprocessConfig
from backend.app.documents.profiles import get_profile
from backend.app.documents.storage import DocumentStorage, get_storage, page_image_key
from backend.app.documents.text import extract_image, extract_pdf, get_ocr_engine
from backend.app.documents.validation import ValidationContext, validate
from backend.app.models import (
    Document,
    DocumentExtraction,
    DocumentPage,
    DocumentProcessingJob,
    DocumentValidationResult,
    ExtractedField,
    ExtractedLineItem,
)
from backend.app.services.audit import record

MONEY = Decimal("0.0001")


class ProcessingError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class PipelineResult:
    document_type: str
    engine: str
    pages: int
    fields: int
    lines: int
    issues: int
    blocking_issues: int
    duration_ms: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class Stage1:
    text: str
    engine: str
    engine_version: str
    ocr_languages: str
    pages: list
    sheet: object | None
    warnings: list[str] = field(default_factory=list)


def process_document(
    db: Session,
    *,
    document: Document,
    job: DocumentProcessingJob | None = None,
    storage: DocumentStorage | None = None,
    correlation_id: str | None = None,
) -> PipelineResult:
    storage = storage or get_storage()
    started = time.perf_counter()
    correlation_id = correlation_id or f"processing-{uuid.uuid4()}"
    if job is not None:
        heartbeat(db, job, stage="loading", progress=5)
    try:
        data = storage.read(document.storage_key)
    except Exception as exc:  # noqa: BLE001 - surface storage problems with a stable code
        raise ProcessingError("storage_unavailable", f"stored document unreadable: {exc}") from exc
    if hashlib.sha256(data).hexdigest() != document.sha256:
        raise ProcessingError("integrity_failed", "stored document checksum does not match")

    if job is not None:
        heartbeat(db, job, stage="extracting_text", progress=20)
    stage = _stage1(document, data)
    classification = classify(stage.text or _sheet_text(stage))
    corrected = bool(document.metadata_safe.get("type_corrected"))
    document_type = document.document_type if corrected else classification.document_type
    if document_type == "unknown" and classification.document_type != "unknown":
        document_type = classification.document_type
    if stage.sheet is not None and not corrected:
        document_type = "supplier_price_list"
    profile = _choose_profile(stage.text, document_type)
    if job is not None:
        heartbeat(db, job, stage="classifying", progress=45)
    structured = _structure(stage, profile, document_type)
    _persist_pages(db, document, stage, storage)
    revision = _next_revision(db, document)
    extraction, fields = _persist_extraction(
        db, document, stage, structured, profile, document_type, revision, started
    )

    if job is not None:
        heartbeat(db, job, stage="validating", progress=75)
    header_values = {
        name: value.value for name, value in structured.header.items() if value.value is not None
    }
    line_values = [_line_payload(item) for item in structured.lines]
    header_values = _finalize_header(header_values, line_values)
    context = ValidationContext.load(db, document.organization_id, document.supplier_id)
    issues = validate(
        header_values,
        line_values,
        context,
        document_type=document_type,
        existing_numbers=_existing_numbers(db, document),
    )
    blocking = [issue for issue in issues if issue.severity == "error"]
    for issue in issues:
        db.add(
            DocumentValidationResult(
                organization_id=document.organization_id,
                document_id=document.id,
                extraction_id=extraction.id,
                rule_id=issue.rule_id,
                category=issue.category,
                severity=issue.severity,
                field_name=issue.field_name,
                line_number=issue.line_number,
                actual_value=issue.actual_value,
                expected_value=issue.expected_value,
                message=issue.message,
                resolution_status="open",
                metadata_safe=issue.metadata,
            )
        )
    for name, value in header_values.items():
        if name in fields and value is not None:
            fields[name].normalized_value = value
    extraction.normalized_data = header_values
    _link_supplier(db, document, structured)
    _update_document(
        db, document, stage, structured, document_type, profile, classification, blocking
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    extraction.duration_ms = duration_ms
    extraction.completed_at = datetime.now(UTC)
    record(
        db,
        organization_id=document.organization_id,
        actor_id=None,
        action="document.processed",
        entity_type="document",
        entity_id=document.id,
        correlation_id=correlation_id,
        outcome="success" if not blocking else "validation_failed",
        metadata_safe={
            "document_type": document_type,
            "engine": stage.engine,
            "pages": len(stage.pages),
            "fields": len(structured.header),
            "lines": len(structured.lines),
            "blocking_issues": len(blocking),
            "duration_ms": duration_ms,
        },
    )
    db.flush()
    return PipelineResult(
        document_type=document_type,
        engine=stage.engine,
        pages=len(stage.pages),
        fields=len(structured.header),
        lines=len(structured.lines),
        issues=len(issues),
        blocking_issues=len(blocking),
        duration_ms=duration_ms,
        warnings=[*stage.warnings, *structured.warnings],
    )


def _stage1(document: Document, data: bytes) -> Stage1:
    settings = get_settings()
    preprocess = PreprocessConfig(deskew=True, autocontrast=True)
    if document.extension in SPREADSHEET_EXTENSIONS:
        profile = get_profile("generic")
        if document.extension == ".xlsx":
            sheet = spreadsheet_module.extract_xlsx(data, profile)
        else:
            sheet = spreadsheet_module.extract_csv(data, profile)
        rows_text = []
        for sheet_data in sheet.sheets:
            rows_text.append(" ".join(sheet_data.headers))
            for row in sheet_data.rows:
                rows_text.append(
                    " ".join(str(value) for key, value in row.items() if not key.startswith("_"))
                )
        return Stage1(
            text="\n".join(rows_text),
            engine="spreadsheet",
            engine_version="openpyxl" if document.extension == ".xlsx" else "csv",
            ocr_languages="",
            pages=[],
            sheet=sheet,
            warnings=list(sheet.warnings),
        )
    ocr = get_ocr_engine()
    if document.extension == ".pdf":
        outcome = extract_pdf(
            data,
            ocr=ocr,
            preprocess=preprocess,
            render_dpi=settings.document_ocr_render_dpi,
            max_pages=settings.document_max_pages,
        )
    elif document.extension in IMAGE_EXTENSIONS:
        outcome = extract_image(data, ocr=ocr, preprocess=preprocess)
    else:
        raise ProcessingError("unsupported_document", "unsupported document type for extraction")
    return Stage1(
        text="\n".join(page.text for page in outcome.pages if page.text),
        engine=outcome.engine,
        engine_version=outcome.engine_version,
        ocr_languages=outcome.ocr_languages,
        pages=outcome.pages,
        sheet=None,
        warnings=list(outcome.warnings),
    )


def _sheet_text(stage: Stage1) -> str:
    if stage.sheet is None:
        return stage.text
    headers = []
    for sheet_data in stage.sheet.sheets:
        headers.extend(sheet_data.headers)
    return " ".join([stage.text, *headers])


def _choose_profile(text: str, document_type: str):
    """Pick the profile with the strongest layout markers, then header coverage."""
    from backend.app.documents.extraction import extract_header
    from backend.app.documents.profiles import PROFILES

    lowered = (text or "").lower()
    lines = _pseudo_lines(text)
    best_profile = get_profile("generic")
    best_score = 0.0
    for profile in PROFILES.values():
        if document_type != "unknown" and document_type not in profile.document_types:
            continue
        marker_hits = sum(1 for marker in profile.markers if marker in lowered)
        header_hits = len(extract_header(lines, profile))
        score = float(3 * marker_hits + header_hits)
        if score > best_score:
            best_score = score
            best_profile = profile
    return best_profile


def _pseudo_lines(text: str) -> list:
    from backend.app.documents.extraction import Line

    lines = []
    for index, raw in enumerate(text.splitlines()):
        stripped = raw.strip()
        if stripped:
            lines.append(Line(page=1, y=float(index), cells=[stripped], xs=[0.0], text=stripped))
    return lines


def _structure(stage: Stage1, profile, document_type: str) -> StructuredResult:
    if stage.sheet is not None:
        result = extract_from_spreadsheet(stage.sheet, profile)
        result.text = stage.text
        return result
    return extract_structured(stage.pages, profile, document_type)


def _persist_pages(
    db: Session, document: Document, stage: Stage1, storage: DocumentStorage
) -> None:
    for existing in db.scalars(
        select(DocumentPage).where(DocumentPage.document_id == document.id)
    ).all():
        db.delete(existing)
    db.flush()
    for page in stage.pages:
        image_key = None
        if getattr(page, "image_png", None):
            image_key = page_image_key(document.organization_id, document.id, page.page_number)
            storage.save(image_key, page.image_png)
        text = page.text or ""
        db.add(
            DocumentPage(
                organization_id=document.organization_id,
                document_id=document.id,
                page_number=page.page_number,
                text_source=page.source,
                char_count=len(text),
                text_hash=hashlib.sha256(text.encode()).hexdigest() if text else None,
                text=text[:200_000] or None,
                blocks=[block.as_dict() for block in page.blocks][:4000],
                image_key=image_key,
                ocr_confidence=Decimal(str(page.confidence))
                if page.confidence is not None
                else None,
                width=Decimal(str(page.width)) if page.width else None,
                height=Decimal(str(page.height)) if page.height else None,
            )
        )
    db.flush()


def _next_revision(db: Session, document: Document) -> int:
    current = db.scalar(
        select(DocumentExtraction.revision)
        .where(DocumentExtraction.document_id == document.id)
        .order_by(DocumentExtraction.revision.desc())
        .limit(1)
    )
    return int(current or 0) + 1


def _persist_extraction(
    db: Session,
    document: Document,
    stage: Stage1,
    structured: StructuredResult,
    profile,
    document_type: str,
    revision: int,
    started: float,
) -> tuple[DocumentExtraction, dict[str, ExtractedField]]:
    extraction = DocumentExtraction(
        organization_id=document.organization_id,
        document_id=document.id,
        revision=revision,
        status="succeeded",
        document_type=document_type,
        profile_name=profile.name,
        profile_version=profile.version,
        text_engine=stage.engine,
        engine_version=stage.engine_version or None,
        ocr_languages=stage.ocr_languages or None,
        header_data={
            name: {"raw": value.raw, "value": value.value, "page": value.page}
            for name, value in structured.header.items()
        },
        normalized_data={},
        preprocessing={"decimal_style": profile.decimal_style},
        warnings=structured.warnings,
        confidence=Decimal(str(min(0.99, 0.55 + 0.05 * len(structured.header)))),
        duration_ms=int((time.perf_counter() - started) * 1000),
        completed_at=datetime.now(UTC),
    )
    db.add(extraction)
    db.flush()
    fields: dict[str, ExtractedField] = {}
    for name, value in structured.header.items():
        field = ExtractedField(
            organization_id=document.organization_id,
            document_id=document.id,
            extraction_id=extraction.id,
            field_name=name,
            raw_value=value.raw,
            normalized_value=value.value,
            confidence=Decimal(str(value.confidence)) if value.confidence is not None else None,
            page_number=value.page,
            bbox=value.bbox,
            corrected=False,
        )
        db.add(field)
        fields[name] = field
    for item in structured.lines:
        db.add(
            ExtractedLineItem(
                organization_id=document.organization_id,
                document_id=document.id,
                extraction_id=extraction.id,
                line_number=item.line_number,
                internal_sku=item.values.get("internal_sku"),
                supplier_sku=item.values.get("supplier_sku"),
                description=item.values.get("description"),
                hs_code=item.values.get("hs_code"),
                quantity=_dec(item.values.get("quantity")),
                uom=item.values.get("uom"),
                unit_price=_dec(item.values.get("unit_price")),
                line_amount=_dec(item.values.get("line_amount")),
                country_of_origin=item.values.get("country_of_origin"),
                package_quantity=_dec(item.values.get("package_quantity")),
                gross_weight=_dec(item.values.get("gross_weight")),
                net_weight=_dec(item.values.get("net_weight")),
                dimensions=item.values.get("dimensions"),
                package_type=item.values.get("package_type"),
                raw=item.raw,
                page_number=item.page or None,
                bbox=item.bbox,
                corrected=False,
            )
        )
    db.flush()
    return extraction, fields


def _dec(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _line_payload(item) -> dict[str, object]:
    return {**item.values, "line_number": item.line_number}


def _finalize_header(
    header: dict[str, str | None], lines: list[dict[str, object]]
) -> dict[str, str | None]:
    """Derive deterministic totals when the source document omits them."""
    result = dict(header)
    amounts = [_dec(line.get("line_amount")) for line in lines]
    computed = [amount for amount in amounts if amount is not None]
    subtotal = _dec(result.get("subtotal"))
    if subtotal is None and computed:
        subtotal = sum(computed, Decimal("0")).quantize(MONEY)
        result["subtotal"] = format(subtotal, "f")
    if _dec(result.get("total_amount")) is None and subtotal is not None:
        freight = _dec(result.get("freight_charges")) or Decimal("0")
        insurance = _dec(result.get("insurance_charges")) or Decimal("0")
        discount = _dec(result.get("discount")) or Decimal("0")
        other = _dec(result.get("other_charges")) or Decimal("0")
        result["total_amount"] = format(
            (subtotal + freight + insurance + other - discount).quantize(MONEY), "f"
        )
    if not result.get("currency"):
        for line in lines:
            if line.get("currency_code"):
                result["currency"] = str(line["currency_code"])
                break
    return result


def _existing_numbers(db: Session, document: Document) -> set[str]:
    numbers: set[str] = set()
    rows = db.scalars(
        select(DocumentExtraction).where(
            DocumentExtraction.organization_id == document.organization_id,
            DocumentExtraction.document_id != document.id,
        )
    ).all()
    for row in rows:
        number = (row.normalized_data or {}).get("document_number")
        if number:
            numbers.add(f"{row.document_type}:{number}".upper())
    return numbers


def _link_supplier(db: Session, document: Document, structured: StructuredResult) -> None:
    from backend.app.models import Supplier

    if document.supplier_id is not None:
        return
    name = (
        structured.header.get("supplier_name").value
        if structured.header.get("supplier_name")
        else None
    )
    if not name:
        return
    supplier = db.scalar(
        select(Supplier).where(
            Supplier.organization_id == document.organization_id,
            Supplier.name.ilike(name.strip()),
        )
    )
    if supplier is not None:
        document.supplier_id = supplier.id


def _update_document(
    db: Session,
    document: Document,
    stage: Stage1,
    structured: StructuredResult,
    document_type: str,
    profile,
    classification,
    blocking: list,
) -> None:
    document.document_type = document_type
    document.page_count = len(stage.pages) or max(1, len(structured.lines) and 1 or 0)
    document.text_engine = stage.engine
    document.ocr_engine = "tesseract" if "tesseract" in stage.engine else None
    document.profile_name = profile.name
    document.profile_version = profile.version
    document.classification_confidence = Decimal(str(classification.confidence))
    document.processed_at = datetime.now(UTC)
    document.metadata_safe = {
        **document.metadata_safe,
        "classification_signals": classification.signals,
        "classification_alternatives": classification.alternatives,
        "warnings": structured.warnings[:20],
    }
    target = "ready_for_review" if not blocking else "validation_failed"
    if document.status in {"uploaded", "queued", "processing", "failed", "extracted"}:
        document.status = target
    elif document.status in {"validation_failed", "ready_for_review", "approved", "rejected"}:
        document.status = target
    db.flush()
