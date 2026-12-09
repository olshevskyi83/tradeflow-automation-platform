"""Operational API: notification inbox, schedules, jobs, retention and system health."""

import os
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.models import (
    BackgroundJob,
    Document,
    IntegrationConnection,
    Notification,
    NotificationRule,
    RetentionPolicy,
    ScheduledTask,
    User,
)
from backend.app.notifications import delivery as delivery_service
from backend.app.notifications import service as notification_service
from backend.app.operations import scheduler as scheduler_service
from backend.app.operations.tasks import enqueue_manual_job
from backend.app.retention import service as retention_service
from backend.app.security.auth import require

router = APIRouter(prefix="/api/v1", tags=["operations"])

NotificationReader = Annotated[User, Depends(require("notification.read"))]
NotificationManager = Annotated[User, Depends(require("notification.manage"))]
OperationsReader = Annotated[User, Depends(require("operations.read"))]
OperationsManager = Annotated[User, Depends(require("operations.manage"))]
RetentionManager = Annotated[User, Depends(require("retention.manage"))]
RetentionReader = Annotated[User, Depends(require("retention.read"))]

SEVERITIES = ("info", "low", "medium", "high", "critical")


class NotificationView(BaseModel):
    id: uuid.UUID
    category: str
    severity: str
    title: str
    body: str
    status: str
    link_path: str | None
    recipient_role: str
    delivery_channel: str
    delivery_status: str
    delivery_attempts: int
    delivered_at: datetime | None
    read_at: datetime | None
    acknowledged_at: datetime | None
    escalation_level: int
    created_at: datetime


class NotificationSummary(BaseModel):
    unread: int
    by_severity: dict[str, int]
    by_category: dict[str, int]
    delivery: dict[str, int]


class RuleView(BaseModel):
    id: uuid.UUID
    category: str
    min_severity: str
    channel: str
    recipient_role: str | None
    enabled: bool
    escalate_after_minutes: int


class RuleUpdate(BaseModel):
    min_severity: Literal["info", "low", "medium", "high", "critical"] | None = None
    channel: Literal["in_app", "smtp"] | None = None
    recipient_role: str | None = Field(default=None, max_length=100)
    enabled: bool | None = None
    escalate_after_minutes: int | None = Field(default=None, ge=0, le=1440)


