"""Unified notification publishing, inbox queries and escalation state."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import Notification, NotificationRule
from backend.app.services.audit import record

SEVERITIES = ("info", "low", "medium", "high", "critical")
SEVERITY_RANK = {severity: index for index, severity in enumerate(SEVERITIES)}
# Escalation is bounded: level 1 alerts the administrator, level 2 is the final escalation.
MAX_ESCALATION_LEVEL = 2
DEFAULT_RULES: dict[str, tuple[str, str, str | None, int]] = {
    "integration": ("medium", "in_app", None, 0),
    "logistics": ("medium", "in_app", None, 0),
    "procurement": ("medium", "in_app", None, 0),
    "erp": ("high", "in_app", "finance_manager", 30),
    "document": ("medium", "in_app", None, 0),
    "reporting": ("low", "in_app", None, 0),
    "operations": ("high", "smtp", "administrator", 15),
}


def ensure_default_rules(db: Session, *, organization_id: uuid.UUID) -> list[NotificationRule]:
    """Seed routing rules so notification configuration starts from a reviewable baseline."""
    existing = {
        rule.category
        for rule in db.scalars(
            select(NotificationRule).where(NotificationRule.organization_id == organization_id)
        ).all()
    }
    created: list[NotificationRule] = []
    for category, (severity, channel, role, escalate) in DEFAULT_RULES.items():
        if category in existing:
            continue
        rule = NotificationRule(
            organization_id=organization_id,
            category=category,
            min_severity=severity,
            channel=channel,
            recipient_role=role,
            enabled=True,
            escalate_after_minutes=escalate,
        )
        db.add(rule)
        created.append(rule)
    db.flush()
    return created


def resolve_rule(
    db: Session, *, organization_id: uuid.UUID, category: str
) -> NotificationRule | None:
    rule = db.scalar(
        select(NotificationRule).where(
            NotificationRule.organization_id == organization_id,
            NotificationRule.category == category,
            NotificationRule.enabled.is_(True),
        )
    )
    if rule is not None:
        return rule
    return db.scalar(
        select(NotificationRule).where(
            NotificationRule.organization_id == organization_id,
            NotificationRule.category == "*",
            NotificationRule.enabled.is_(True),
        )
    )


def publish(
    db: Session,
    *,
    organization_id: uuid.UUID,
    category: str,
    severity: str,
    title: str,
    body: str,
    dedupe_key: str,
    event_key: str | None = None,
    link_path: str | None = None,
    recipient_role: str | None = None,
    recipient_user_id: uuid.UUID | None = None,
    template_id: str = "default",
    payload: dict[str, Any] | None = None,
) -> tuple[Notification, bool]:
    """Create a notification once per dedupe key; returns (notification, created)."""
    if severity not in SEVERITY_RANK:
        raise ValueError(f"unknown severity {severity}")
    existing = db.scalar(
        select(Notification).where(
            Notification.organization_id == organization_id,
            Notification.dedupe_key == dedupe_key,
        )
    )
    if existing is not None:
        return existing, False
    rule = resolve_rule(db, organization_id=organization_id, category=category)
    if rule is None:
        ensure_default_rules(db, organization_id=organization_id)
        rule = resolve_rule(db, organization_id=organization_id, category=category)
    channel = rule.channel if rule else "in_app"
    role = recipient_role or (rule.recipient_role if rule else None) or "administrator"
    notification = Notification(
        organization_id=organization_id,
        event_key=(event_key or category)[:120],
        recipient_role=role[:100],
        template_id=template_id[:100],
        status="pending",
        category=category[:40],
        severity=severity,
        title=title[:200],
        body=body[:2000],
        link_path=(link_path or None) and link_path[:300],
        dedupe_key=dedupe_key[:250],
        recipient_user_id=recipient_user_id,
        delivery_channel=channel,
        delivery_status="pending" if channel == "smtp" else "skipped",
        escalation_level=0,
        payload=payload or {},
    )
    db.add(notification)
    db.flush()
    return notification, True


def operational_escalation(
    db: Session,
    *,
    organization_id: uuid.UUID,
    category: str,
    severity: str,
    title: str,
    body: str,
    dedupe_key: str,
    link_path: str | None = None,
    actor_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> Notification | None:
    """Publish an exception notification and audit it; failures must not break callers."""
    try:
        with db.begin_nested():
            notification, created = publish(
                db,
                organization_id=organization_id,
                category=category,
                severity=severity,
                title=title,
                body=body,
                dedupe_key=dedupe_key,
                link_path=link_path,
                payload=payload,
            )
            if created:
                record(
                    db,
                    organization_id=organization_id,
                    actor_id=actor_id,
                    action=f"notification.{notification.category}.{notification.severity}",
                    entity_type="notification",
                    entity_id=notification.id,
                    correlation_id="notifications",
                    outcome="success",
                    metadata_safe={
                        "dedupe_key": dedupe_key,
                        "channel": notification.delivery_channel,
                    },
                )
        return notification
    except Exception:  # noqa: BLE001 - escalation must not break the business transaction
        return None


def inbox(
    db: Session,
    *,
    organization_id: uuid.UUID,
    roles: list[str] | None = None,
    unread_only: bool = False,
    category: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[Notification]:
    query = select(Notification).where(Notification.organization_id == organization_id)
    if roles:
        query = query.where(Notification.recipient_role.in_(roles))
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if category:
        query = query.where(Notification.category == category)
    rows = db.scalars(
        query.order_by(Notification.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return list(rows)


def unread_count(db: Session, *, organization_id: uuid.UUID, roles: list[str] | None = None) -> int:
    query = select(func.count(Notification.id)).where(
        Notification.organization_id == organization_id,
        Notification.read_at.is_(None),
    )
    if roles:
        query = query.where(Notification.recipient_role.in_(roles))
    return int(db.scalar(query) or 0)


def mark_read(
    db: Session, *, organization_id: uuid.UUID, notification_id: uuid.UUID, actor_id: uuid.UUID
) -> Notification:
    notification = db.scalar(
        select(Notification).where(
            Notification.organization_id == organization_id,
            Notification.id == notification_id,
        )
    )
    if notification is None:
        raise LookupError("notification not found")
    notification.read_at = notification.read_at or datetime.now(UTC)
    notification.status = "read"
    record(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="notification.read",
        entity_type="notification",
        entity_id=notification.id,
        correlation_id="notifications",
        outcome="success",
        metadata_safe={},
    )
    db.flush()
    return notification


def mark_all_read(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID,
    category: str | None = None,
) -> int:
    """Mark unread notifications as read in one bounded, audited operation."""
    query = select(Notification).where(
        Notification.organization_id == organization_id,
        Notification.read_at.is_(None),
    )
    if category:
        query = query.where(Notification.category == category)
    rows = db.scalars(query).all()
    moment = datetime.now(UTC)
    for notification in rows:
        notification.read_at = moment
        notification.status = "read"
    record(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="notification.read_all",
        entity_type="notification",
        entity_id=None,
        correlation_id="notifications",
        outcome="success",
        metadata_safe={"count": len(rows), "category": category},
    )
    db.flush()
    return len(rows)


def acknowledge(
    db: Session, *, organization_id: uuid.UUID, notification_id: uuid.UUID, actor_id: uuid.UUID
) -> Notification:
    """Acknowledge an escalation and stop further escalation for that record."""
    notification = db.scalar(
        select(Notification).where(
            Notification.organization_id == organization_id,
            Notification.id == notification_id,
        )
    )
    if notification is None:
        raise LookupError("notification not found")
    moment = datetime.now(UTC)
    notification.acknowledged_at = moment
    notification.acknowledged_by_id = actor_id
    notification.read_at = notification.read_at or moment
    notification.status = "acknowledged"
    record(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="notification.acknowledged",
        entity_type="notification",
        entity_id=notification.id,
        correlation_id="notifications",
        outcome="success",
        metadata_safe={"escalation_level": notification.escalation_level},
    )
    db.flush()
    return notification


def due_for_escalation(
    db: Session,
    *,
    organization_id: uuid.UUID,
    now: datetime | None = None,
    escalation_minutes: int = 60,
) -> list[Notification]:
    """Unacknowledged source notifications past their escalation window.

    Escalation records are themselves notification rows; they must never become escalation
    candidates, otherwise each dispatch run would escalate the previous escalation and build
    unbounded "Escalation: Escalation: …" chains.
    """
    moment = now or datetime.now(UTC)
    threshold = moment - timedelta(minutes=escalation_minutes)
    return list(
        db.scalars(
            select(Notification).where(
                Notification.organization_id == organization_id,
                Notification.acknowledged_at.is_(None),
                Notification.severity.in_(("high", "critical")),
                Notification.created_at <= threshold,
                Notification.escalation_level < MAX_ESCALATION_LEVEL,
                Notification.payload["escalated_from"].astext.is_(None),
            )
        ).all()
    )
