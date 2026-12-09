"""Procurement discrepancy creation and authorized resolution."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import ProcurementDiscrepancy, PurchaseOrder
from backend.app.procurement.orders import OrderError
from backend.app.procurement.service import audit, utc_now

RESOLUTION_ACTIONS = {
    "accept_supplier_change": "accepted",
    "reject_supplier_change": "rejected",
    "request_clarification": "clarification",
    "create_amendment": "amendment_required",
    "escalate": "escalated",
    "cancel_order": "cancelled",
}


def raise_discrepancy(
    db: Session,
    *,
    order: PurchaseOrder,
    category: str,
    severity: str,
    original: dict[str, Any] | None = None,
    confirmed: dict[str, Any] | None = None,
    supplier_sku: str | None = None,
    line_id: uuid.UUID | None = None,
    confirmation_id: uuid.UUID | None = None,
    difference: Decimal | None = None,
    requires_reapproval: bool = False,
) -> ProcurementDiscrepancy | None:
    """Insert a discrepancy once; repeated detection never duplicates it."""
    key = (
        f"{order.id}:{category}:{supplier_sku or 'order'}:"
        f"{sorted((original or {}).items())!r}:{sorted((confirmed or {}).items())!r}"
    )[:250]
    existing = db.scalar(
        select(ProcurementDiscrepancy).where(
            ProcurementDiscrepancy.organization_id == order.organization_id,
            ProcurementDiscrepancy.dedupe_key == key,
        )
    )
    if existing is not None:
        return None
    discrepancy = ProcurementDiscrepancy(
        organization_id=order.organization_id,
        order_id=order.id,
        order_line_id=line_id,
        confirmation_id=confirmation_id,
        supplier_sku=supplier_sku,
        category=category,
        severity=severity,
        original_value=original or {},
        confirmed_value=confirmed or {},
        difference_amount=difference,
        currency_code=order.currency_code,
        requires_reapproval=requires_reapproval,
        status="open",
        dedupe_key=key,
    )
    db.add(discrepancy)
    db.flush()
    from backend.app.notifications.service import operational_escalation

    operational_escalation(
        db,
        organization_id=order.organization_id,
        category="procurement",
        severity=severity if severity in {"high", "critical"} else "medium",
        title=f"Procurement discrepancy: {category}",
        body=(
            f"Supplier confirmation for order {order.order_number} raised {category} "
            f"({severity}) and requires review."
        ),
        dedupe_key=f"procurement_discrepancy:{discrepancy.id}",
        link_path=f"/procurement/orders/{order.id}",
        payload={"order_id": str(order.id), "category": category},
    )
    return discrepancy


def resolve_discrepancy(
    db: Session,
    *,
    discrepancy: ProcurementDiscrepancy,
    action: str,
    comment: str | None,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> ProcurementDiscrepancy:
    """Apply an authorized resolution action and record it in the audit trail."""
    if action not in RESOLUTION_ACTIONS:
        raise OrderError(
            "invalid_resolution", f"resolution action must be one of {sorted(RESOLUTION_ACTIONS)}"
        )
    if discrepancy.status != "open":
        raise OrderError("already_resolved", f"discrepancy is {discrepancy.status}")
    if (
        action in {"accept_supplier_change", "reject_supplier_change", "create_amendment"}
        and not (comment or "").strip()
    ):
        raise OrderError("comment_required", "this resolution action requires a comment")
    discrepancy.status = RESOLUTION_ACTIONS[action]
    discrepancy.resolution_action = action
    discrepancy.review_comment = (comment or "")[:1000] or None
    discrepancy.resolved_by_id = actor_id
    discrepancy.resolved_at = utc_now()
    db.flush()
    audit(
        db,
        organization_id=discrepancy.organization_id,
        actor_id=actor_id,
        action="procurement.discrepancy.resolved",
        entity_type="procurement_discrepancy",
        entity_id=discrepancy.id,
        correlation_id=correlation_id,
        metadata={
            "action": action,
            "category": discrepancy.category,
            "severity": discrepancy.severity,
            "requires_reapproval": discrepancy.requires_reapproval,
        },
    )
    return discrepancy


def open_discrepancies(db: Session, *, organization_id: uuid.UUID, order_id=None):
    query = select(ProcurementDiscrepancy).where(
        ProcurementDiscrepancy.organization_id == organization_id,
        ProcurementDiscrepancy.status == "open",
    )
    if order_id is not None:
        query = query.where(ProcurementDiscrepancy.order_id == order_id)
    return list(db.scalars(query.order_by(ProcurementDiscrepancy.detected_at.desc())).all())


def has_blocking(db: Session, *, order_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(ProcurementDiscrepancy.id).where(
                ProcurementDiscrepancy.order_id == order_id,
                ProcurementDiscrepancy.status == "open",
                ProcurementDiscrepancy.severity.in_(("high", "blocking")),
            )
        )
        is not None
    )
