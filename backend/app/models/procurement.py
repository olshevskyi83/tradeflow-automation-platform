"""Phase 6 procurement entities: requests, orders, approvals, routing, confirmations, ERP, FX."""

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
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key

REQUEST_STATUSES = ("draft", "submitted", "converted", "cancelled")
ORDER_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "sent",
    "awaiting_confirmation",
    "confirmed",
    "partially_confirmed",
    "discrepancy_detected",
    "in_fulfillment",
    "ready_for_shipment",
    "cancelled",
)


class ProcurementCounter(Base, UUIDKey):
    """Per-organization, per-kind counter used for race-free readable identifiers."""

    __tablename__ = "procurement_counter"
    __table_args__ = (
        UniqueConstraint("organization_id", "kind"),
        CheckConstraint("last_value >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    last_value: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PurchaseRequest(Base, UUIDKey, Timestamps):
    __tablename__ = "purchase_request"
    __table_args__ = (
        UniqueConstraint("organization_id", "request_number"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "preferred_supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("status IN ('draft', 'submitted', 'converted', 'cancelled')"),
        CheckConstraint("priority IN ('low', 'normal', 'high', 'urgent')"),
        CheckConstraint("estimated_total >= 0"),
        Index("ix_purchase_request_org_status", "organization_id", "status"),
        Index("ix_purchase_request_org_supplier", "organization_id", "preferred_supplier_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    request_number: Mapped[str] = mapped_column(String(40), nullable=False)
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    required_by: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[str] = mapped_column(String(10), default="normal", server_default="normal")
    justification: Mapped[str | None] = mapped_column(String(1000))
    notes: Mapped[str | None] = mapped_column(String(1000))
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    estimated_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    preferred_supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    converted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PurchaseRequestLine(Base, UUIDKey, Timestamps):
    __tablename__ = "purchase_request_line"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["purchase_request.organization_id", "purchase_request.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "product_id"],
            ["product.organization_id", "product.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "request_id", "line_number"),
        CheckConstraint("quantity > 0"),
        CheckConstraint("estimated_unit_price >= 0"),
        CheckConstraint("line_amount >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    uom: Mapped[str] = mapped_column(String(20), nullable=False)
    estimated_unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    line_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)


class PurchaseOrder(Base, UUIDKey, Timestamps):
    __tablename__ = "purchase_order"
    __table_args__ = (
        UniqueConstraint("organization_id", "order_number"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "purchase_request_id"],
            ["purchase_request.organization_id", "purchase_request.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('draft', 'pending_approval', 'approved', 'rejected', 'sent', "
            "'awaiting_confirmation', 'confirmed', 'partially_confirmed', "
            "'discrepancy_detected', 'in_fulfillment', 'ready_for_shipment', 'cancelled')"
        ),
        CheckConstraint("revision >= 1"),
        CheckConstraint("subtotal >= 0 AND discount_total >= 0 AND charges_total >= 0"),
        CheckConstraint("total_amount >= 0"),
        Index("ix_purchase_order_org_status", "organization_id", "status"),
        Index("ix_purchase_order_org_supplier", "organization_id", "supplier_id"),
        Index("ix_purchase_order_org_created", "organization_id", "created_at"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_number: Mapped[str] = mapped_column(String(40), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    purchase_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    buyer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    requested_delivery_date: Mapped[date | None] = mapped_column(Date)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_terms: Mapped[str | None] = mapped_column(String(120))
    incoterms: Mapped[str | None] = mapped_column(String(20))
    shipping_destination: Mapped[str | None] = mapped_column(String(300))
    internal_notes: Mapped[str | None] = mapped_column(String(1000))
    supplier_notes: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(30), default="draft", server_default="draft")
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    subtotal: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    discount_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    charges_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    base_currency: Mapped[str | None] = mapped_column(String(3))
    fx_rate_to_base: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    fx_rate_date: Mapped[date | None] = mapped_column(Date)
    normalized_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erp_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_snapshot: Mapped[dict | None] = mapped_column(JSONB)


class PurchaseOrderLine(Base, UUIDKey, Timestamps):
    __tablename__ = "purchase_order_line"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "product_id"],
            ["product.organization_id", "product.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "supplier_product_id"],
            ["supplier_product.organization_id", "supplier_product.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "order_id", "line_number"),
        CheckConstraint("quantity > 0"),
        CheckConstraint("unit_price >= 0"),
        CheckConstraint("discount_percent >= 0 AND discount_percent <= 100"),
        CheckConstraint("discount_amount >= 0"),
        CheckConstraint("line_amount >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    internal_sku: Mapped[str | None] = mapped_column(String(100))
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    uom: Mapped[str] = mapped_column(String(20), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    discount_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0"), server_default="0"
    )
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    line_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    confirmed_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))


class PurchaseOrderRevision(Base, UUIDKey, Timestamps):
    __tablename__ = "purchase_order_revision"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "order_id", "revision"),
        CheckConstraint("revision >= 1"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status_at_revision: Mapped[str] = mapped_column(String(30), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class ApprovalPolicy(Base, UUIDKey, Timestamps):
    __tablename__ = "approval_policy"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("required_approvals >= 1"),
        CheckConstraint("min_amount >= 0"),
        CheckConstraint("max_amount IS NULL OR max_amount >= min_amount"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    min_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    required_role: Mapped[str] = mapped_column(String(80), nullable=False)
    required_approvals: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    enforce_separation: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    priority: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    notes: Mapped[str | None] = mapped_column(String(500))


class ApprovalRequest(Base, UUIDKey, Timestamps):
    __tablename__ = "approval_request"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "policy_id"],
            ["approval_policy.organization_id", "approval_policy.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')"),
        CheckConstraint("required_approvals >= 1"),
        CheckConstraint("approvals_count >= 0"),
        Index("ix_approval_request_org_status", "organization_id", "status"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    policy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    required_approvals: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    approvals_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    policy_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


class ApprovalDecision(Base, UUIDKey, Timestamps):
    __tablename__ = "approval_decision"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "approval_request_id"],
            ["approval_request.organization_id", "approval_request.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "approval_request_id", "actor_id"),
        CheckConstraint("decision IN ('approve', 'reject')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    approval_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_role: Mapped[str | None] = mapped_column(String(80))
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    comment: Mapped[str | None] = mapped_column(String(1000))
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupplierOrderRouting(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier_order_routing"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "idempotency_key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "status IN ('pending', 'submitted', 'acknowledged', 'failed', 'ambiguous')"
        ),
        CheckConstraint("attempts >= 0"),
        Index("ix_supplier_routing_org_status", "organization_id", "status"),
        Index("ix_supplier_routing_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    order_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    external_order_id: Mapped[str | None] = mapped_column(String(120))
    accepted_revision: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    request_payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    response_payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    last_error_message: Mapped[str | None] = mapped_column(String(500))


class SupplierConfirmation(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier_confirmation"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "routing_id"],
            ["supplier_order_routing.organization_id", "supplier_order_routing.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "order_id", "external_confirmation_id"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("status IN ('complete', 'partial', 'rejected')"),
        CheckConstraint("version >= 1"),
        CheckConstraint("total_amount IS NULL OR total_amount >= 0"),
        Index("ix_supplier_confirmation_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    routing_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_confirmation_id: Mapped[str] = mapped_column(String(120), nullable=False)
    po_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    currency_code: Mapped[str | None] = mapped_column(String(3))
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    confirmed_delivery_date: Mapped[date | None] = mapped_column(Date)
    supplier_comments: Mapped[str | None] = mapped_column(String(1000))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupplierConfirmationLine(Base, UUIDKey, Timestamps):
    __tablename__ = "supplier_confirmation_line"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "confirmation_id"],
            ["supplier_confirmation.organization_id", "supplier_confirmation.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "confirmation_id", "line_number"),
        CheckConstraint("quantity >= 0"),
        CheckConstraint("unit_price >= 0"),
        CheckConstraint("line_amount >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    confirmation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    line_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    delivery_date: Mapped[date | None] = mapped_column(Date)
    lead_days: Mapped[int | None] = mapped_column(Integer)


class ProcurementDiscrepancy(Base, UUIDKey, Timestamps):
    __tablename__ = "procurement_discrepancy"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "confirmation_id"],
            ["supplier_confirmation.organization_id", "supplier_confirmation.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "dedupe_key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "category IN ('missing_line', 'unexpected_line', 'quantity_mismatch', "
            "'price_mismatch', 'currency_mismatch', 'sku_mismatch', 'delivery_date_change', "
            "'terms_change', 'duplicate_confirmation', 'out_of_order_confirmation', "
            "'total_mismatch', 'missing_exchange_rate', 'stale_exchange_rate', "
            "'erp_financial_mismatch', 'erp_version_conflict')"
        ),
        CheckConstraint("severity IN ('info', 'low', 'medium', 'high', 'blocking')"),
        CheckConstraint(
            "status IN ('open', 'accepted', 'rejected', 'clarification', "
            "'amendment_required', 'escalated', 'cancelled')"
        ),
        Index("ix_procurement_discrepancy_org_status", "organization_id", "status", "severity"),
        Index("ix_procurement_discrepancy_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_line_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    confirmation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    original_value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    confirmed_value: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    difference_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    requires_reapproval: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    status: Mapped[str] = mapped_column(String(30), default="open", server_default="open")
    resolution_action: Mapped[str | None] = mapped_column(String(40))
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    assigned_reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dedupe_key: Mapped[str] = mapped_column(String(250), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ERPRecordMapping(Base, UUIDKey, Timestamps):
    __tablename__ = "erp_record_mapping"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "connection_id", "order_id"),
        UniqueConstraint("organization_id", "connection_id", "external_id"),
        CheckConstraint("sync_status IN ('pending', 'synced', 'conflict', 'failed', 'stale')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_id: Mapped[str] = mapped_column(String(120), nullable=False)
    erp_revision: Mapped[str | None] = mapped_column(String(60))
    sync_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending"
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_payload_checksum: Mapped[str | None] = mapped_column(String(64))
    erp_status: Mapped[str | None] = mapped_column(String(30))


class ERPSynchronizationRecord(Base, UUIDKey, Timestamps):
    __tablename__ = "erp_synchronization_record"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("direction IN ('outbound', 'inbound', 'status')"),
        CheckConstraint("status IN ('succeeded', 'failed', 'conflict', 'skipped', 'in_progress')"),
        Index("ix_erp_sync_org_status", "organization_id", "status"),
        Index("ix_erp_sync_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    mapping_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    direction: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(150), nullable=False)
    erp_revision_before: Mapped[str | None] = mapped_column(String(60))
    erp_revision_after: Mapped[str | None] = mapped_column(String(60))
    request_payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    response_payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    conflict: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReconciliationRecord(Base, UUIDKey, Timestamps):
    __tablename__ = "reconciliation_record"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "status IN ('balanced', 'within_tolerance', 'breach', 'missing_rate', "
            "'stale_rate', 'currency_mismatch')"
        ),
        CheckConstraint(
            "base_currency <> report_currency OR status IN "
            "('balanced', 'within_tolerance', 'breach')"
        ),
        CheckConstraint("tolerance_percent >= 0"),
        Index("ix_reconciliation_org_status", "organization_id", "status"),
        Index("ix_reconciliation_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reconciliation_number: Mapped[str] = mapped_column(String(40), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    report_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    order_total: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    confirmed_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    erp_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    converted_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    expected_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    difference_percent: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))
    tolerance_percent: Mapped[Decimal] = mapped_column(Numeric(9, 4), nullable=False)
    rate_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    notes: Mapped[str | None] = mapped_column(String(500))


class ReconciliationLine(Base, UUIDKey, Timestamps):
    __tablename__ = "reconciliation_line"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "reconciliation_id"],
            ["reconciliation_record.organization_id", "reconciliation_record.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "reconciliation_id", "line_number"),
        CheckConstraint("status IN ('matched', 'difference', 'missing_rate')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    reconciliation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    source_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    original_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    rate: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    converted_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    expected_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    confirmed_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    erp_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    status: Mapped[str] = mapped_column(String(20), nullable=False)


class ExchangeRateImport(Base, UUIDKey, Timestamps):
    __tablename__ = "exchange_rate_import"
    __table_args__ = (
        CheckConstraint("rate_count >= 0"),
        CheckConstraint("status IN ('succeeded', 'failed', 'partial', 'skipped')"),
        UniqueConstraint("organization_id", "provider", "effective_date", "status"),
        Index("ix_exchange_rate_import_org_date", "organization_id", "effective_date"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    base_code: Mapped[str] = mapped_column(String(3), nullable=False)
    quote_codes: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    rate_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    retrieval_mode: Mapped[str] = mapped_column(
        String(20), default="scheduled", server_default="scheduled"
    )
    source_metadata: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
