"""Phase 2 physical entities. All tenant references use composite foreign keys."""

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


def tenant_key() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("organization.id", ondelete="RESTRICT"))


class Organization(Base, UUIDKey, Timestamps):
    __tablename__ = "organization"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    legal_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    users: Mapped[list["User"]] = relationship(back_populates="organization")


class User(Base, UUIDKey, Timestamps):
    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("organization_id", "email"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("failed_logins >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    organization: Mapped[Organization] = relationship(back_populates="users")
    roles: Mapped[list["Role"]] = relationship(secondary="user_role", back_populates="users")


class Role(Base, UUIDKey, Timestamps):
    __tablename__ = "role"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    users: Mapped[list[User]] = relationship(secondary="user_role", back_populates="roles")
    permissions: Mapped[list["Permission"]] = relationship(
        secondary="role_permission", back_populates="roles"
    )


class Permission(Base, UUIDKey):
    __tablename__ = "permission"
    code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(250), nullable=False)
    roles: Mapped[list[Role]] = relationship(
        secondary="role_permission", back_populates="permissions"
    )


class UserRole(Base):
    __tablename__ = "user_role"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["app_user.organization_id", "app_user.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "role_id"], ["role.organization_id", "role.id"], ondelete="CASCADE"
        ),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permission"
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("role.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("permission.id", ondelete="CASCADE"), primary_key=True
    )


class AuthenticationSession(Base, UUIDKey):
    __tablename__ = "authentication_session"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["app_user.organization_id", "app_user.id"],
            ondelete="CASCADE",
        ),
        Index("ix_session_user_expiry", "organization_id", "user_id", "expires_at"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base, UUIDKey):
    __tablename__ = "audit_event"
    __table_args__ = (Index("ix_audit_org_time", "organization_id", "occurred_at"),)
    organization_id: Mapped[uuid.UUID] = tenant_key()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_safe: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Supplier(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier"
    __table_args__ = (
        UniqueConstraint("organization_id", "external_id"),
        UniqueConstraint("organization_id", "id"),
        Index("ix_supplier_org_name", "organization_id", "name"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currency.code"))
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    contacts: Mapped[list["SupplierContact"]] = relationship(back_populates="supplier")


class SupplierContact(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier_contact"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supplier: Mapped[Supplier] = relationship(back_populates="contacts")


class Product(Base, UUIDKey, Timestamps):
    __tablename__ = "product"
    __table_args__ = (
        UniqueConstraint("organization_id", "sku"),
        UniqueConstraint("organization_id", "id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    sku: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SupplierProduct(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier_product"
    __table_args__ = (
        UniqueConstraint("organization_id", "supplier_id", "supplier_sku"),
        UniqueConstraint("organization_id", "supplier_id", "product_id"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "product_id"],
            ["product.organization_id", "product.id"],
            ondelete="RESTRICT",
        ),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    supplier_sku: Mapped[str] = mapped_column(String(100), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ProductPrice(Base, UUIDKey, Timestamps):
    __tablename__ = "product_price"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "supplier_product_id"],
            ["supplier_product.organization_id", "supplier_product.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "supplier_product_id", "valid_from", "currency_code"),
        CheckConstraint("amount > 0"),
        CheckConstraint("minimum_order_quantity > 0"),
        CheckConstraint("lead_days >= 0"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    supplier_product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), ForeignKey("currency.code"))
    minimum_order_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    lead_days: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)


class Currency(Base):
    __tablename__ = "currency"
    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    minor_units: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    __table_args__ = (CheckConstraint("minor_units BETWEEN 0 AND 4"),)


class ExchangeRate(Base, UUIDKey):
    __tablename__ = "exchange_rate"
    __table_args__ = (
        UniqueConstraint("base_code", "quote_code", "effective_date", "source"),
        CheckConstraint("base_code <> quote_code"),
        CheckConstraint("rate > 0"),
    )
    base_code: Mapped[str] = mapped_column(String(3), ForeignKey("currency.code"))
    quote_code: Mapped[str] = mapped_column(String(3), ForeignKey("currency.code"))
    rate: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class IntegrationConnection(Base, UUIDKey, Timestamps):
    """Supplier connector configuration. Phase 5 extends the Phase 2 placeholder."""

    __tablename__ = "integration_connection"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "name", name="uq_integration_connection_org_name"),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
            name="fk_integration_connection_supplier",
        ),
        CheckConstraint("config_version >= 1"),
        CheckConstraint("request_timeout_seconds BETWEEN 1 AND 300"),
        CheckConstraint("max_retries BETWEEN 0 AND 10"),
        CheckConstraint("page_size BETWEEN 1 AND 1000"),
        CheckConstraint(
            "schedule_interval_seconds IS NULL OR schedule_interval_seconds BETWEEN 60 AND 604800"
        ),
        CheckConstraint("port IS NULL OR port BETWEEN 1 AND 65535"),
        CheckConstraint("connector_type IN ('supplier_rest', 'supplier_sftp', 'manual_upload')"),
        CheckConstraint("health_status IN ('unknown', 'healthy', 'degraded', 'unreachable')"),
        CheckConstraint("status IN ('enabled', 'disabled')"),
        Index("ix_integration_connection_org_status", "organization_id", "status"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str | None] = mapped_column(String(120))
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    connector_type: Mapped[str] = mapped_column(
        String(30), default="supplier_rest", server_default="supplier_rest", nullable=False
    )
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    partner_id: Mapped[str] = mapped_column(String(100), nullable=False)
    secret_ref: Mapped[str | None] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(30), default="disabled", nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500))
    host: Mapped[str | None] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer)
    auth_method: Mapped[str] = mapped_column(
        String(30), default="none", server_default="none", nullable=False
    )
    remote_directory: Mapped[str | None] = mapped_column(String(500))
    file_patterns: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    parser_profile: Mapped[str] = mapped_column(
        String(80), default="supplier_catalog_v1", server_default="supplier_catalog_v1"
    )
    page_size: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    request_timeout_seconds: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    max_retries: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    schedule_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    known_hosts_path: Mapped[str | None] = mapped_column(String(500))
    allow_private_network: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    config_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    health_status: Mapped[str] = mapped_column(
        String(30), default="unknown", server_default="unknown", nullable=False
    )
    health_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    last_error_message: Mapped[str | None] = mapped_column(String(500))
    metadata_safe: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class IntegrationExecution(Base, UUIDKey, Timestamps):
    """One synchronization run with measured counters and sanitized error detail."""

    __tablename__ = "integration_execution"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "connection_id", "external_key"),
        UniqueConstraint("organization_id", "id", name="uq_integration_execution_org_id"),
        CheckConstraint("retry_count >= 0"),
        CheckConstraint("records_retrieved >= 0"),
        CheckConstraint("records_parsed >= 0"),
        CheckConstraint("records_valid >= 0"),
        CheckConstraint("records_invalid >= 0"),
        CheckConstraint("records_inserted >= 0"),
        CheckConstraint("records_updated >= 0"),
        CheckConstraint("records_unchanged >= 0"),
        CheckConstraint("records_skipped >= 0"),
        CheckConstraint("discrepancy_count >= 0"),
        CheckConstraint("page_count >= 0"),
        CheckConstraint("request_count >= 0"),
        CheckConstraint("outcome IN ('running', 'succeeded', 'failed', 'partial', 'cancelled')"),
        Index("ix_integration_execution_org_started", "organization_id", "started_at"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_key: Mapped[str] = mapped_column(String(150), nullable=False)
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    trigger_type: Mapped[str] = mapped_column(
        String(30), default="manual", server_default="manual", nullable=False
    )
    mode: Mapped[str] = mapped_column(
        String(20), default="incremental", server_default="incremental", nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    records_retrieved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_parsed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_valid: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_invalid: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_inserted: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_updated: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_unchanged: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    records_skipped: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    discrepancy_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    page_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    request_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    retry_of_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cursor_before: Mapped[str | None] = mapped_column(String(200))
    cursor_after: Mapped[str | None] = mapped_column(String(200))
    source_reference: Mapped[str | None] = mapped_column(String(300))
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class WorkflowExecution(Base, UUIDKey, Timestamps):
    __tablename__ = "workflow_execution"
    __table_args__ = (CheckConstraint("attempts >= 0"),)
    organization_id: Mapped[uuid.UUID] = tenant_key()
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Notification(Base, UUIDKey, Timestamps):
    __tablename__ = "notification"
    __table_args__ = (
        UniqueConstraint("organization_id", "dedupe_key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "severity IN ('info', 'low', 'medium', 'high', 'critical')",
            name="notification_severity_check",
        ),
        CheckConstraint(
            "delivery_status IN ('pending', 'delivered', 'failed', 'dead_letter', 'skipped')",
            name="notification_delivery_status_check",
        ),
        Index("ix_notification_org_status", "organization_id", "status", "created_at"),
        Index("ix_notification_org_category", "organization_id", "category"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    recipient_role: Mapped[str] = mapped_column(String(100), nullable=False)
    template_id: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
    category: Mapped[str] = mapped_column(
        String(40), default="general", server_default="general", nullable=False
    )
    severity: Mapped[str] = mapped_column(
        String(10), default="medium", server_default="medium", nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(String(2000), nullable=False)
    link_path: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str] = mapped_column(String(250), nullable=False)
    recipient_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recipient_email: Mapped[str | None] = mapped_column(String(320))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    escalation_level: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    delivery_channel: Mapped[str] = mapped_column(
        String(20), default="in_app", server_default="in_app", nullable=False
    )
    delivery_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False
    )
    delivery_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    delivery_error: Mapped[str | None] = mapped_column(String(500))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
