"""Phase 8 reporting entities: reusable report definitions and durable executions."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key

REPORT_KINDS = (
    "dashboard_summary",
    "procurement_performance",
    "supplier_performance",
    "shipment_performance",
    "transport_costs",
    "financial_reconciliation",
    "document_processing",
    "integration_reliability",
    "operational_discrepancies",
)
KIND_CHECK = (
    "kind IN ('dashboard_summary', 'procurement_performance', 'supplier_performance', "
    "'shipment_performance', 'transport_costs', 'financial_reconciliation', "
    "'document_processing', 'integration_reliability', 'operational_discrepancies')"
)
FORMATS = ("pdf", "csv", "xlsx", "json")


class ReportDefinition(Base, UUIDKey, Timestamps):
    __tablename__ = "report_definition"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(KIND_CHECK),
        CheckConstraint("cron_interval_hours IS NULL OR cron_interval_hours >= 1"),
        Index("ix_report_definition_org_kind", "organization_id", "kind"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str | None] = mapped_column(String(400))
    export_format: Mapped[str] = mapped_column(String(10), default="json", server_default="json")
    period_days: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    cron_interval_hours: Mapped[int | None] = mapped_column(Integer)
    schedule_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ReportExecution(Base, UUIDKey, Timestamps):
    __tablename__ = "report_execution"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "definition_id"],
            ["report_definition.organization_id", "report_definition.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("status IN ('running', 'succeeded', 'failed')"),
        Index("ix_report_execution_org_created", "organization_id", "created_at"),
        Index("ix_report_execution_org_definition", "organization_id", "definition_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    definition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    export_format: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="running", server_default="running")
    trigger: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual")
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    comparison_start: Mapped[date | None] = mapped_column(Date)
    comparison_end: Mapped[date | None] = mapped_column(Date)
    reporting_currency: Mapped[str | None] = mapped_column(String(3))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    metric_definitions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    content_type: Mapped[str | None] = mapped_column(String(100))
    file_name: Mapped[str | None] = mapped_column(String(200))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    checksum: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[bytes | None] = mapped_column(LargeBinary)
    row_count: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
