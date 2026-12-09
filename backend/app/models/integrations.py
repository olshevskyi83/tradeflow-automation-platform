"""Phase 5 supplier integration entities: staging, reconciliation and discrepancies."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key


class IntegrationSecret(Base, UUIDKey, Timestamps):
    """Ciphertext for one connector credential. The key lives only in the environment."""

    __tablename__ = "integration_secret"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "connection_id", "purpose"),
        CheckConstraint("key_version >= 1"),
        CheckConstraint(
            "purpose IN ('http_bearer', 'http_api_key', 'http_basic', 'sftp_password', "
            "'sftp_private_key')"
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IntegrationSyncJob(Base, UUIDKey, Timestamps):
    """Durable synchronization queue reusing the Phase 4 claim protocol."""

    __tablename__ = "integration_sync_job"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("attempts >= 0"),
        CheckConstraint("max_attempts BETWEEN 1 AND 10"),
        CheckConstraint("mode IN ('full', 'incremental')"),
        CheckConstraint("trigger_type IN ('manual', 'scheduled', 'retry')"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')"),
        Index("ix_integration_sync_job_status", "status", "available_at"),
        Index("ix_integration_sync_job_org_connection", "organization_id", "connection_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    mode: Mapped[str] = mapped_column(
        String(20), default="incremental", server_default="incremental"
    )
    trigger_type: Mapped[str] = mapped_column(String(30), default="manual", server_default="manual")
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    locked_by: Mapped[str | None] = mapped_column(String(80))
    lock_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class ImportBatch(Base, UUIDKey, Timestamps):
    """Staged import: raw records, validation outcome and application result."""

    __tablename__ = "import_batch"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "idempotency_key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "status IN ('received', 'parsing', 'validating', 'review_required', 'ready_to_apply', "
            "'applying', 'applied', 'partially_applied', 'failed', 'cancelled')"
        ),
        CheckConstraint("source_type IN ('rest', 'sftp', 'manual_upload')"),
        CheckConstraint("mode IN ('full', 'incremental')"),
        CheckConstraint("total_records >= 0"),
        CheckConstraint("valid_records >= 0"),
        CheckConstraint("invalid_records >= 0"),
        CheckConstraint("records_inserted >= 0"),
        CheckConstraint("records_updated >= 0"),
        CheckConstraint("records_unchanged >= 0"),
        CheckConstraint("records_skipped >= 0"),
        CheckConstraint("discrepancy_count >= 0"),
        Index("ix_import_batch_org_status", "organization_id", "status", "created_at"),
        Index("ix_import_batch_org_supplier", "organization_id", "supplier_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default="received", server_default="received", nullable=False
    )
    parser_profile: Mapped[str] = mapped_column(String(80), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="full", server_default="full")
    total_records: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    valid_records: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    invalid_records: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_inserted: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_updated: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_unchanged: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_skipped: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    discrepancy_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(String(500))


class ImportSourceFile(Base, UUIDKey, Timestamps):
    """Retrieved or uploaded source file with checksum-based duplicate detection."""

    __tablename__ = "import_source_file"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "batch_id"],
            ["import_batch.organization_id", "import_batch.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "batch_id", "sha256"),
        CheckConstraint("byte_size >= 0"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'"),
        Index("ix_import_source_file_org_sha", "organization_id", "sha256"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(120))
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(300))
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_reference: Mapped[str | None] = mapped_column(String(300))
    sheet_name: Mapped[str | None] = mapped_column(String(120))
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImportedCatalogRecord(Base, UUIDKey, Timestamps):
    """One normalized incoming record with its raw values and proposed change."""

    __tablename__ = "imported_catalog_record"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "batch_id"],
            ["import_batch.organization_id", "import_batch.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "batch_id", "row_number"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("row_number >= 1"),
        CheckConstraint(
            "outcome IN ('new', 'update', 'unchanged', 'conflict', 'invalid', 'duplicate', "
            "'discontinued', 'skipped')"
        ),
        Index("ix_imported_record_org_batch_outcome", "organization_id", "batch_id", "outcome"),
        Index("ix_imported_record_org_external", "organization_id", "external_key"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    external_key: Mapped[str | None] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    raw_values: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    normalized_values: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    change_summary: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    applied: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    error_code: Mapped[str | None] = mapped_column(String(60))


class ImportValidationResult(Base, UUIDKey, Timestamps):
    """Validation finding for a batch or a single staged record."""

    __tablename__ = "import_validation_result"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "batch_id"],
            ["import_batch.organization_id", "import_batch.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "record_id"],
            ["imported_catalog_record.organization_id", "imported_catalog_record.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("severity IN ('error', 'warning', 'info')"),
        Index("ix_import_validation_org_batch", "organization_id", "batch_id", "severity"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    record_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rule_id: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    raw_value: Mapped[str | None] = mapped_column(String(200))


class SupplierCatalogSnapshot(Base, UUIDKey, Timestamps):
    """Observed supplier state per synchronization, including unchanged values."""

    __tablename__ = "supplier_catalog_snapshot"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "supplier_product_id"],
            ["supplier_product.organization_id", "supplier_product.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "batch_id"],
            ["import_batch.organization_id", "import_batch.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("amount > 0"),
        CheckConstraint("minimum_order_quantity > 0"),
        CheckConstraint("lead_days >= 0"),
        Index(
            "ix_supplier_snapshot_org_product",
            "organization_id",
            "supplier_product_id",
            "captured_at",
        ),
        Index("ix_supplier_snapshot_org_batch", "organization_id", "batch_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    minimum_order_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    lead_days: Mapped[int] = mapped_column(Integer, nullable=False)
    available: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    effective_date: Mapped[date | None] = mapped_column(Date)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    source: Mapped[str] = mapped_column(String(20), default="rest", server_default="rest")


class SupplierDiscrepancy(Base, UUIDKey, Timestamps):
    """Detected difference between incoming supplier data and current catalog state."""

    __tablename__ = "supplier_discrepancy"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "batch_id"],
            ["import_batch.organization_id", "import_batch.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "dedupe_key"),
        CheckConstraint("severity IN ('info', 'low', 'medium', 'high')"),
        CheckConstraint("status IN ('open', 'resolved', 'dismissed')"),
        CheckConstraint(
            "category IN ('unknown_sku', 'duplicate_supplier_sku', 'conflicting_mapping', "
            "'invalid_price', 'unexpected_price_increase', 'unexpected_price_decrease', "
            "'currency_change', 'missing_currency', 'invalid_minimum_order_quantity', "
            "'invalid_lead_time', 'unexpected_lead_time_increase', 'missing_required_field', "
            "'invalid_product_status', 'conflicting_source_data')"
        ),
        Index("ix_supplier_discrepancy_org_status", "organization_id", "status", "severity"),
        Index("ix_supplier_discrepancy_org_supplier", "organization_id", "supplier_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    original_value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    proposed_value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    resolution_action: Mapped[str | None] = mapped_column(String(40))
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(500))
    dedupe_key: Mapped[str] = mapped_column(String(250), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SynchronizationCursor(Base, UUIDKey, Timestamps):
    """Incremental cursor per connection and resource, advanced only after application."""

    __tablename__ = "synchronization_cursor"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "connection_id", "resource"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource: Mapped[str] = mapped_column(String(60), nullable=False)
    cursor_value: Mapped[str] = mapped_column(String(200), nullable=False)
    last_execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    advanced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IntegrationExecutionEvent(Base, UUIDKey, Timestamps):
    """Ordered, sanitized execution timeline for monitoring and troubleshooting."""

    __tablename__ = "integration_execution_event"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "execution_id"],
            ["integration_execution.organization_id", "integration_execution.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "execution_id", "sequence"),
        CheckConstraint("sequence >= 1"),
        CheckConstraint("level IN ('info', 'warning', 'error')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    execution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(40), nullable=False)
    level: Mapped[str] = mapped_column(String(10), default="info", server_default="info")
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
