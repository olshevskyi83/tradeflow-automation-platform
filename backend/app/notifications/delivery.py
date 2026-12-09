"""Notification delivery: recipient resolution, SMTP dispatch, retries and escalation."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import Notification, Role, User, UserRole
from backend.app.notifications import service as notifications
from backend.app.notifications.smtp import SmtpError, send_message
from backend.app.services.audit import record


def resolve_recipients(db: Session, notification: Notification) -> list[str]:
    """Resolve operator addresses for the notification's recipient role or user."""
    if notification.recipient_user_id is not None:
        user = db.get(User, notification.recipient_user_id)
        return [user.email] if user and user.active else []
    if notification.recipient_email:
        return [notification.recipient_email]
    role = db.scalar(
        select(Role).where(
            Role.organization_id == notification.organization_id,
            Role.name == notification.recipient_role,
        )
    )
    if role is None:
        return []
    rows = db.execute(
        select(User.email)
        .join(UserRole, UserRole.user_id == User.id)
        .where(
            User.organization_id == notification.organization_id,
            UserRole.role_id == role.id,
            User.active.is_(True),
        )
    ).all()
    return [row[0] for row in rows if row[0]]


def _escalate(db: Session, *, organization_id: uuid.UUID, now: datetime) -> int:
    settings = get_settings()
    escalated = 0
    for notification in notifications.due_for_escalation(
        db,
        organization_id=organization_id,
        now=now,
        escalation_minutes=settings.notification_escalation_minutes,
    ):
        level = min(notification.escalation_level + 1, notifications.MAX_ESCALATION_LEVEL)
        if level <= notification.escalation_level:
            continue
        root_id = notification.payload.get("escalated_from") or str(notification.id)
        notification.escalation_level = level
        escalation, created = notifications.publish(
            db,
            organization_id=organization_id,
            category=notification.category,
            severity="critical",
            title=f"Escalation: {notification.title}"[:200],
            body=(
                f"Unacknowledged {notification.severity} notification escalated to level {level}. "
                f"{notification.body}"
            )[:2000],
            dedupe_key=f"escalation:{root_id}:{level}",
            link_path=notification.link_path,
            recipient_role="administrator",
            payload={
                "escalated_from": str(notification.id),
                "escalation_root": root_id,
                "level": level,
            },
        )
        if created:
            # Keep the escalation inside the bounded chain so it is never escalated again.
            escalation.escalation_level = level
            escalated += 1
    db.flush()
    return escalated


def dispatch_pending(
    db: Session, *, organization_id: uuid.UUID, limit: int = 25, now: datetime | None = None
) -> dict:
    """Deliver pending SMTP notifications with bounded retries and dead-lettering."""
    settings = get_settings()
    moment = now or datetime.now(UTC)
    escalated = _escalate(db, organization_id=organization_id, now=moment)
    pending = db.scalars(
        select(Notification)
        .where(
            Notification.organization_id == organization_id,
            Notification.delivery_channel == "smtp",
            Notification.delivery_status.in_(("pending", "failed")),
        )
        .order_by(Notification.created_at)
        .limit(limit)
    ).all()
    delivered = failed = dead_lettered = skipped = 0
    for notification in pending:
        recipients = resolve_recipients(db, notification)
        if not recipients:
            notification.delivery_status = "skipped"
            notification.delivery_error = "no recipient with a deliverable address"
            skipped += 1
            continue
        notification.delivery_attempts += 1
        try:
            outcome = send_message(
                recipients=recipients,
                subject=f"[TradeFlow {notification.severity.upper()}] {notification.title}",
                body=(
                    f"{notification.body}\n\nCategory: {notification.category}\n"
                    f"Link: {notification.link_path or 'n/a'}\n"
                    f"Notification: {notification.id}\n"
                ),
                settings=settings,
            )
        except SmtpError as exc:
            notification.delivery_error = f"{exc.code}: {exc.message}"[:500]
            terminal = (
                not exc.retryable or notification.delivery_attempts >= settings.smtp_max_attempts
            )
            notification.delivery_status = "dead_letter" if terminal else "failed"
            if terminal:
                dead_lettered += 1
            else:
                failed += 1
            record(
                db,
                organization_id=organization_id,
                actor_id=None,
                action="notification.delivery_failed",
                entity_type="notification",
                entity_id=notification.id,
                correlation_id="notifications",
                outcome="failure",
                metadata_safe={"code": exc.code, "attempts": notification.delivery_attempts},
            )
            continue
        notification.delivery_status = "delivered"
        notification.delivered_at = moment
        notification.delivery_error = None
        notification.status = "delivered"
        notification.payload = {**(notification.payload or {}), "smtp": outcome}
        delivered += 1
        record(
            db,
            organization_id=organization_id,
            actor_id=None,
            action="notification.delivered",
            entity_type="notification",
            entity_id=notification.id,
            correlation_id="notifications",
            outcome="success",
            metadata_safe={
                "recipients": len(outcome["accepted"]),
                "blocked": len(outcome["blocked"]),
            },
        )
    db.flush()
    return {
        "escalated": escalated,
        "candidates": len(pending),
        "delivered": delivered,
        "retry_scheduled": failed,
        "dead_lettered": dead_lettered,
        "skipped": skipped,
        "smtp_enabled": settings.smtp_enabled,
    }
