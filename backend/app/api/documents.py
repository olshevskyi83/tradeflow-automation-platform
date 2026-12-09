"""Organization-scoped document processing, review and generation API."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.app.api.common import Page, scoped
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.documents.generation import (
    GenerationError,
    create_invoice,
    create_packing_list,
    export_document,
    invoice_json,
    packing_list_json,
)
from backend.app.documents.ingest import IngestError, validate_upload
from backend.app.documents.jobs import enqueue, requeue_document
from backend.app.documents.pipeline import ProcessingError, process_document
from backend.app.documents.profiles import profile_catalog
from backend.app.documents.state import REVIEWABLE, can_transition
from backend.app.documents.storage import StorageError, document_key, get_storage
from backend.app.documents.text import get_ocr_engine
from backend.app.models import (
    CommercialInvoice,
    Document,
    DocumentExtraction,
    DocumentPage,
    DocumentProcessingJob,
    DocumentReview,
    DocumentValidationResult,
    ExtractedField,
    ExtractedLineItem,
    PackingList,
    Supplier,
    User,
)
from backend.app.security.auth import require
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1", tags=["documents"])

Reader = Annotated[User, Depends(require("document.read"))]
Ingestor = Annotated[User, Depends(require("document.ingest"))]
Reviewer = Annotated[User, Depends(require("document.review"))]
Generator = Annotated[User, Depends(require("document.generate"))]


def _correlation(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unknown")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {message}")


def page_view(page: DocumentPage) -> dict:
    return {
        "page_number": page.page_number,
        "text_source": page.text_source,
        "char_count": page.char_count,
        "ocr_confidence": float(page.ocr_confidence) if page.ocr_confidence is not None else None,
        "image_available": page.image_key is not None,
        "width": float(page.width) if page.width else None,
        "height": float(page.height) if page.height else None,
    }


def field_view(field: ExtractedField) -> dict:
    return {
        "id": field.id,
        "field_name": field.field_name,
        "raw_value": field.raw_value,
        "normalized_value": field.normalized_value,
        "confidence": float(field.confidence) if field.confidence is not None else None,
        "page_number": field.page_number,
        "corrected": field.corrected,
        "corrected_at": field.corrected_at,
    }


def line_view(line: ExtractedLineItem) -> dict:
    def number(value: Decimal | None) -> float | None:
        return float(value) if value is not None else None

    return {
        "id": line.id,
        "line_number": line.line_number,
        "internal_sku": line.internal_sku,
        "supplier_sku": line.supplier_sku,
        "description": line.description,
        "hs_code": line.hs_code,
        "quantity": number(line.quantity),
        "uom": line.uom,
        "unit_price": number(line.unit_price),
        "line_amount": number(line.line_amount),
        "country_of_origin": line.country_of_origin,
        "package_quantity": number(line.package_quantity),
        "gross_weight": number(line.gross_weight),
        "net_weight": number(line.net_weight),
        "dimensions": line.dimensions,
        "corrected": line.corrected,
        "page_number": line.page_number,
    }


def issue_view(issue: DocumentValidationResult) -> dict:
    return {
        "id": issue.id,
        "rule_id": issue.rule_id,
        "category": issue.category,
        "severity": issue.severity,
        "field_name": issue.field_name,
        "line_number": issue.line_number,
        "actual_value": issue.actual_value,
        "expected_value": issue.expected_value,
        "message": issue.message,
        "resolution_status": issue.resolution_status,
    }


def job_view(job: DocumentProcessingJob) -> dict:
    return {
        "id": job.id,
        "document_id": job.document_id,
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "metrics": job.metrics,
    }


def _invoice_summary(invoice: CommercialInvoice) -> dict:
    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "issue_date": invoice.issue_date,
        "currency": invoice.currency_code,
        "total": float(invoice.total_amount),
        "status": invoice.status,
        "generated_at": invoice.generated_at,
        "download_path": f"/api/v1/invoices/{invoice.id}/file",
        "export_path": f"/api/v1/invoices/{invoice.id}/export",
    }


def _packing_summary(packing: PackingList) -> dict:
    return {
        "id": packing.id,
        "packing_list_number": packing.packing_list_number,
        "issue_date": packing.issue_date,
        "total_packages": float(packing.total_packages),
        "total_gross_weight": float(packing.total_gross_weight),
        "total_net_weight": float(packing.total_net_weight),
        "status": packing.status,
        "generated_at": packing.generated_at,
        "download_path": f"/api/v1/packing-lists/{packing.id}/file",
        "export_path": f"/api/v1/packing-lists/{packing.id}/export",
    }


def document_view(document: Document, *, detail: bool = False) -> dict:
    payload = {
        "id": document.id,
        "filename": document.filename,
        "content_type": document.content_type,
        "extension": document.extension,
        "size_bytes": document.size_bytes,
        "sha256": document.sha256,
        "document_type": document.document_type,
        "status": document.status,
        "page_count": document.page_count,
        "supplier_id": document.supplier_id,
        "text_engine": document.text_engine,
        "ocr_engine": document.ocr_engine,
        "profile_name": document.profile_name,
        "profile_version": document.profile_version,
        "classification_confidence": (
            float(document.classification_confidence)
            if document.classification_confidence is not None
            else None
        ),
        "duplicate_of_id": document.duplicate_of_id,
        "created_at": document.created_at,
        "processed_at": document.processed_at,
        "approved_at": document.approved_at,
        "rejected_at": document.rejected_at,
        "warnings": document.metadata_safe.get("warnings", []),
    }
    if not detail:
        return payload
    extraction = document.extractions[-1] if document.extractions else None
    payload["pages"] = [page_view(page) for page in document.pages]
    payload["extraction"] = (
        {
            "id": extraction.id,
            "revision": extraction.revision,
            "status": extraction.status,
            "text_engine": extraction.text_engine,
            "engine_version": extraction.engine_version,
            "ocr_languages": extraction.ocr_languages,
            "profile_name": extraction.profile_name,
            "profile_version": extraction.profile_version,
            "duration_ms": extraction.duration_ms,
            "completed_at": extraction.completed_at,
            "warnings": extraction.warnings,
            "header": extraction.normalized_data,
        }
        if extraction
        else None
    )
    payload["fields"] = (
        [field_view(field) for field in sorted(extraction.fields, key=lambda item: item.field_name)]
        if extraction
        else []
    )
    payload["lines"] = [line_view(line) for line in extraction.line_items] if extraction else []
    payload["issues"] = (
        [
            issue_view(issue)
            for issue in sorted(
                extraction.validation_results,
                key=lambda item: (item.severity != "error", item.rule_id, item.line_number or 0),
            )
        ]
        if extraction
        else []
    )
    payload["jobs"] = [
        job_view(job) for job in sorted(document.jobs, key=lambda item: item.created_at)[-5:]
    ]
    payload["reviews"] = [
        {
            "id": review.id,
            "decision": review.decision,
            "comments": review.comments,
            "override_used": review.override_used,
            "override_justification": review.override_justification,
            "decided_at": review.decided_at,
            "reviewer_id": review.reviewer_id,
        }
        for review in sorted(document.reviews, key=lambda item: item.decided_at)
    ]
    return payload


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise _error(413, "file_too_large", f"file exceeds the {limit} byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _document_query():
    return (
        select(Document)
        .options(
            selectinload(Document.pages),
            selectinload(Document.extractions).selectinload(DocumentExtraction.fields),
            selectinload(Document.extractions).selectinload(DocumentExtraction.line_items),
            selectinload(Document.extractions).selectinload(DocumentExtraction.validation_results),
            selectinload(Document.jobs),
            selectinload(Document.reviews),
        )
        .execution_options(populate_existing=True)
    )


@router.post("/documents", status_code=201, response_model=None)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File()],
    user: Ingestor,
    db: Annotated[Session, Depends(get_db)],
    supplier_id: Annotated[uuid.UUID | None, Form()] = None,
    document_type: Annotated[str | None, Form()] = None,
    auto_process: Annotated[bool, Form()] = True,
) -> dict | JSONResponse:
    settings = get_settings()
    storage = get_storage()
    correlation = _correlation(request)
    try:
        data = await _read_limited(file, settings.document_max_bytes)
    except HTTPException:
        record(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            action="document.upload_rejected",
            entity_type="document",
            entity_id=None,
            correlation_id=correlation,
            outcome="failure",
            metadata_safe={"reason": "file_too_large"},
        )
        db.commit()
        raise
    try:
        upload = validate_upload(file.filename or "document", file.content_type, data)
    except IngestError as exc:
        record(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            action="document.upload_rejected",
            entity_type="document",
            entity_id=None,
            correlation_id=correlation,
            outcome="failure",
            metadata_safe={"code": exc.code},
        )
        db.commit()
        raise _error(exc.status_code, exc.code, exc.message) from exc
    if supplier_id is not None:
        scoped(db, Supplier, user.organization_id, supplier_id)
    duplicate = db.scalar(
        select(Document).where(
            Document.organization_id == user.organization_id, Document.sha256 == upload.sha256
        )
    )
    if duplicate is not None:
        record(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            action="document.duplicate_detected",
            entity_type="document",
            entity_id=duplicate.id,
            correlation_id=correlation,
            outcome="duplicate",
            metadata_safe={"sha256": upload.sha256, "filename": upload.filename},
        )
        db.commit()
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "duplicate_document",
                    "message": "a document with the same checksum already exists",
                    "document_id": str(duplicate.id),
                    "correlation_id": correlation,
                }
            },
        )
    document = Document(
        organization_id=user.organization_id,
        supplier_id=supplier_id,
        uploaded_by_id=user.id,
        filename=upload.filename,
        content_type=upload.content_type,
        extension=upload.extension,
        size_bytes=upload.size_bytes,
        sha256=upload.sha256,
        storage_key="pending",
        source="upload",
        document_type=document_type if document_type in _allowed_types() else "unknown",
        status="uploaded",
        page_count=upload.page_count,
        metadata_safe={"type_corrected": bool(document_type)},
    )
    db.add(document)
    db.flush()
    key = document_key(user.organization_id, document.id, upload.extension)
    storage.save(key, data)
    document.storage_key = key
    job = enqueue(db, document=document, requested_by_id=user.id) if auto_process else None
    if job is not None:
        document.status = "queued"
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.uploaded",
        entity_type="document",
        entity_id=document.id,
        correlation_id=correlation,
        metadata_safe={
            "filename": upload.filename,
            "size_bytes": upload.size_bytes,
            "sha256": upload.sha256,
            "pages": upload.page_count,
            "job_queued": job is not None,
        },
    )
    db.commit()
    db.refresh(document)
    return {
        "document": document_view(document),
        "job": job_view(job) if job is not None else None,
    }


def _allowed_types() -> tuple[str, ...]:
    return (
        "commercial_invoice",
        "proforma_invoice",
        "packing_list",
        "purchase_order",
        "supplier_quotation",
        "supplier_price_list",
        "bill_of_lading",
        "air_waybill",
        "unknown",
    )


@router.get("/documents")
def list_documents(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    page: Annotated[Page, Depends()],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    document_type: str | None = None,
    supplier_id: uuid.UUID | None = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    stmt = select(Document).where(Document.organization_id == user.organization_id)
    if status_filter:
        stmt = stmt.where(Document.status == status_filter)
    if document_type:
        stmt = stmt.where(Document.document_type == document_type)
    if supplier_id:
        stmt = stmt.where(Document.supplier_id == supplier_id)
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(Document.filename.ilike(pattern), Document.document_type.ilike(pattern))
        )
    if date_from:
        stmt = stmt.where(func.date(Document.created_at) >= date_from)
    if date_to:
        stmt = stmt.where(func.date(Document.created_at) <= date_to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Document.created_at.desc()).offset(page.offset).limit(page.limit)
    ).all()
    return {
        "items": [document_view(document) for document in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/documents/summary")
def documents_summary(db: Annotated[Session, Depends(get_db)], user: Reader) -> dict:
    """Authoritative, permission-scoped aggregation without a client-side cap."""
    status_rows = db.execute(
        select(Document.status, func.count())
        .where(Document.organization_id == user.organization_id)
        .group_by(Document.status)
    ).all()
    type_rows = db.execute(
        select(Document.document_type, func.count())
        .where(Document.organization_id == user.organization_id)
        .group_by(Document.document_type)
    ).all()
    open_errors = (
        db.scalar(
            select(func.count())
            .select_from(DocumentValidationResult)
            .join(Document, Document.id == DocumentValidationResult.document_id)
            .where(
                Document.organization_id == user.organization_id,
                DocumentValidationResult.severity == "error",
                DocumentValidationResult.resolution_status == "open",
            )
        )
        or 0
    )
    queued = (
        db.scalar(
            select(func.count())
            .select_from(DocumentProcessingJob)
            .where(
                DocumentProcessingJob.organization_id == user.organization_id,
                DocumentProcessingJob.status.in_(("queued", "running")),
            )
        )
        or 0
    )
    return {
        "by_status": {status: count for status, count in status_rows},
        "by_type": {document_type: count for document_type, count in type_rows},
        "total": sum(count for _, count in status_rows),
        "open_blocking_issues": int(open_errors),
        "active_jobs": int(queued),
    }


@router.get("/documents/jobs")
def list_jobs(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    page: Annotated[Page, Depends()],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> dict:
    stmt = select(DocumentProcessingJob).where(
        DocumentProcessingJob.organization_id == user.organization_id
    )
    if status_filter:
        stmt = stmt.where(DocumentProcessingJob.status == status_filter)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DocumentProcessingJob.created_at.desc()).offset(page.offset).limit(page.limit)
    ).all()
    return {
        "items": [job_view(job) for job in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/documents/parser-profiles")
def parser_profiles(user: Reader) -> dict:
    return {"profiles": profile_catalog()}


@router.get("/documents/ocr-environment")
def ocr_environment(user: Reader) -> dict:
    settings = get_settings()
    return {
        "configured_engine": settings.document_ocr_engine,
        "environment": get_ocr_engine().environment(),
        "render_dpi": settings.document_ocr_render_dpi,
        "max_pages": settings.document_max_pages,
        "max_bytes": settings.document_max_bytes,
    }


def _load_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    document = db.scalar(
        _document_query().where(
            Document.id == document_id, Document.organization_id == user.organization_id
        )
    )
    if document is None:
        raise _error(404, "not_found", "document not found")
    return document


@router.get("/documents/{document_id}")
def get_document(
    document_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user: Reader
) -> dict:
    return document_view(_load_document(db, user, document_id), detail=True)


@router.get("/documents/{document_id}/file")
def download_document(
    document_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> Response:
    document = _load_document(db, user, document_id)
    try:
        payload = get_storage().read(document.storage_key)
    except StorageError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.downloaded",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={"filename": document.filename},
    )
    db.commit()
    return Response(
        content=payload,
        media_type=document.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{document.filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/documents/{document_id}/pages/{page_number}/image")
def page_image(
    document_id: uuid.UUID, page_number: int, db: Annotated[Session, Depends(get_db)], user: Reader
) -> Response:
    document = _load_document(db, user, document_id)
    page = next((item for item in document.pages if item.page_number == page_number), None)
    if page is None or page.image_key is None:
        raise _error(404, "image_not_available", "no rendered image is stored for this page")
    try:
        payload = get_storage().read(page.image_key)
    except StorageError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    return Response(
        content=payload,
        media_type="image/png",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )


@router.post("/documents/{document_id}/process")
def process_now(
    document_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Ingestor,
    run_inline: Annotated[bool, Query()] = False,
) -> dict:
    """Queue a durable job (default) or run the pipeline inline for operator feedback."""
    document = _load_document(db, user, document_id)
    if document.status not in {
        "uploaded",
        "failed",
        "extracted",
        "validation_failed",
        "ready_for_review",
        "approved",
        "rejected",
        "queued",
    }:
        raise _error(
            409, "invalid_transition", f"cannot process a document in status {document.status}"
        )
    requeue_document(db, document.id)
    job = enqueue(db, document=document, requested_by_id=user.id, reason="reprocess")
    document.status = "queued"
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.reprocessing_requested",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={"job_id": str(job.id), "inline": run_inline},
    )
    db.commit()
    if not run_inline:
        return {"job": job_view(job), "document": document_view(document)}
    try:
        result = process_document(db, document=document, job=job)
        from backend.app.documents.jobs import complete

        complete(db, job, metrics={"duration_ms": result.duration_ms, "inline": True})
        db.commit()
    except ProcessingError as exc:
        from backend.app.documents.jobs import fail

        fail(db, job, code=exc.code, message=exc.message, retryable=exc.retryable)
        document.status = "failed"
        db.commit()
        raise _error(422, exc.code, exc.message) from exc
    db.refresh(document)
    return {
        "job": job_view(job),
        "document": document_view(_load_document(db, user, document_id), detail=True),
    }


class ClassificationUpdate(BaseModel):
    document_type: str = Field(min_length=3, max_length=40)
    reason: str | None = Field(default=None, max_length=500)


@router.patch("/documents/{document_id}/classification")
def correct_classification(
    document_id: uuid.UUID,
    payload: ClassificationUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Ingestor,
) -> dict:
    if payload.document_type not in _allowed_types():
        raise _error(422, "invalid_document_type", "unsupported document type")
    document = _load_document(db, user, document_id)
    previous = document.document_type
    document.document_type = payload.document_type
    document.metadata_safe = {
        **document.metadata_safe,
        "type_corrected": True,
        "classification_history": [
            *document.metadata_safe.get("classification_history", [])[-9:],
            {
                "from": previous,
                "to": payload.document_type,
                "by": str(user.id),
                "at": datetime.now(UTC).isoformat(),
                "reason": payload.reason,
            },
        ],
    }
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.classification_corrected",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={"from": previous, "to": payload.document_type},
    )
    db.commit()
    return document_view(_load_document(db, user, document_id), detail=True)


class FieldUpdate(BaseModel):
    normalized_value: str | None = Field(default=None, max_length=500)
    reason: str | None = Field(default=None, max_length=500)


@router.patch("/documents/{document_id}/fields/{field_name}")
def correct_field(
    document_id: uuid.UUID,
    field_name: str,
    payload: FieldUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Ingestor,
) -> dict:
    document = _load_document(db, user, document_id)
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    field = next((item for item in extraction.fields if item.field_name == field_name), None)
    if field is None:
        raise _error(404, "not_found", "field not found in the current revision")
    previous = field.normalized_value
    field.normalized_value = payload.normalized_value
    field.corrected = True
    field.corrected_by_id = user.id
    field.corrected_at = datetime.now(UTC)
    normalized = {**extraction.normalized_data, field_name: payload.normalized_value}
    extraction.normalized_data = normalized
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.field_corrected",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={
            "field_name": field_name,
            "previous": previous,
            "value": payload.normalized_value,
            "reason": payload.reason,
        },
    )
    db.commit()
    return document_view(_load_document(db, user, document_id), detail=True)


class LineUpdate(BaseModel):
    internal_sku: str | None = None
    supplier_sku: str | None = None
    description: str | None = None
    hs_code: str | None = None
    uom: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    line_amount: str | None = None
    package_quantity: str | None = None
    gross_weight: str | None = None
    net_weight: str | None = None
    dimensions: str | None = None
    reason: str | None = Field(default=None, max_length=500)


LINE_DECIMALS = (
    "quantity",
    "unit_price",
    "line_amount",
    "package_quantity",
    "gross_weight",
    "net_weight",
)


@router.patch("/documents/{document_id}/lines/{line_id}")
def correct_line(
    document_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: LineUpdate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Ingestor,
) -> dict:
    document = _load_document(db, user, document_id)
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    line = next((item for item in extraction.line_items if item.id == line_id), None)
    if line is None:
        raise _error(404, "not_found", "line item not found in the current revision")
    changes: dict[str, str | None] = {}
    for name in LINE_DECIMALS:
        raw = getattr(payload, name)
        if raw is None:
            continue
        try:
            value = Decimal(raw.replace(",", "").strip())
        except (InvalidOperation, AttributeError) as exc:
            raise _error(422, "invalid_decimal", f"{name} must be a decimal value") from exc
        setattr(line, name, value.quantize(Decimal("0.0001")))
        changes[name] = raw
    for name in ("internal_sku", "supplier_sku", "description", "hs_code", "uom", "dimensions"):
        value = getattr(payload, name)
        if value is not None:
            setattr(line, name, value.strip() or None)
            changes[name] = value
    line.corrected = True
    line.corrected_by_id = user.id
    line.corrected_at = datetime.now(UTC)
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.line_corrected",
        entity_type="extracted_line_item",
        entity_id=line.id,
        correlation_id=_correlation(request),
        metadata_safe={
            "line_number": line.line_number,
            "changes": changes,
            "reason": payload.reason,
        },
    )
    db.commit()
    return document_view(_load_document(db, user, document_id), detail=True)


@router.post("/documents/{document_id}/validate")
def revalidate(
    document_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Ingestor,
) -> dict:
    from backend.app.documents.validation import ValidationContext, validate

    document = _load_document(db, user, document_id)
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    header = dict(extraction.normalized_data or {})
    lines = [
        {
            "line_number": line.line_number,
            "internal_sku": line.internal_sku,
            "supplier_sku": line.supplier_sku,
            "description": line.description,
            "hs_code": line.hs_code,
            "quantity": line.quantity,
            "uom": line.uom,
            "unit_price": line.unit_price,
            "line_amount": line.line_amount,
            "package_quantity": line.package_quantity,
            "gross_weight": line.gross_weight,
            "net_weight": line.net_weight,
        }
        for line in extraction.line_items
    ]
    for existing in list(extraction.validation_results):
        db.delete(existing)
    db.flush()
    context = ValidationContext.load(db, document.organization_id, document.supplier_id)
    issues = validate(
        {name: value for name, value in header.items() if isinstance(value, str)},
        lines,
        context,
        document_type=document.document_type,
    )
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
    blocking = [issue for issue in issues if issue.severity == "error"]
    document.status = "validation_failed" if blocking else "ready_for_review"
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.validated",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={"issues": len(issues), "blocking": len(blocking)},
    )
    db.commit()
    return document_view(_load_document(db, user, document_id), detail=True)


class ReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comments: str | None = Field(default=None, max_length=2000)
    override_justification: str | None = Field(default=None, max_length=1000)


@router.post("/documents/{document_id}/review")
def review_document(
    document_id: uuid.UUID,
    payload: ReviewRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reviewer,
) -> dict:
    document = _load_document(db, user, document_id)
    if document.status not in REVIEWABLE:
        raise _error(
            409, "invalid_transition", f"document status {document.status} is not reviewable"
        )
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    blocking = [
        issue
        for issue in extraction.validation_results
        if issue.severity == "error" and issue.resolution_status == "open"
    ]
    override_used = False
    if payload.decision == "approve" and blocking:
        if not payload.override_justification or len(payload.override_justification.strip()) < 10:
            raise _error(
                409,
                "blocking_validation_issues",
                f"{len(blocking)} blocking validation issues require a justification to override",
            )
        override_used = True
    target = "approved" if payload.decision == "approve" else "rejected"
    if not can_transition(document.status, target):
        raise _error(409, "invalid_transition", f"cannot move {document.status} to {target}")
    document.status = target
    if payload.decision == "approve":
        document.approved_at = datetime.now(UTC)
    else:
        document.rejected_at = datetime.now(UTC)
    db.add(
        DocumentReview(
            organization_id=document.organization_id,
            document_id=document.id,
            extraction_id=extraction.id,
            reviewer_id=user.id,
            decision=payload.decision,
            comments=payload.comments,
            override_used=override_used,
            override_justification=payload.override_justification,
            decided_at=datetime.now(UTC),
        )
    )
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="document.approved" if payload.decision == "approve" else "document.rejected",
        entity_type="document",
        entity_id=document.id,
        correlation_id=_correlation(request),
        metadata_safe={
            "decision": payload.decision,
            "blocking_issues": len(blocking),
            "override_used": override_used,
        },
    )
    db.commit()
    return document_view(_load_document(db, user, document_id), detail=True)


class InvoiceRequest(BaseModel):
    issue_date: date | None = None
    invoice_number: str | None = Field(default=None, max_length=60)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    supplier_name: str | None = Field(default=None, max_length=200)
    supplier_address: str | None = Field(default=None, max_length=500)
    buyer_name: str | None = Field(default=None, max_length=200)
    buyer_address: str | None = Field(default=None, max_length=500)
    incoterms: str | None = Field(default=None, max_length=20)
    payment_terms: str | None = Field(default=None, max_length=120)
    country_of_origin: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    destination: str | None = Field(default=None, max_length=120)
    freight_charges: str | None = None
    insurance_charges: str | None = None
    discount: str | None = None
    other_charges: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


class PackingListRequest(BaseModel):
    issue_date: date | None = None
    packing_list_number: str | None = Field(default=None, max_length=60)
    invoice_id: uuid.UUID | None = None
    supplier_name: str | None = Field(default=None, max_length=200)
    supplier_address: str | None = Field(default=None, max_length=500)
    buyer_name: str | None = Field(default=None, max_length=200)
    buyer_address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)


def _overrides(payload: BaseModel) -> dict[str, str]:
    data = payload.model_dump(exclude_none=True)
    return {
        key: value.isoformat() if isinstance(value, date) else str(value)
        for key, value in data.items()
        if key != "invoice_id"
    }


def _approved_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    document = _load_document(db, user, document_id)
    if document.status != "approved":
        raise _error(409, "not_approved", "only approved documents can generate trade documents")
    return document


@router.post("/documents/{document_id}/invoices", status_code=201)
def generate_invoice(
    document_id: uuid.UUID,
    payload: InvoiceRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Generator,
) -> dict:
    document = _approved_document(db, user, document_id)
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    try:
        invoice = create_invoice(
            db,
            document=document,
            extraction=extraction,
            lines=list(extraction.line_items),
            actor_id=user.id,
            storage=get_storage(),
            overrides=_overrides(payload),
            correlation_id=_correlation(request),
        )
    except GenerationError as exc:
        db.rollback()
        raise _error(exc.status_code, exc.code, exc.message) from exc
    db.commit()
    return {"invoice": _invoice_summary(invoice), "data": invoice_json(invoice)}


@router.post("/documents/{document_id}/packing-lists", status_code=201)
def generate_packing_list(
    document_id: uuid.UUID,
    payload: PackingListRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Generator,
) -> dict:
    document = _approved_document(db, user, document_id)
    extraction = document.extractions[-1] if document.extractions else None
    if extraction is None:
        raise _error(409, "no_extraction", "document has no extraction revision")
    invoice = None
    if payload.invoice_id is not None:
        invoice = db.scalar(
            select(CommercialInvoice).where(
                CommercialInvoice.id == payload.invoice_id,
                CommercialInvoice.organization_id == user.organization_id,
            )
        )
        if invoice is None:
            raise _error(404, "not_found", "invoice not found")
    try:
        packing = create_packing_list(
            db,
            document=document,
            extraction=extraction,
            lines=list(extraction.line_items),
            actor_id=user.id,
            storage=get_storage(),
            invoice=invoice,
            overrides=_overrides(payload),
            correlation_id=_correlation(request),
        )
    except GenerationError as exc:
        db.rollback()
        raise _error(exc.status_code, exc.code, exc.message) from exc
    db.commit()
    return {"packing_list": _packing_summary(packing), "data": packing_list_json(packing)}


@router.get("/documents/{document_id}/generated")
def list_generated(
    document_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user: Reader
) -> dict:
    document = _load_document(db, user, document_id)
    invoices = db.scalars(
        select(CommercialInvoice)
        .options(selectinload(CommercialInvoice.lines))
        .where(
            CommercialInvoice.organization_id == user.organization_id,
            CommercialInvoice.document_id == document.id,
        )
        .order_by(CommercialInvoice.generated_at.desc())
    ).all()
    packings = db.scalars(
        select(PackingList)
        .options(selectinload(PackingList.items))
        .where(
            PackingList.organization_id == user.organization_id,
            PackingList.document_id == document.id,
        )
        .order_by(PackingList.generated_at.desc())
    ).all()
    return {
        "invoices": [_invoice_summary(invoice) for invoice in invoices],
        "packing_lists": [_packing_summary(packing) for packing in packings],
    }


@router.get("/invoices")
def list_invoices(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    page: Annotated[Page, Depends()],
    currency: str | None = None,
) -> dict:
    stmt = select(CommercialInvoice).where(
        CommercialInvoice.organization_id == user.organization_id
    )
    if currency:
        stmt = stmt.where(CommercialInvoice.currency_code == currency)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(CommercialInvoice.generated_at.desc()).offset(page.offset).limit(page.limit)
    ).all()
    return {
        "items": [_invoice_summary(invoice) for invoice in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/invoices/{invoice_id}")
def get_invoice(
    invoice_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user: Reader
) -> dict:
    invoice = db.scalar(
        select(CommercialInvoice)
        .options(selectinload(CommercialInvoice.lines))
        .where(
            CommercialInvoice.id == invoice_id,
            CommercialInvoice.organization_id == user.organization_id,
        )
    )
    if invoice is None:
        raise _error(404, "not_found", "invoice not found")
    return {"invoice": _invoice_summary(invoice), "data": invoice_json(invoice)}


@router.get("/invoices/{invoice_id}/file")
def download_invoice(
    invoice_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> Response:
    invoice = db.scalar(
        select(CommercialInvoice).where(
            CommercialInvoice.id == invoice_id,
            CommercialInvoice.organization_id == user.organization_id,
        )
    )
    if invoice is None or not invoice.storage_key:
        raise _error(404, "not_found", "invoice not found")
    try:
        payload = get_storage().read(invoice.storage_key)
    except StorageError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="invoice.downloaded",
        entity_type="commercial_invoice",
        entity_id=invoice.id,
        correlation_id=_correlation(request),
        metadata_safe={"invoice_number": invoice.invoice_number},
    )
    db.commit()
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{invoice.invoice_number}.pdf"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/invoices/{invoice_id}/export")
def export_invoice(
    invoice_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    fmt: Annotated[Literal["json", "csv", "xlsx"], Query(alias="format")] = "json",
) -> Response:
    invoice = db.scalar(
        select(CommercialInvoice)
        .options(selectinload(CommercialInvoice.lines))
        .where(
            CommercialInvoice.id == invoice_id,
            CommercialInvoice.organization_id == user.organization_id,
        )
    )
    if invoice is None:
        raise _error(404, "not_found", "invoice not found")
    try:
        payload, media_type = export_document("invoice", invoice, fmt)
    except GenerationError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="invoice.exported",
        entity_type="commercial_invoice",
        entity_id=invoice.id,
        correlation_id=_correlation(request),
        metadata_safe={"format": fmt, "invoice_number": invoice.invoice_number},
    )
    db.commit()
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{invoice.invoice_number}.{fmt}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/packing-lists")
def list_packing_lists(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    page: Annotated[Page, Depends()],
) -> dict:
    stmt = select(PackingList).where(PackingList.organization_id == user.organization_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(PackingList.generated_at.desc()).offset(page.offset).limit(page.limit)
    ).all()
    return {
        "items": [_packing_summary(packing) for packing in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/packing-lists/{packing_id}")
def get_packing_list(
    packing_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user: Reader
) -> dict:
    packing = db.scalar(
        select(PackingList)
        .options(selectinload(PackingList.items))
        .where(
            PackingList.id == packing_id,
            PackingList.organization_id == user.organization_id,
        )
    )
    if packing is None:
        raise _error(404, "not_found", "packing list not found")
    return {"packing_list": _packing_summary(packing), "data": packing_list_json(packing)}


@router.get("/packing-lists/{packing_id}/file")
def download_packing_list(
    packing_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> Response:
    packing = db.scalar(
        select(PackingList).where(
            PackingList.id == packing_id,
            PackingList.organization_id == user.organization_id,
        )
    )
    if packing is None or not packing.storage_key:
        raise _error(404, "not_found", "packing list not found")
    try:
        payload = get_storage().read(packing.storage_key)
    except StorageError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="packing_list.downloaded",
        entity_type="packing_list",
        entity_id=packing.id,
        correlation_id=_correlation(request),
        metadata_safe={"packing_list_number": packing.packing_list_number},
    )
    db.commit()
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{packing.packing_list_number}.pdf"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/packing-lists/{packing_id}/export")
def export_packing_list(
    packing_id: uuid.UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    fmt: Annotated[Literal["json", "xlsx"], Query(alias="format")] = "json",
) -> Response:
    packing = db.scalar(
        select(PackingList)
        .options(selectinload(PackingList.items))
        .where(
            PackingList.id == packing_id,
            PackingList.organization_id == user.organization_id,
        )
    )
    if packing is None:
        raise _error(404, "not_found", "packing list not found")
    try:
        payload, media_type = export_document("packing_list", packing, fmt)
    except GenerationError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="packing_list.exported",
        entity_type="packing_list",
        entity_id=packing.id,
        correlation_id=_correlation(request),
        metadata_safe={"format": fmt, "packing_list_number": packing.packing_list_number},
    )
    db.commit()
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{packing.packing_list_number}.{fmt}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