class TaskView(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    interval_seconds: int
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None
    last_outcome: str | None
    last_error: str | None
    max_attempts: int
    timeout_seconds: int


class TaskUpdate(BaseModel):
    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    timeout_seconds: int | None = Field(default=None, ge=30, le=3600)


class JobView(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    trigger: str
    attempts: int
    max_attempts: int
    available_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None
    error_code: str | None
    error_message: str | None
    result: dict
    scheduled_task_id: uuid.UUID | None


class PolicyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    retain_days: int = Field(ge=1, le=36500)
    mode: Literal["document_types", "statuses", "all"] = "document_types"
    document_types: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=500)


class PolicyUpdate(BaseModel):
    enabled: bool | None = None
    allow_deletion: bool | None = None
    retain_days: int | None = Field(default=None, ge=1, le=36500)


class PolicyView(BaseModel):
    id: uuid.UUID
    name: str
    mode: str
    document_types: list[str]
    statuses: list[str]
    retain_days: int
    enabled: bool
    allow_deletion: bool
    last_evaluated_at: datetime | None
    last_deleted_count: int | None
    notes: str | None


class HealthCheck(BaseModel):
    name: str
    status: Literal["ok", "warn", "fail"]
    detail: str


class HealthView(BaseModel):
    status: Literal["ok", "degraded", "fail"]
    generated_at: datetime
    checks: list[HealthCheck]
    schedules: dict[str, int]
    jobs: dict[str, int]
    notifications: dict[str, int]
    integrations: dict[str, int]
    storage: dict[str, str | int | float]
    backup: dict[str, str | None]


def _notification_view(notification: Notification) -> NotificationView:
    return NotificationView(
        id=notification.id,
        category=notification.category,
        severity=notification.severity,
        title=notification.title,
        body=notification.body,
        status=notification.status,
        link_path=notification.link_path,
        recipient_role=notification.recipient_role,
        delivery_channel=notification.delivery_channel,
        delivery_status=notification.delivery_status,
        delivery_attempts=notification.delivery_attempts,
        delivered_at=notification.delivered_at,
        read_at=notification.read_at,
        acknowledged_at=notification.acknowledged_at,
        escalation_level=notification.escalation_level,
        created_at=notification.created_at,
    )


@router.get("/notifications", response_model=list[NotificationView])
def list_notifications(
    actor: NotificationReader,
    db: Annotated[Session, Depends(get_db)],
    unread_only: bool = False,
    category: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[NotificationView]:
    notification_service.ensure_default_rules(db, organization_id=actor.organization_id)
    db.commit()
    rows = notification_service.inbox(
        db,
        organization_id=actor.organization_id,
        unread_only=unread_only,
        category=category,
        limit=limit,
        offset=offset,
    )
    return [_notification_view(row) for row in rows]


@router.get("/notifications/summary", response_model=NotificationSummary)
def notification_summary(
    actor: NotificationReader, db: Annotated[Session, Depends(get_db)]
) -> NotificationSummary:
    org = actor.organization_id
    severity_counts = dict(
        db.execute(
            select(Notification.severity, func.count(Notification.id))
            .where(Notification.organization_id == org, Notification.read_at.is_(None))
            .group_by(Notification.severity)
        ).all()
    )
    category_counts = dict(
        db.execute(
            select(Notification.category, func.count(Notification.id))
            .where(Notification.organization_id == org)
            .group_by(Notification.category)
        ).all()
    )
    delivery_counts = dict(
        db.execute(
            select(Notification.delivery_status, func.count(Notification.id))
            .where(Notification.organization_id == org)
            .group_by(Notification.delivery_status)
        ).all()
    )
    return NotificationSummary(
        unread=notification_service.unread_count(db, organization_id=org),
        by_severity={severity: int(severity_counts.get(severity, 0)) for severity in SEVERITIES},
        by_category={key: int(value) for key, value in category_counts.items()},
        delivery={key: int(value) for key, value in delivery_counts.items()},
    )


@router.post("/notifications/read-all")
def read_all_notifications(
    actor: NotificationReader,
    db: Annotated[Session, Depends(get_db)],
    category: str | None = None,
) -> dict:
    """Mark every unread notification of the organization (optionally one category) as read."""
    marked = notification_service.mark_all_read(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        category=category,
    )
    db.commit()
    return {
        "marked_read": marked,
        "category": category,
        "unread": notification_service.unread_count(db, organization_id=actor.organization_id),
    }


@router.post("/notifications/{notification_id}/read", response_model=NotificationView)
def read_notification(
    notification_id: uuid.UUID,
    actor: NotificationReader,
    db: Annotated[Session, Depends(get_db)],
) -> NotificationView:
    try:
        notification = notification_service.mark_read(
            db,
            organization_id=actor.organization_id,
            notification_id=notification_id,
            actor_id=actor.id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="notification not found") from exc
    db.commit()
    return _notification_view(notification)


@router.post("/notifications/{notification_id}/acknowledge", response_model=NotificationView)
def acknowledge_notification(
    notification_id: uuid.UUID,
    actor: NotificationManager,
    db: Annotated[Session, Depends(get_db)],
) -> NotificationView:
    try:
        notification = notification_service.acknowledge(
            db,
            organization_id=actor.organization_id,
            notification_id=notification_id,
            actor_id=actor.id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="notification not found") from exc
    db.commit()
    return _notification_view(notification)


def _rule_view(rule: NotificationRule) -> RuleView:
    return RuleView(
        id=rule.id,
        category=rule.category,
        min_severity=rule.min_severity,
        channel=rule.channel,
        recipient_role=rule.recipient_role,
        enabled=rule.enabled,
        escalate_after_minutes=rule.escalate_after_minutes,
    )


@router.get("/notifications/rules", response_model=list[RuleView])
def list_rules(
    actor: NotificationManager, db: Annotated[Session, Depends(get_db)]
) -> list[RuleView]:
    notification_service.ensure_default_rules(db, organization_id=actor.organization_id)
    db.commit()
    rules = db.scalars(
        select(NotificationRule)
        .where(NotificationRule.organization_id == actor.organization_id)
        .order_by(NotificationRule.category)
    ).all()
    return [_rule_view(rule) for rule in rules]


@router.put("/notifications/rules/{category}", response_model=RuleView)
def update_rule(
    category: str,
    payload: RuleUpdate,
    actor: NotificationManager,
    db: Annotated[Session, Depends(get_db)],
) -> RuleView:
    notification_service.ensure_default_rules(db, organization_id=actor.organization_id)
    rule = db.scalar(
        select(NotificationRule).where(
            NotificationRule.organization_id == actor.organization_id,
            NotificationRule.category == category,
        )
    )
    if rule is None:
        raise HTTPException(status_code=404, detail="notification rule not found")
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(rule, field, value)
    db.commit()
    return _rule_view(rule)


@router.post("/notifications/dispatch")
def dispatch_notifications(
    actor: OperationsManager, db: Annotated[Session, Depends(get_db)]
) -> dict:
    summary = delivery_service.dispatch_pending(db, organization_id=actor.organization_id)
    db.commit()
    return summary


def _task_view(task: ScheduledTask) -> TaskView:
    return TaskView(
        id=task.id,
        kind=task.kind,
        name=task.name,
        interval_seconds=task.interval_seconds,
        enabled=task.enabled,
        next_run_at=task.next_run_at,
        last_run_at=task.last_run_at,
        last_outcome=task.last_outcome,
        last_error=task.last_error,
        max_attempts=task.max_attempts,
        timeout_seconds=task.timeout_seconds,
    )


def _job_view(job: BackgroundJob) -> JobView:
    return JobView(
        id=job.id,
        kind=job.kind,
        status=job.status,
        trigger=job.trigger,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        available_at=job.available_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        duration_ms=job.duration_ms,
        error_code=job.error_code,
        error_message=job.error_message,
        result=job.result or {},
        scheduled_task_id=job.scheduled_task_id,
    )


@router.get("/operations/tasks", response_model=list[TaskView])
def list_tasks(actor: OperationsReader, db: Annotated[Session, Depends(get_db)]) -> list[TaskView]:
    scheduler_service.ensure_default_tasks(db, organization_id=actor.organization_id)
    db.commit()
    tasks = db.scalars(
        select(ScheduledTask)
        .where(ScheduledTask.organization_id == actor.organization_id)
        .order_by(ScheduledTask.kind)
    ).all()
    return [_task_view(task) for task in tasks]


@router.patch("/operations/tasks/{task_id}", response_model=TaskView)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    actor: OperationsManager,
    db: Annotated[Session, Depends(get_db)],
) -> TaskView:
    task = db.scalar(
        select(ScheduledTask).where(
            ScheduledTask.organization_id == actor.organization_id, ScheduledTask.id == task_id
        )
    )
    if task is None:
        raise HTTPException(status_code=404, detail="scheduled task not found")
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(task, field, value)
    db.commit()
    return _task_view(task)


@router.post("/operations/tasks/{task_id}/run", response_model=JobView)
def run_task_now(
    task_id: uuid.UUID,
    actor: OperationsManager,
    db: Annotated[Session, Depends(get_db)],
) -> JobView:
    task = db.scalar(
        select(ScheduledTask).where(
            ScheduledTask.organization_id == actor.organization_id, ScheduledTask.id == task_id
        )
    )
    if task is None:
        raise HTTPException(status_code=404, detail="scheduled task not found")
    job = enqueue_manual_job(
        db,
        organization_id=actor.organization_id,
        kind=task.kind,
        actor_id=actor.id,
        payload={"requested_from": str(task.id)},
    )
    task.last_run_at = datetime.now(UTC)
    db.commit()
    claimed = scheduler_service.claim_jobs(
        db, worker_id=f"api:{actor.id}", limit=1, now=datetime.now(UTC)
    )
    for claimed_job in claimed:
        if claimed_job.id == job.id:
            scheduler_service.execute_job(db, claimed_job, timeout_seconds=task.timeout_seconds)
    db.commit()
    db.refresh(job)
    task.last_outcome = job.status
    task.last_error = job.error_message
    db.commit()
    return _job_view(job)


@router.get("/operations/jobs", response_model=list[JobView])
def list_jobs(
    actor: OperationsReader,
    db: Annotated[Session, Depends(get_db)],
    status: str | None = Query(
        default=None, pattern="^(pending|running|succeeded|failed|dead_letter)$"
    ),
    kind: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[JobView]:
    query = select(BackgroundJob).where(BackgroundJob.organization_id == actor.organization_id)
    if status:
        query = query.where(BackgroundJob.status == status)
    if kind:
        query = query.where(BackgroundJob.kind == kind)
    jobs = db.scalars(query.order_by(BackgroundJob.created_at.desc()).limit(limit)).all()
    return [_job_view(job) for job in jobs]


@router.post("/operations/jobs/{job_id}/retry", response_model=JobView)
def retry_background_job(
    job_id: uuid.UUID,
    actor: OperationsManager,
    db: Annotated[Session, Depends(get_db)],
) -> JobView:
    job = db.scalar(
        select(BackgroundJob).where(
            BackgroundJob.organization_id == actor.organization_id, BackgroundJob.id == job_id
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    try:
        scheduler_service.retry_job(db, job=job)
    except scheduler_service.JobError as exc:
        raise HTTPException(status_code=409, detail=f"{exc.code}: {exc.message}") from exc
    db.commit()
    return _job_view(job)


@router.get("/operations/jobs/summary")
def jobs_summary(actor: OperationsReader, db: Annotated[Session, Depends(get_db)]) -> dict:
    rows = db.execute(
        select(BackgroundJob.status, func.count(BackgroundJob.id))
        .where(BackgroundJob.organization_id == actor.organization_id)
        .group_by(BackgroundJob.status)
    ).all()
    counts = {status: int(count) for status, count in rows}
    dead_letters = db.scalars(
        select(BackgroundJob)
        .where(
            BackgroundJob.organization_id == actor.organization_id,
            BackgroundJob.status == "dead_letter",
        )
        .order_by(BackgroundJob.dead_lettered_at.desc())
        .limit(10)
    ).all()
    return {
        "counts": counts,
        "dead_letters": [_job_view(job).model_dump(mode="json") for job in dead_letters],
    }


def _policy_view(policy: RetentionPolicy) -> PolicyView:
    return PolicyView(
        id=policy.id,
        name=policy.name,
        mode=policy.mode,
        document_types=policy.document_types or [],
        statuses=policy.statuses or [],
        retain_days=policy.retain_days,
        enabled=policy.enabled,
        allow_deletion=policy.allow_deletion,
        last_evaluated_at=policy.last_evaluated_at,
        last_deleted_count=policy.last_deleted_count,
        notes=policy.notes,
    )


@router.get("/operations/retention/policies", response_model=list[PolicyView])
def list_policies(
    actor: RetentionReader, db: Annotated[Session, Depends(get_db)]
) -> list[PolicyView]:
    policies = db.scalars(
        select(RetentionPolicy)
        .where(RetentionPolicy.organization_id == actor.organization_id)
        .order_by(RetentionPolicy.name)
    ).all()
    return [_policy_view(policy) for policy in policies]


@router.post("/operations/retention/policies", response_model=PolicyView)
def create_policy(
    payload: PolicyCreate,
    actor: RetentionManager,
    db: Annotated[Session, Depends(get_db)],
) -> PolicyView:
    try:
        policy = retention_service.create_policy(
            db,
            organization_id=actor.organization_id,
            name=payload.name,
            retain_days=payload.retain_days,
            mode=payload.mode,
            document_types=payload.document_types,
            statuses=payload.statuses,
            actor_id=actor.id,
            notes=payload.notes,
        )
    except retention_service.RetentionError as exc:
        raise HTTPException(status_code=409, detail=f"{exc.code}: {exc.message}") from exc
    db.commit()
    return _policy_view(policy)


@router.patch("/operations/retention/policies/{policy_id}", response_model=PolicyView)
def update_retention_policy(
    policy_id: uuid.UUID,
    payload: PolicyUpdate,
    actor: RetentionManager,
    db: Annotated[Session, Depends(get_db)],
) -> PolicyView:
    policy = db.scalar(
        select(RetentionPolicy).where(
            RetentionPolicy.organization_id == actor.organization_id,
            RetentionPolicy.id == policy_id,
        )
    )
    if policy is None:
        raise HTTPException(status_code=404, detail="retention policy not found")
    try:
        retention_service.update_policy(
            db,
            policy=policy,
            enabled=payload.enabled,
            allow_deletion=payload.allow_deletion,
            retain_days=payload.retain_days,
            actor_id=actor.id,
        )
    except retention_service.RetentionError as exc:
        raise HTTPException(status_code=409, detail=f"{exc.code}: {exc.message}") from exc
    db.commit()
    return _policy_view(policy)


@router.post("/operations/retention/policies/{policy_id}/evaluate")
def evaluate_retention_policy(
    policy_id: uuid.UUID,
    actor: RetentionManager,
    db: Annotated[Session, Depends(get_db)],
    dry_run: bool = True,
) -> dict:
    policy = db.scalar(
        select(RetentionPolicy).where(
            RetentionPolicy.organization_id == actor.organization_id,
            RetentionPolicy.id == policy_id,
        )
    )
    if policy is None:
        raise HTTPException(status_code=404, detail="retention policy not found")
    if not dry_run and not policy.allow_deletion:
        raise HTTPException(
            status_code=409, detail="destructive retention is not enabled for this policy"
        )
    result = retention_service.evaluate(db, policy=policy, dry_run=dry_run, actor_id=actor.id)
    db.commit()
    return result


@router.post("/operations/documents/{document_id}/hold")
def set_document_hold(
    document_id: uuid.UUID,
    actor: RetentionManager,
    db: Annotated[Session, Depends(get_db)],
    hold: bool = True,
    reason: str | None = Query(default=None, max_length=200),
) -> dict:
    document = db.scalar(
        select(Document).where(
            Document.organization_id == actor.organization_id, Document.id == document_id
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="document not found")
    retention_service.set_hold(db, document=document, hold=hold, actor_id=actor.id, reason=reason)
    db.commit()
    return {"document_id": str(document.id), "retention_hold": document.retention_hold}


@router.get("/operations/health", response_model=HealthView)
def system_health(actor: OperationsReader, db: Annotated[Session, Depends(get_db)]) -> HealthView:
    settings = get_settings()
    org = actor.organization_id
    moment = datetime.now(UTC)
    checks: list[HealthCheck] = []

    schedules = db.scalars(select(ScheduledTask).where(ScheduledTask.organization_id == org)).all()
    enabled_schedules = [task for task in schedules if task.enabled]
    overdue = [
        task.name
        for task in enabled_schedules
        if (moment - task.next_run_at).total_seconds() > task.interval_seconds * 2
    ]
    checks.append(
        HealthCheck(
            name="scheduler",
            status="fail" if overdue else ("ok" if enabled_schedules else "warn"),
            detail=(
                f"{len(overdue)} overdue schedule(s): {', '.join(overdue[:3])}"
                if overdue
                else f"{len(enabled_schedules)} enabled schedule(s)"
            ),
        )
    )

    job_counts = {
        status: int(count)
        for status, count in db.execute(
            select(BackgroundJob.status, func.count(BackgroundJob.id))
            .where(BackgroundJob.organization_id == org)
            .group_by(BackgroundJob.status)
        ).all()
    }
    last_success = db.scalar(
        select(func.max(BackgroundJob.completed_at)).where(
            BackgroundJob.organization_id == org, BackgroundJob.status == "succeeded"
        )
    )
    worker_state = "ok"
    worker_detail = "idle, queue empty"
    pending_jobs = int(job_counts.get("pending", 0) + job_counts.get("running", 0))
    age_seconds = 0
    if last_success is not None:
        age_seconds = int((moment - last_success).total_seconds())
        worker_detail = f"idle, last job completed {age_seconds}s ago"
    threshold_seconds = 3 * max(settings.operations_poll_seconds, 5)
    if pending_jobs:
        if last_success is None:
            worker_state = "warn"
            worker_detail = f"{pending_jobs} job(s) pending, no completion recorded yet"
        elif age_seconds > threshold_seconds:
            worker_state = "warn"
            worker_detail = f"{pending_jobs} job(s) pending, last completion {age_seconds}s ago"
        else:
            worker_detail = f"{pending_jobs} job(s) pending, last completion {age_seconds}s ago"
    if not settings.operations_enabled:
        worker_state = "warn"
        worker_detail = "operations worker disabled by configuration"
    checks.append(HealthCheck(name="worker", status=worker_state, detail=worker_detail))

    dead_letters = job_counts.get("dead_letter", 0)
    checks.append(
        HealthCheck(
            name="jobs",
            status="fail" if dead_letters else ("warn" if job_counts.get("failed") else "ok"),
            detail=(
                f"pending={job_counts.get('pending', 0)} running={job_counts.get('running', 0)} "
                f"failed={job_counts.get('failed', 0)} dead_letter={dead_letters}"
            ),
        )
    )

    notification_counts = {
        status: int(count)
        for status, count in db.execute(
            select(Notification.delivery_status, func.count(Notification.id))
            .where(Notification.organization_id == org)
            .group_by(Notification.delivery_status)
        ).all()
    }
    unread = notification_service.unread_count(db, organization_id=org)
    notification_state = "ok"
    if notification_counts.get("dead_letter"):
        notification_state = "fail"
    elif notification_counts.get("failed"):
        notification_state = "warn"
    checks.append(
        HealthCheck(
            name="notifications",
            status=notification_state,
            detail=(
                f"unread={unread} delivered={notification_counts.get('delivered', 0)} "
                f"failed={notification_counts.get('failed', 0)} "
                f"dead_letter={notification_counts.get('dead_letter', 0)}"
            ),
        )
    )

    integrations = {
        state: int(count)
        for state, count in db.execute(
            select(IntegrationConnection.health_status, func.count(IntegrationConnection.id))
            .where(IntegrationConnection.organization_id == org)
            .group_by(IntegrationConnection.health_status)
        ).all()
    }
    integration_state = "ok"
    if integrations.get("error") or integrations.get("failing"):
        integration_state = "warn"
    checks.append(
        HealthCheck(
            name="integrations",
            status=integration_state,
            detail=", ".join(f"{state}={count}" for state, count in sorted(integrations.items()))
            or "no integration connections configured",
        )
    )

    root = Path(get_settings().document_root)
    storage: dict[str, str | int | float] = {"root": str(root), "exists": root.exists()}
    if root.exists():
        usage = shutil.disk_usage(root)
        storage.update(
            {
                "free_bytes": usage.free,
                "total_bytes": usage.total,
                "free_percent": round(usage.free / usage.total * 100, 2),
            }
        )
    storage_state = "ok"
    if not root.exists():
        storage_state = "fail"
    elif float(storage.get("free_percent", 100)) < 10:
        storage_state = "warn"
    checks.append(
        HealthCheck(
            name="storage",
            status=storage_state,
            detail=f"{storage.get('free_percent', 'unknown')}% free under {root}",
        )
    )

    backup: dict[str, str | None] = {"path": get_settings().backup_state_path, "taken_at": None}
    state_path = Path(get_settings().backup_state_path)
    if state_path.exists():
        try:
            import json

            payload = json.loads(state_path.read_text())
            backup["taken_at"] = payload.get("taken_at")
            backup["checksum"] = payload.get("manifest_sha256")
        except (ValueError, OSError):
            backup["taken_at"] = "unreadable"
    checks.append(
        HealthCheck(
            name="backup",
            status="ok" if backup.get("taken_at") else "warn",
            detail=f"last backup {backup.get('taken_at') or 'not recorded'}",
        )
    )

    statuses = {check.status for check in checks}
    overall: str = "fail" if "fail" in statuses else ("degraded" if "warn" in statuses else "ok")
    return HealthView(
        status=overall,
        generated_at=moment,
        checks=checks,
        schedules={
            "total": len(schedules),
            "enabled": len(enabled_schedules),
            "disabled": len(schedules) - len(enabled_schedules),
            "overdue": len(overdue),
        },
        jobs=job_counts,
        notifications={**notification_counts, "unread": unread},
        integrations=integrations,
        storage=storage,
        backup=backup,
    )


@router.get("/operations/export-storage")
def export_storage(actor: OperationsReader, db: Annotated[Session, Depends(get_db)]) -> dict:
    """Storage availability indicators for generated exports and document roots."""
    settings = get_settings()
    roots = {
        "documents": Path(settings.document_root),
        "exports": Path(settings.document_root).parent / "exports",
    }
    summary: dict[str, dict[str, str | int | float | bool]] = {}
    for name, root in roots.items():
        present = root.exists()
        summary[name] = {"path": str(root), "exists": present}
        if present:
            usage = shutil.disk_usage(root)
            summary[name]["free_bytes"] = usage.free
            summary[name]["free_percent"] = round(usage.free / usage.total * 100, 2)
            summary[name]["files"] = sum(1 for _ in root.rglob("*") if _.is_file())
    return {"roots": summary, "os_user": os.environ.get("USER", "unknown")}
