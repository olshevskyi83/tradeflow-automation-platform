"""Phase 9 operations entities: durable jobs, schedules, retention and lifecycle."""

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
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.base import Base, Timestamps, UUIDKey
from backend.app.models.entities import tenant_key

JOB_STATUS_CHECK = (
    "status IN ('pending', 'running', 'succeeded', 'failed', 'dead_letter', 'cancelled')"
)


class ScheduledTask(Base, UUIDKey, Timestamps):
    """Persistent schedule the worker polls to create automatic background jobs."""

    __tablename__ = "scheduled_task"
    __table_args__ = (
        UniqueConstraint("organization_id", "kind", "name"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("interval_seconds >= 60"),
        CheckConstraint("max_attempts >= 1"),
        Index("ix_scheduled_task_org_next_run", "organization_id", "next_run_at"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_outcome: Mapped[str | None] = mapped_column(String(30))
    last_error: Mapped[str | None] = mapped_column(String(500))
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=120, server_default="120")
    locked_by: Mapped[str | None] = mapped_column(String(120))
    lock_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class BackgroundJob(Base, UUIDKey, Timestamps):
    """Durable execution record for every automatic or retried background operation."""

    __tablename__ = "background_job"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint(JOB_STATUS_CHECK),
        CheckConstraint("attempts >= 0"),
        CheckConstraint("max_attempts >= 1"),
        Index("ix_background_job_org_status", "organization_id", "status", "available_at"),
        Index("ix_background_job_org_kind", "organization_id", "kind"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    trigger: Mapped[str] = mapped_column(
        String(20), default="scheduled", server_default="scheduled"
    )
    scheduled_task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    locked_by: Mapped[str | None] = mapped_column(String(120))
    lock_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_message: Mapped[str | None] = mapped_column(String(500))
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class RetentionPolicy(Base, UUIDKey, Timestamps):
    """Organization-scoped document retention; destructive deletion requires explicit opt-in."""

    __tablename__ = "retention_policy"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("retain_days >= 1"),
        CheckConstraint("mode IN ('document_types', 'statuses', 'all')"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    mode: Mapped[str] = mapped_column(
        String(20), default="document_types", server_default="document_types"
    )
    document_types: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    statuses: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    retain_days: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    allow_deletion: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_deleted_count: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(String(500))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class RetentionEvent(Base, UUIDKey, Timestamps):
    """Per-document retention outcome, including preserved and deleted records."""

    __tablename__ = "retention_event"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "policy_id"],
            ["retention_policy.organization_id", "retention_policy.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("action IN ('evaluated', 'preserved', 'deleted', 'failed')"),
        Index("ix_retention_event_org_policy", "organization_id", "policy_id"),
        Index("ix_retention_event_org_document", "organization_id", "document_id"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    policy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(String(300))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class NotificationRule(Base, UUIDKey, Timestamps):
    """Organization-scoped routing rule: which categories escalate and where they deliver."""

    __tablename__ = "notification_rule"
    __table_args__ = (
        UniqueConstraint("organization_id", "category"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("min_severity IN ('info', 'low', 'medium', 'high', 'critical')"),
        CheckConstraint("channel IN ('in_app', 'smtp')"),
        CheckConstraint("escalate_after_minutes >= 0"),
    )
    organization_id: Mapped[uuid.UUID] = tenant_key()
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    min_severity: Mapped[str] = mapped_column(String(10), default="medium", server_default="medium")
    channel: Mapped[str] = mapped_column(String(20), default="in_app", server_default="in_app")
    recipient_role: Mapped[str | None] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    escalate_after_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
