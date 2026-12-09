"""Purchase-order document association and comparison results."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key


class PurchaseOrderDocument(Base, UUIDKey, Timestamps):
    """Association between an approved purchase order and an existing trade document."""

    __tablename__ = "purchase_order_document"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "order_id"],
            ["purchase_order.organization_id", "purchase_order.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "document_id"],
            ["document.organization_id", "document.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "order_id", "document_id"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(
            "link_type IN ('supplier_quotation', 'commercial_invoice', 'proforma_invoice', "
            "'packing_list', 'generated_purchase_order', 'other')"
        ),
        CheckConstraint("status IN ('linked', 'verified', 'discrepancies', 'rejected')"),
        Index("ix_purchase_order_document_org_order", "organization_id", "order_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    link_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="linked", server_default="linked")
    supplier_match: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    comparison: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    document_checksum: Mapped[str | None] = mapped_column(String(64))
    linked_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
