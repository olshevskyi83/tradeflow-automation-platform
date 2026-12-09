"""Phase 4 document processing entities. All tenant references use composite foreign keys."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key

DOCUMENT_TYPES = (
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


class Document(Base, UUIDKey, Timestamps):
    __tablename__ = "document"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "sha256"),
        CheckConstraint("size_bytes > 0"),
        CheckConstraint("page_count >= 0"),
        Index("ix_document_org_created", "organization_id", "created_at"),
        Index("ix_document_org_status", "organization_id", "status"),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    extension: Mapped[str] = mapped_column(String(10), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="upload")
    document_type: Mapped[str] = mapped_column(String(40), nullable=False, default="unknown")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="uploaded")
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text_engine: Mapped[str | None] = mapped_column(String(60))
    ocr_engine: Mapped[str | None] = mapped_column(String(60))
    profile_name: Mapped[str | None] = mapped_column(String(80))
    profile_version: Mapped[str | None] = mapped_column(String(30))
    classification_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document.id", ondelete="SET NULL")
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retention_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    retention_expires_on: Mapped[date | None] = mapped_column(Date)
    retention_policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    metadata_safe: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentPage.page_number",
    )
    extractions: Mapped[list["DocumentExtraction"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentExtraction.revision",
    )
    jobs: Mapped[list["DocumentProcessingJob"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    reviews: Mapped[list["DocumentReview"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentPage(Base, UUIDKey, Timestamps):
    __tablename__ = "document_page"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("document_id", "page_number"),
        CheckConstraint("page_number > 0"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text_source: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text_hash: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(Text)
    blocks: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    image_key: Mapped[str | None] = mapped_column(String(500))
    ocr_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    width: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    height: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    document: Mapped[Document] = relationship(back_populates="pages")


class DocumentExtraction(Base, UUIDKey, Timestamps):
    __tablename__ = "document_extraction"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("document_id", "revision"),
        CheckConstraint("revision > 0"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="succeeded")
    document_type: Mapped[str] = mapped_column(String(40), nullable=False, default="unknown")
    profile_name: Mapped[str] = mapped_column(String(80), nullable=False, default="generic")
    profile_version: Mapped[str] = mapped_column(String(30), nullable=False, default="1")
    text_engine: Mapped[str] = mapped_column(String(60), nullable=False, default="none")
    engine_version: Mapped[str | None] = mapped_column(String(120))
    ocr_languages: Mapped[str | None] = mapped_column(String(120))
    header_data: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    normalized_data: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    preprocessing: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    warnings: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    document: Mapped[Document] = relationship(back_populates="extractions")
    fields: Mapped[list["ExtractedField"]] = relationship(
        back_populates="extraction", cascade="all, delete-orphan"
    )
    line_items: Mapped[list["ExtractedLineItem"]] = relationship(
        back_populates="extraction",
        cascade="all, delete-orphan",
        order_by="ExtractedLineItem.line_number",
    )
    validation_results: Mapped[list["DocumentValidationResult"]] = relationship(
        back_populates="extraction", cascade="all, delete-orphan"
    )


class ExtractedField(Base, UUIDKey, Timestamps):
    __tablename__ = "extracted_field"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("extraction_id", "field_name"),
        ForeignKeyConstraint(
            ["organization_id", "extraction_id"],
            ["document_extraction.organization_id", "document_extraction.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field_name: Mapped[str] = mapped_column(String(60), nullable=False)
    raw_value: Mapped[str | None] = mapped_column(Text)
    normalized_value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    page_number: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[dict | None] = mapped_column(JSONB)
    corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    corrected_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extraction: Mapped[DocumentExtraction] = relationship(back_populates="fields")


class ExtractedLineItem(Base, UUIDKey, Timestamps):
    __tablename__ = "extracted_line_item"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("extraction_id", "line_number"),
        CheckConstraint("line_number > 0"),
        ForeignKeyConstraint(
            ["organization_id", "extraction_id"],
            ["document_extraction.organization_id", "document_extraction.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    internal_sku: Mapped[str | None] = mapped_column(String(100))
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    uom: Mapped[str | None] = mapped_column(String(20))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    line_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    country_of_origin: Mapped[str | None] = mapped_column(String(2))
    package_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    gross_weight: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    net_weight: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    dimensions: Mapped[str | None] = mapped_column(String(60))
    package_type: Mapped[str | None] = mapped_column(String(40))
    raw: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    page_number: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[dict | None] = mapped_column(JSONB)
    corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    corrected_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extraction: Mapped[DocumentExtraction] = relationship(back_populates="line_items")


class DocumentValidationResult(Base, UUIDKey, Timestamps):
    __tablename__ = "document_validation_result"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        Index("ix_validation_document_severity", "document_id", "severity"),
        ForeignKeyConstraint(
            ["organization_id", "extraction_id"],
            ["document_extraction.organization_id", "document_extraction.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(40), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(60))
    line_number: Mapped[int | None] = mapped_column(Integer)
    actual_value: Mapped[str | None] = mapped_column(Text)
    expected_value: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_safe: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    extraction: Mapped[DocumentExtraction] = relationship(back_populates="validation_results")


class DocumentReview(Base, UUIDKey, Timestamps):
    __tablename__ = "document_review"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        Index("ix_review_document_time", "document_id", "decided_at"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "extraction_id"],
            ["document_extraction.organization_id", "document_extraction.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    comments: Mapped[str | None] = mapped_column(Text)
    override_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    override_justification: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    document: Mapped[Document] = relationship(back_populates="reviews")


class DocumentProcessingJob(Base, UUIDKey, Timestamps):
    __tablename__ = "document_processing_job"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        Index("ix_job_status_available", "status", "available_at"),
        Index("ix_job_document_created", "document_id", "created_at"),
        CheckConstraint("attempts >= 0"),
        CheckConstraint("max_attempts > 0"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    stage: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(120))
    lock_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    document: Mapped[Document] = relationship(back_populates="jobs")


class CommercialInvoice(Base, UUIDKey, Timestamps):
    __tablename__ = "commercial_invoice"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "invoice_number"),
        CheckConstraint("total_amount >= 0"),
        Index("ix_invoice_org_issued", "organization_id", "issue_date"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="SET NULL",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_extraction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_extraction.id", ondelete="SET NULL")
    )
    invoice_number: Mapped[str] = mapped_column(String(60), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currency.code"))
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)
    supplier_address: Mapped[str | None] = mapped_column(Text)
    buyer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    buyer_address: Mapped[str | None] = mapped_column(Text)
    incoterms: Mapped[str | None] = mapped_column(String(20))
    payment_terms: Mapped[str | None] = mapped_column(String(120))
    country_of_origin: Mapped[str | None] = mapped_column(String(2))
    destination: Mapped[str | None] = mapped_column(String(120))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=Decimal("0"))
    freight_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    insurance_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    other_charges: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="issued")
    storage_key: Mapped[str | None] = mapped_column(String(500))
    sha256: Mapped[str | None] = mapped_column(String(64))
    generated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    lines: Mapped[list["CommercialInvoiceLine"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="CommercialInvoiceLine.line_number",
    )


class CommercialInvoiceLine(Base, UUIDKey, Timestamps):
    __tablename__ = "commercial_invoice_line"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("invoice_id", "line_number"),
        CheckConstraint("line_number > 0"),
        ForeignKeyConstraint(
            ["organization_id", "invoice_id"],
            ["commercial_invoice.organization_id", "commercial_invoice.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    internal_sku: Mapped[str | None] = mapped_column(String(100))
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    uom: Mapped[str] = mapped_column(String(20), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    line_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    country_of_origin: Mapped[str | None] = mapped_column(String(2))
    invoice: Mapped[CommercialInvoice] = relationship(back_populates="lines")


class PackingList(Base, UUIDKey, Timestamps):
    __tablename__ = "packing_list"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "packing_list_number"),
        CheckConstraint("total_packages >= 0"),
        Index("ix_packing_org_issued", "organization_id", "issue_date"),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="SET NULL",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("commercial_invoice.id", ondelete="SET NULL")
    )
    packing_list_number: Mapped[str] = mapped_column(String(60), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(200), nullable=False)
    supplier_address: Mapped[str | None] = mapped_column(Text)
    buyer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    buyer_address: Mapped[str | None] = mapped_column(Text)
    invoice_reference: Mapped[str | None] = mapped_column(String(60))
    total_packages: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    total_gross_weight: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    total_net_weight: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )
    weight_unit: Mapped[str] = mapped_column(String(6), nullable=False, default="KG")
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="issued")
    storage_key: Mapped[str | None] = mapped_column(String(500))
    sha256: Mapped[str | None] = mapped_column(String(64))
    generated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    items: Mapped[list["PackingListItem"]] = relationship(
        back_populates="packing_list",
        cascade="all, delete-orphan",
        order_by="PackingListItem.line_number",
    )


class PackingListItem(Base, UUIDKey, Timestamps):
    __tablename__ = "packing_list_item"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("packing_list_id", "line_number"),
        CheckConstraint("line_number > 0"),
        ForeignKeyConstraint(
            ["organization_id", "packing_list_id"],
            ["packing_list.organization_id", "packing_list.id"],
            ondelete="CASCADE",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    packing_list_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    package_id: Mapped[str] = mapped_column(String(60), nullable=False)
    internal_sku: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    uom: Mapped[str] = mapped_column(String(20), nullable=False)
    packages: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, default=Decimal("1"))
    gross_weight: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    net_weight: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    dimensions: Mapped[str | None] = mapped_column(String(60))
    packing_list: Mapped[PackingList] = relationship(back_populates="items")
