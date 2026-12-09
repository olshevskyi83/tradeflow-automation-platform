"""Append-only application audit writes in the caller's transaction."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from backend.app.models import AuditEvent


def record(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    correlation_id: str,
    outcome: str = "success",
    metadata_safe: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditEvent(
            organization_id=organization_id,
            actor_id=actor_id,
            actor_type="user" if actor_id else "system",
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            correlation_id=correlation_id,
            metadata_safe=metadata_safe or {},
        )
    )
