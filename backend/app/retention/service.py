"""Document retention: policy evaluation, dry runs, guarded deletion and audit."""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.documents.storage import get_storage
from backend.app.models import Document, RetentionEvent, RetentionPolicy
from backend.app.services.audit import record

DELETABLE_STATUSES = ("approved", "rejected", "processed", "archived", "failed")


class RetentionError(Exception):
    """Retention configuration or execution failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def expires_on(document: Document, policy: RetentionPolicy) -> date:
    anchor = (document.processed_at or document.created_at or datetime.now(UTC)).date()
    return anchor + timedelta(days=policy.retain_days)


def matching_documents(db: Session, *, policy: RetentionPolicy) -> list[Document]:
    query = select(Document).where(Document.organization_id == policy.organization_id)
    if policy.mode == "document_types" and policy.document_types:
        query = query.where(Document.document_type.in_(policy.document_types))
    if policy.mode == "statuses" and policy.statuses:
        query = query.where(Document.status.in_(policy.statuses))
    return list(db.scalars(query.order_by(Document.created_at)).all())


def evaluate(
    db: Session,
    *,
    policy: RetentionPolicy,
    dry_run: bool = True,
    today: date | None = None,
    actor_id: uuid.UUID | None = None,
) -> dict:
    """Evaluate one policy: record candidates, preserve holds and delete when authorized."""
    settings = get_settings()
    moment = datetime.now(UTC)
    current = today or moment.date()
    documents = matching_documents(db, policy=policy)
    candidates: list[Document] = []
    preserved = 0
    expired = 0
    deleted = 0
    failures: list[str] = []
    storage = get_storage()
    for document in documents:
        expiry = expires_on(document, policy)
        if document.retention_expires_on != expiry:
            document.retention_expires_on = expiry
            document.retention_policy_id = policy.id
        if expiry > current:
            continue
        expired += 1
        held = bool(document.retention_hold)
        if held:
            preserved += 1
            _event(
                db,
                policy=policy,
                document=document,
                action="preserved",
                expiry=expiry,
                reason="preservation hold active",
                dry_run=dry_run,
                detail={"status": document.status},
            )
            continue
        candidates.append(document)
        destructive = (
            not dry_run
            and policy.allow_deletion
            and policy.enabled
            and settings.retention_deletion_enabled
            and document.status in DELETABLE_STATUSES
        )
        if not destructive:
            reason = (
                "document status not eligible for deletion"
                if document.status not in DELETABLE_STATUSES
                else "destructive retention disabled"
            )
            _event(
                db,
                policy=policy,
                document=document,
                action="evaluated",
                expiry=expiry,
                reason=reason,
                dry_run=True,
                detail={"status": document.status},
            )
            continue
        storage_key = document.storage_key
        document_id = document.id
        document_status = document.status
        try:
            with db.begin_nested():
                db.delete(document)
                db.flush()
        except Exception:  # noqa: BLE001 - referenced documents are preserved, not orphaned
            document.status = "expired"
            _event(
                db,
                policy=policy,
                document=document,
                action="preserved",
                expiry=expiry,
                reason="referenced records prevent deletion",
                dry_run=False,
                detail={"status": document_status},
            )
            preserved += 1
            continue
        try:
            storage.delete(storage_key)
        except Exception as exc:  # noqa: BLE001 - surface storage problems as failures
            failures.append(f"{document_id}: storage deletion {type(exc).__name__}")
            continue
        _event(
            db,
            policy=policy,
            document_id=document_id,
            action="deleted",
            expiry=expiry,
            reason="retention period elapsed",
            dry_run=False,
            detail={"status": document_status},
        )
        record(
            db,
            organization_id=policy.organization_id,
            actor_id=actor_id,
            action="document.retention_deleted",
            entity_type="document",
            entity_id=document_id,
            correlation_id="retention",
            outcome="success",
            metadata_safe={"policy_id": str(policy.id), "expiry": expiry.isoformat()},
        )
        deleted += 1
    policy.last_evaluated_at = moment
    policy.last_deleted_count = deleted
    db.flush()
    return {
        "policy": policy.name,
        "dry_run": dry_run,
        "evaluated": len(documents),
        "expired": expired,
        "candidates": len(candidates),
        "preserved": preserved,
        "deleted": deleted,
        "failures": failures,
    }


def run_scheduled_cleanup(
    db: Session, *, organization_id: uuid.UUID, today: date | None = None
) -> dict:
    """Evaluate every enabled policy for an organization from the background worker."""
    policies = db.scalars(
        select(RetentionPolicy).where(
            RetentionPolicy.organization_id == organization_id,
            RetentionPolicy.enabled.is_(True),
        )
    ).all()
    results = [evaluate(db, policy=policy, dry_run=False, today=today) for policy in policies]
    return {
        "policies": len(policies),
        "deleted": sum(result["deleted"] for result in results),
        "results": results,
    }


def create_policy(
    db: Session,
    *,
    organization_id: uuid.UUID,
    name: str,
    retain_days: int,
    mode: str = "document_types",
    document_types: list[str] | None = None,
    statuses: list[str] | None = None,
    actor_id: uuid.UUID | None = None,
    notes: str | None = None,
) -> RetentionPolicy:
    """Create a retention policy; destructive deletion stays disabled until configured."""
    if retain_days < 1:
        raise RetentionError("invalid_retention", "retain_days must be at least 1")
    if mode not in {"document_types", "statuses", "all"}:
        raise RetentionError("invalid_retention", f"unsupported mode {mode}")
    if db.scalar(
        select(RetentionPolicy).where(
            RetentionPolicy.organization_id == organization_id, RetentionPolicy.name == name
        )
    ):
        raise RetentionError("duplicate_policy", f"retention policy {name} already exists")
    policy = RetentionPolicy(
        organization_id=organization_id,
        name=name[:120],
        mode=mode,
        document_types=document_types or [],
        statuses=statuses or [],
        retain_days=retain_days,
        enabled=False,
        allow_deletion=False,
        notes=(notes or None) and notes[:500],
        created_by_id=actor_id,
    )
    db.add(policy)
    db.flush()
    record(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="retention.policy_created",
        entity_type="retention_policy",
        entity_id=policy.id,
        correlation_id="retention",
        outcome="success",
        metadata_safe={"retain_days": retain_days, "mode": mode},
    )
    return policy


def update_policy(
    db: Session,
    *,
    policy: RetentionPolicy,
    enabled: bool | None = None,
    allow_deletion: bool | None = None,
    retain_days: int | None = None,
    actor_id: uuid.UUID | None = None,
) -> RetentionPolicy:
    """Adjust policy activation; destructive deletion also needs the runtime flag."""
    if retain_days is not None:
        if retain_days < 1:
            raise RetentionError("invalid_retention", "retain_days must be at least 1")
        policy.retain_days = retain_days
    if enabled is not None:
        policy.enabled = enabled
    if allow_deletion is not None:
        policy.allow_deletion = allow_deletion and get_settings().retention_deletion_enabled
    record(
        db,
        organization_id=policy.organization_id,
        actor_id=actor_id,
        action="retention.policy_updated",
        entity_type="retention_policy",
        entity_id=policy.id,
        correlation_id="retention",
        outcome="success",
        metadata_safe={
            "enabled": policy.enabled,
            "allow_deletion": policy.allow_deletion,
            "retain_days": policy.retain_days,
        },
    )
    db.flush()
    return policy


def set_hold(
    db: Session,
    *,
    document: Document,
    hold: bool,
    actor_id: uuid.UUID | None,
    reason: str | None = None,
) -> Document:
    """Apply or release a preservation hold for one document."""
    document.retention_hold = hold
    record(
        db,
        organization_id=document.organization_id,
        actor_id=actor_id,
        action="document.retention_hold" if hold else "document.retention_hold_released",
        entity_type="document",
        entity_id=document.id,
        correlation_id="retention",
        outcome="success",
        metadata_safe={"reason": (reason or "")[:200]},
    )
    db.flush()
    return document


def _event(
    db: Session,
    *,
    policy: RetentionPolicy,
    action: str,
    expiry: date,
    reason: str,
    dry_run: bool,
    detail: dict,
    document: Document | None = None,
    document_id: uuid.UUID | None = None,
) -> None:
    """Record the per-document outcome for dry runs and authorized deletions."""
    db.add(
        RetentionEvent(
            organization_id=policy.organization_id,
            policy_id=policy.id,
            document_id=document_id or (document.id if document else uuid.uuid4()),
            action=action,
            expires_on=expiry,
            reason=reason[:300],
            dry_run=dry_run,
            detail=detail,
        )
    )
