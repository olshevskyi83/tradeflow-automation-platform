"""Phase 7 logistics entities: shipments, allocations, tracking, costs and documents."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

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

SHIPMENT_STATUSES = (
    "draft",
    "booked",
    "awaiting_pickup",
    "picked_up",
    "in_transit",
    "customs_clearance",
    "out_for_delivery",
    "delivered",
    "cancelled",
    "exception",
)
TRANSPORT_MODES = ("ocean", "road", "rail", "air")
STATUS_CHECK = (
    "status IN ('draft', 'booked', 'awaiting_pickup', 'picked_up', 'in_transit', "
    "'customs_clearance', 'out_for_delivery', 'delivered', 'cancelled', 'exception')"
)


class Shipment(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment"
    __table_args__ = (
        UniqueConstraint("organization_id", "shipment_number"),
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"],
            ["supplier.organization_id", "supplier.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "carrier_connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(STATUS_CHECK),
        CheckConstraint("mode IN ('ocean', 'road', 'rail', 'air')"),
        CheckConstraint("transport_cost >= 0"),
        Index("ix_shipment_org_status", "organization_id", "status"),
        Index("ix_shipment_org_created", "organization_id", "created_at"),
        Index("ix_shipment_org_tracking", "organization_id", "tracking_number"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_number: Mapped[str] = mapped_column(String(40), nullable=False)
    external_reference: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(30), default="draft", server_default="draft")
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    buyer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    carrier_connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    carrier_reference: Mapped[str | None] = mapped_column(String(120))
    carrier_name: Mapped[str | None] = mapped_column(String(120))
    origin_location: Mapped[str | None] = mapped_column(String(200))
    destination_location: Mapped[str | None] = mapped_column(String(200))
    incoterms: Mapped[str | None] = mapped_column(String(20))
    tracking_number: Mapped[str | None] = mapped_column(String(120))
    container_number: Mapped[str | None] = mapped_column(String(60))
    bill_of_lading: Mapped[str | None] = mapped_column(String(80))
    air_waybill: Mapped[str | None] = mapped_column(String(80))
    package_count: Mapped[int | None] = mapped_column(Integer)
    total_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    total_volume_m3: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    transport_cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    planned_departure: Mapped[date | None] = mapped_column(Date)
    planned_arrival: Mapped[date | None] = mapped_column(Date)
    actual_departure: Mapped[date | None] = mapped_column(Date)
    actual_arrival: Mapped[date | None] = mapped_column(Date)
    estimated_delivery: Mapped[date | None] = mapped_column(Date)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tracking_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_provider_status: Mapped[str | None] = mapped_column(String(40))
    notes: Mapped[str | None] = mapped_column(String(1000))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShipmentOrder(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_order"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "shipment_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


class ShipmentItem(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_item"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "order_line_id"],
            ["purchase_order_line.organization_id", "purchase_order_line.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "shipment_id", "order_line_id"),
        CheckConstraint("quantity_allocated > 0"),
        Index("ix_shipment_item_org_order_line", "organization_id", "order_line_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    supplier_sku: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(500))
    uom: Mapped[str | None] = mapped_column(String(20))
    quantity_allocated: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    package_count: Mapped[int | None] = mapped_column(Integer)


class ShipmentStatusEvent(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_status_event"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "shipment_id", "sequence"),
        CheckConstraint("source IN ('manual', 'provider', 'system')"),
        Index("ix_shipment_status_event_org_shipment", "organization_id", "shipment_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    location: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class ShipmentTrackingEvent(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_tracking_event"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "shipment_id", "provider_event_id"),
        CheckConstraint("mode IN ('ocean', 'road', 'rail', 'air')"),
        Index("ix_shipment_tracking_event_org_shipment", "organization_id", "shipment_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(120), nullable=False)
    event_code: Mapped[str] = mapped_column(String(40), nullable=False)
    normalized_status: Mapped[str | None] = mapped_column(String(30))
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    event_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    location: Mapped[str | None] = mapped_column(String(200))
    eta_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    carrier_reference: Mapped[str | None] = mapped_column(String(120))
    out_of_order: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    duplicate: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class LogisticsDiscrepancy(Base, UUIDKey, Timestamps):
    __tablename__ = "logistics_discrepancy"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "dedupe_key"),
        CheckConstraint(
            "category IN ('transit_delay', 'eta_change', 'missing_event', 'unexpected_status', "
            "'quantity_difference', 'delivery_inconsistency', 'customs_hold', "
            "'tracking_unavailable', 'document_mismatch', 'cost_variance')"
        ),
        CheckConstraint("severity IN ('info', 'low', 'medium', 'high', 'blocking')"),
        CheckConstraint(
            "status IN ('open', 'accepted', 'rejected', 'investigating', 'escalated', 'cancelled')"
        ),
        Index("ix_logistics_discrepancy_org_status", "organization_id", "status", "severity"),
        Index("ix_logistics_discrepancy_org_shipment", "organization_id", "shipment_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    summary: Mapped[str] = mapped_column(String(300), nullable=False)
    original_value: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    observed_value: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    difference_days: Mapped[int | None] = mapped_column(Integer)
    difference_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    requires_review: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    dedupe_key: Mapped[str] = mapped_column(String(250), nullable=False)
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_action: Mapped[str | None] = mapped_column(String(40))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    assigned_reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    escalation_channel: Mapped[str | None] = mapped_column(String(40))
    escalation_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShipmentCostLine(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_cost_line"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "shipment_id", "sequence"),
        CheckConstraint(
            "cost_type IN ('freight', 'insurance', 'handling', 'customs', 'documentation', 'other')"
        ),
        CheckConstraint("amount >= 0"),
        CheckConstraint("base_amount IS NULL OR base_amount >= 0"),
        Index("ix_shipment_cost_line_org_shipment", "organization_id", "shipment_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_type: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    base_currency: Mapped[str | None] = mapped_column(String(3))
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    rate_source: Mapped[str | None] = mapped_column(String(40))
    rate_effective_date: Mapped[date | None] = mapped_column(Date)
    base_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    allocation_method: Mapped[str] = mapped_column(
        String(20), default="by_quantity", server_default="by_quantity"
    )
    provider_reference: Mapped[str | None] = mapped_column(String(120))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ShipmentCostAllocation(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_cost_allocation"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "cost_line_id"],
            ["shipment_cost_line.organization_id", "shipment_cost_line.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "cost_line_id", "order_id"),
        CheckConstraint("allocated_amount >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    cost_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    basis_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    basis_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    rounding_adjustment: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )


class ShipmentDocument(Base, UUIDKey, Timestamps):
    __tablename__ = "shipment_document"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "shipment_id", "document_id"),
        CheckConstraint(
            "link_type IN ('packing_list', 'commercial_invoice', 'bill_of_lading', 'air_waybill', "
            "'transport_instruction', 'internal_reference', 'other')"
        ),
        CheckConstraint("status IN ('linked', 'verified', 'discrepancies', 'rejected')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    link_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="linked", server_default="linked")
    supplier_match: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    comparison: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    document_checksum: Mapped[str | None] = mapped_column(String(64))
    linked_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CarrierRegistration(Base, UUIDKey, Timestamps):
    __tablename__ = "carrier_registration"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "shipment_id"],
            ["shipment.organization_id", "shipment.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "connection_id"],
            ["integration_connection.organization_id", "integration_connection.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "idempotency_key"),
        CheckConstraint("status IN ('pending', 'registered', 'failed', 'ambiguous')"),
        CheckConstraint("attempts >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    shipment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    external_reference: Mapped[str | None] = mapped_column(String(120))
    tracking_number: Mapped[str | None] = mapped_column(String(120))
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    response_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    last_error_message: Mapped[str | None] = mapped_column(String(500))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
