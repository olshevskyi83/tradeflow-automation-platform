"""Purchase requests, purchase orders and the approval workflow."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import (
    ApprovalDecision,
    ApprovalPolicy,
    ApprovalRequest,
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderRevision,
    PurchaseRequest,
    PurchaseRequestLine,
    Supplier,
)
from backend.app.procurement import fx
from backend.app.procurement.financial import quantize_money, to_decimal
from backend.app.procurement.service import (
    apply_totals,
    audit,
    charge_amount,
    line_models,
    next_number,
    normalise_lines,
    order_snapshot,
    parse_date,
    utc_now,
)
from backend.app.procurement.state import (
    require_editable,
    require_transition,
)

SUPPORTED = {"USD", "HKD", "CNY", "EUR"}


class OrderError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _supplier_or_error(db: Session, organization_id: uuid.UUID, supplier_id: Any) -> Supplier:
    supplier = db.scalar(
        select(Supplier).where(
            Supplier.organization_id == organization_id, Supplier.id == supplier_id
        )
    )
    if supplier is None:
        raise OrderError("supplier_not_found", "supplier does not belong to this organization")
    if not supplier.active:
        raise OrderError("supplier_inactive", "supplier is not active")
    return supplier


def _product_or_error(db: Session, organization_id: uuid.UUID, product_id: Any) -> Product | None:
    if product_id in (None, ""):
        return None
    product = db.scalar(
        select(Product).where(Product.organization_id == organization_id, Product.id == product_id)
    )
    if product is None:
        raise OrderError("product_not_found", "product does not belong to this organization")
    return product


def create_request(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> PurchaseRequest:
    currency = str(payload.get("currency_code") or "").upper()
    if currency not in SUPPORTED:
        raise OrderError("unsupported_currency", "a supported currency is required")
    lines = payload.get("lines") or []
    if not lines:
        raise OrderError("empty_request", "a purchase request requires at least one line")
    request = PurchaseRequest(
        organization_id=organization_id,
        request_number=next_number(
            db, organization_id=organization_id, kind="request", prefix="PR"
        ),
        requested_by_id=payload.get("requested_by_id") or actor_id,
        created_by_id=actor_id,
        required_by=parse_date(payload.get("required_by")),
        priority=str(payload.get("priority") or "normal"),
        justification=payload.get("justification") or None,
        notes=payload.get("notes") or None,
        currency_code=currency,
        preferred_supplier_id=payload.get("preferred_supplier_id") or None,
        status="draft",
    )
    if request.preferred_supplier_id:
        _supplier_or_error(db, organization_id, request.preferred_supplier_id)
    db.add(request)
    db.flush()
    total = Decimal("0")
    for index, raw in enumerate(lines, start=1):
        product = _product_or_error(db, organization_id, raw.get("product_id"))
        quantity = to_decimal(raw.get("quantity"), field="quantity")
        if quantity <= 0:
            raise OrderError("invalid_quantity", "requested quantity must be greater than zero")
        price = to_decimal(raw.get("estimated_unit_price"), field="estimated_unit_price")
        if price < 0:
            raise OrderError("invalid_price", "estimated unit price must not be negative")
        amount = quantize_money(quantity * price, currency=currency)
        total += amount
        description = str(raw.get("description") or (product.description if product else ""))
        if not description:
            raise OrderError("missing_description", "line description is required")
        db.add(
            PurchaseRequestLine(
                organization_id=organization_id,
                request_id=request.id,
                line_number=index,
                product_id=product.id if product else None,
                description=description[:500],
                quantity=quantity,
                uom=str(raw.get("uom") or (product.unit if product else "PCS"))[:20],
                estimated_unit_price=price,
                line_amount=amount,
            )
        )
    request.estimated_total = quantize_money(total, currency=currency)
    audit(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="procurement.request.created",
        entity_type="purchase_request",
        entity_id=request.id,
        correlation_id=correlation_id,
        metadata={"request_number": request.request_number, "currency": currency},
    )
    db.flush()
    return request


def update_request(
    db: Session,
    *,
    request: PurchaseRequest,
    payload: dict[str, Any],
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> PurchaseRequest:
    if request.status != "draft":
        raise OrderError("request_locked", "only draft requests can be modified")
    for field_name in ("priority", "justification", "notes"):
        if field_name in payload:
            setattr(request, field_name, payload[field_name])
    if "required_by" in payload:
        request.required_by = parse_date(payload["required_by"])
    if payload.get("preferred_supplier_id"):
        _supplier_or_error(db, request.organization_id, payload["preferred_supplier_id"])
        request.preferred_supplier_id = payload["preferred_supplier_id"]
    audit(
        db,
        organization_id=request.organization_id,
        actor_id=actor_id,
        action="procurement.request.updated",
        entity_type="purchase_request",
        entity_id=request.id,
        correlation_id=correlation_id,
    )
    db.flush()
    return request


def submit_request(
    db: Session, *, request: PurchaseRequest, actor_id: uuid.UUID | None, correlation_id=None
) -> PurchaseRequest:
    if request.status != "draft":
        raise OrderError("invalid_request_state", "only draft requests can be submitted")
    request.status = "submitted"
    request.submitted_at = utc_now()
    audit(
        db,
        organization_id=request.organization_id,
        actor_id=actor_id,
        action="procurement.request.submitted",
        entity_type="purchase_request",
        entity_id=request.id,
        correlation_id=correlation_id,
    )
    db.flush()
    return request


def cancel_request(
    db: Session, *, request: PurchaseRequest, actor_id: uuid.UUID | None, correlation_id=None
) -> PurchaseRequest:
    if request.status in {"converted", "cancelled"}:
        raise OrderError("invalid_request_state", "request cannot be cancelled")
    request.status = "cancelled"
    audit(
        db,
        organization_id=request.organization_id,
        actor_id=actor_id,
        action="procurement.request.cancelled",
        entity_type="purchase_request",
        entity_id=request.id,
        correlation_id=correlation_id,
    )
    db.flush()
    return request


# --------------------------------------------------------------------------- purchase orders


def create_order(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> PurchaseOrder:
    currency = str(payload.get("currency_code") or "").upper()
    if currency not in SUPPORTED:
        raise OrderError("unsupported_currency", "a supported currency is required")
    supplier = _supplier_or_error(db, organization_id, payload.get("supplier_id"))
    request_id = payload.get("purchase_request_id") or None
    if request_id:
        request = db.scalar(
            select(PurchaseRequest).where(
                PurchaseRequest.organization_id == organization_id,
                PurchaseRequest.id == request_id,
            )
        )
        if request is None:
            raise OrderError("request_not_found", "purchase request not found")
        if request.status == "cancelled":
            raise OrderError("request_cancelled", "purchase request is cancelled")
    order = PurchaseOrder(
        organization_id=organization_id,
        order_number=next_number(db, organization_id=organization_id, kind="order", prefix="PO"),
        supplier_id=supplier.id,
        purchase_request_id=request_id,
        buyer_id=payload.get("buyer_id") or actor_id,
        created_by_id=actor_id,
        order_date=parse_date(payload.get("order_date")) or utc_now().date(),
        requested_delivery_date=parse_date(payload.get("requested_delivery_date")),
        currency_code=currency,
        payment_terms=(payload.get("payment_terms") or None),
        incoterms=(payload.get("incoterms") or None),
        shipping_destination=(payload.get("shipping_destination") or None),
        internal_notes=(payload.get("internal_notes") or None),
        supplier_notes=(payload.get("supplier_notes") or None),
        status="draft",
        revision=1,
    )
    db.add(order)
    db.flush()
    prepared = normalise_lines(payload.get("lines") or [])
    apply_totals(order, prepared, charge_amount(payload))
    db.add_all(line_models(order, prepared))
    db.flush()
    audit(
        db,
        organization_id=organization_id,
        actor_id=actor_id,
        action="procurement.order.created",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={
            "order_number": order.order_number,
            "currency": currency,
            "total": str(order.total_amount),
        },
    )
    return order


def update_order(
    db: Session,
    *,
    order: PurchaseOrder,
    payload: dict[str, Any],
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> PurchaseOrder:
    require_editable(order.status)
    for field_name in (
        "payment_terms",
        "incoterms",
        "shipping_destination",
        "internal_notes",
        "supplier_notes",
    ):
        if field_name in payload:
            setattr(order, field_name, payload[field_name])
    if "requested_delivery_date" in payload:
        order.requested_delivery_date = parse_date(payload["requested_delivery_date"])
    if "supplier_id" in payload and payload["supplier_id"]:
        supplier = _supplier_or_error(db, order.organization_id, payload["supplier_id"])
        order.supplier_id = supplier.id
    lines_changed = False
    if payload.get("lines"):
        prepared = normalise_lines(payload["lines"])
        apply_totals(order, prepared, charge_amount(payload))
        db.query(PurchaseOrderLine).filter(
            PurchaseOrderLine.organization_id == order.organization_id,
            PurchaseOrderLine.order_id == order.id,
        ).delete(synchronize_session=False)
        db.flush()
        db.add_all(line_models(order, prepared))
        lines_changed = True
    elif "charges" in payload:
        existing = db.scalars(
            select(PurchaseOrderLine)
            .where(
                PurchaseOrderLine.organization_id == order.organization_id,
                PurchaseOrderLine.order_id == order.id,
            )
            .order_by(PurchaseOrderLine.line_number)
        ).all()
        prepared = [
            {
                "line_number": line.line_number,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "discount_percent": line.discount_percent,
            }
            for line in existing
        ]
        apply_totals(order, prepared, charge_amount(payload))
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.updated",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={"lines_replaced": lines_changed, "total": str(order.total_amount)},
    )
    db.flush()
    return order


def order_lines(db: Session, order: PurchaseOrder) -> list[PurchaseOrderLine]:
    return list(
        db.scalars(
            select(PurchaseOrderLine)
            .where(
                PurchaseOrderLine.organization_id == order.organization_id,
                PurchaseOrderLine.order_id == order.id,
            )
            .order_by(PurchaseOrderLine.line_number)
        ).all()
    )


def validate_order(db: Session, order: PurchaseOrder) -> dict[str, Any]:
    """Server-side validation of financial totals and commercial terms before approval."""
    lines = order_lines(db, order)
    if not lines:
        raise OrderError("empty_order", "purchase order has no lines")
    issues: list[dict[str, Any]] = []
    subtotal = Decimal("0")
    discount_total = Decimal("0")
    for line in lines:
        expected = quantize_money(
            line.quantity * line.unit_price - line.discount_amount, currency=order.currency_code
        )
        if expected != quantize_money(line.line_amount, currency=order.currency_code):
            issues.append(
                {
                    "code": "line_total_mismatch",
                    "line_number": line.line_number,
                    "expected": str(expected),
                    "stored": str(line.line_amount),
                }
            )
        subtotal += quantize_money(line.quantity * line.unit_price, currency=order.currency_code)
        discount_total += line.discount_amount
        if line.quantity <= 0:
            issues.append({"code": "invalid_quantity", "line_number": line.line_number})
        if line.unit_price < 0:
            issues.append({"code": "invalid_price", "line_number": line.line_number})
    expected_total = quantize_money(
        subtotal - discount_total + order.charges_total, currency=order.currency_code
    )
    if expected_total != quantize_money(order.total_amount, currency=order.currency_code):
        issues.append(
            {
                "code": "order_total_mismatch",
                "expected": str(expected_total),
                "stored": str(order.total_amount),
            }
        )
    if quantize_money(order.subtotal, currency=order.currency_code) != quantize_money(
        subtotal, currency=order.currency_code
    ):
        issues.append({"code": "subtotal_mismatch", "expected": str(subtotal)})
    supplier = _supplier_or_error(db, order.organization_id, order.supplier_id)
    if supplier.currency_code != order.currency_code:
        issues.append(
            {
                "code": "currency_not_supplier_default",
                "expected": supplier.currency_code,
                "actual": order.currency_code,
                "severity": "warning",
            }
        )
    for line in lines:
        if line.supplier_sku is None and line.product_id is not None:
            issues.append(
                {
                    "code": "missing_supplier_sku",
                    "line_number": line.line_number,
                    "severity": "warning",
                }
            )
    return {
        "valid": not [issue for issue in issues if issue.get("severity") != "warning"],
        "issues": issues,
        "totals": {
            "subtotal": str(order.subtotal),
            "discount_total": str(order.discount_total),
            "charges_total": str(order.charges_total),
            "total_amount": str(order.total_amount),
        },
        "currency": order.currency_code,
    }


def resolve_policy(
    db: Session, *, organization_id: uuid.UUID, amount: Decimal, currency: str, on_date
) -> ApprovalPolicy | None:
    """Select the highest-priority active policy covering the normalised order value."""
    settings = get_settings()
    base_currency = settings.procurement_base_currency
    normalized = amount
    if currency != base_currency:
        try:
            normalized, _resolution = fx.convert(
                db, amount=amount, base=currency, quote=base_currency, on_date=on_date
            )
        except fx.FxError:
            normalized = amount
    policies = db.scalars(
        select(ApprovalPolicy)
        .where(
            ApprovalPolicy.organization_id == organization_id,
            ApprovalPolicy.active.is_(True),
        )
        .order_by(ApprovalPolicy.priority)
    ).all()
    for policy in policies:
        if policy.min_amount <= normalized and (
            policy.max_amount is None or normalized <= policy.max_amount
        ):
            return policy
    return None


def _normalised_total(db: Session, order: PurchaseOrder) -> tuple[Decimal, dict[str, object]]:
    base_currency = get_settings().procurement_base_currency
    if order.currency_code == base_currency:
        return order.total_amount, {"path": "identity", "base": base_currency}
    try:
        converted, resolution = fx.convert(
            db,
            amount=order.total_amount,
            base=order.currency_code,
            quote=base_currency,
            on_date=order.order_date,
        )
    except fx.FxError as exc:
        raise OrderError(
            "missing_exchange_rate",
            f"approval requires a {order.currency_code}/{base_currency} rate: {exc.code}",
        ) from exc
    return converted, resolution.as_snapshot()


def submit_for_approval(
    db: Session,
    *,
    order: PurchaseOrder,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> ApprovalRequest:
    if order.status not in {"draft", "rejected", "discrepancy_detected"}:
        raise OrderError("invalid_order_state", "order cannot be submitted for approval")
    validation = validate_order(db, order)
    if not validation["valid"]:
        raise OrderError("validation_failed", "order failed financial validation")
    normalized, rate_snapshot = _normalised_total(db, order)
    order.base_currency = get_settings().procurement_base_currency
    order.normalized_total = normalized
    order.fx_rate_to_base = Decimal(str(rate_snapshot.get("rate", "1")))
    order.fx_rate_date = order.order_date
    policy = resolve_policy(
        db,
        organization_id=order.organization_id,
        amount=order.total_amount,
        currency=order.currency_code,
        on_date=order.order_date,
    )
    if policy is None:
        raise OrderError("no_approval_policy", "no active approval policy covers this amount")
    previous = order.status
    order.status = "pending_approval"
    approval = ApprovalRequest(
        organization_id=order.organization_id,
        order_id=order.id,
        policy_id=policy.id,
        order_revision=order.revision,
        status="pending",
        required_approvals=policy.required_approvals,
        approvals_count=0,
        requested_by_id=actor_id,
        policy_snapshot={
            "policy_id": str(policy.id),
            "name": policy.name,
            "required_role": policy.required_role,
            "required_approvals": policy.required_approvals,
            "enforce_separation": policy.enforce_separation,
            "min_amount": str(policy.min_amount),
            "max_amount": str(policy.max_amount) if policy.max_amount is not None else None,
            "normalized_amount": str(normalized),
            "base_currency": order.base_currency,
            "rate": rate_snapshot,
        },
    )
    db.add(approval)
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.submitted",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={
            "approval_request_id": str(approval.id),
            "policy": policy.name,
            "previous_status": previous,
            "normalized_total": str(normalized),
        },
    )
    return approval


def decide_approval(
    db: Session,
    *,
    approval: ApprovalRequest,
    actor_id: uuid.UUID,
    actor_roles: set[str],
    decision: str,
    comment: str | None,
    correlation_id: str | None = None,
) -> ApprovalRequest:
    """Record one approval decision under separation-of-duties and count rules."""
    settings = get_settings()
    locked = db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.organization_id == approval.organization_id,
            ApprovalRequest.id == approval.id,
        )
        .with_for_update()
    )
    if locked is None:
        raise OrderError("approval_not_found", "approval request not found")
    if locked.status != "pending":
        raise OrderError("approval_closed", f"approval request is {locked.status}")
    if decision not in {"approve", "reject"}:
        raise OrderError("invalid_decision", "decision must be approve or reject")
    if decision == "reject" and not (comment or "").strip():
        raise OrderError("comment_required", "a rejection comment is required")
    order = db.scalar(
        select(PurchaseOrder)
        .where(
            PurchaseOrder.organization_id == locked.organization_id,
            PurchaseOrder.id == locked.order_id,
        )
        .with_for_update()
    )
    if order is None:
        raise OrderError("order_not_found", "purchase order not found")
    snapshot = locked.policy_snapshot or {}
    required_role = snapshot.get("required_role")
    if required_role and required_role not in actor_roles:
        raise OrderError("approver_role_required", f"the {required_role} role is required")
    existing = db.scalar(
        select(ApprovalDecision).where(
            ApprovalDecision.organization_id == locked.organization_id,
            ApprovalDecision.approval_request_id == locked.id,
            ApprovalDecision.actor_id == actor_id,
        )
    )
    if existing is not None:
        raise OrderError("duplicate_decision", "this approver already decided")
    if (
        settings.procurement_prevent_self_approval
        and snapshot.get("enforce_separation", True)
        and actor_id in {order.created_by_id, locked.requested_by_id}
    ):
        raise OrderError(
            "self_approval_blocked", "the requester cannot approve their own purchase order"
        )
    db.add(
        ApprovalDecision(
            organization_id=locked.organization_id,
            approval_request_id=locked.id,
            actor_id=actor_id,
            actor_role=sorted(actor_roles)[0] if actor_roles else None,
            decision=decision,
            comment=comment,
            decided_at=utc_now(),
        )
    )
    if decision == "reject":
        locked.status = "rejected"
        locked.decided_at = utc_now()
        order.status = "rejected"
        order.rejected_at = utc_now()
    else:
        locked.approvals_count += 1
        if locked.approvals_count >= locked.required_approvals:
            locked.status = "approved"
            locked.decided_at = utc_now()
            order.status = "approved"
            order.approved_at = utc_now()
            order.approved_by_id = actor_id
            order.approved_snapshot = order_snapshot(order, order_lines(db, order))
    db.flush()
    audit(
        db,
        organization_id=locked.organization_id,
        actor_id=actor_id,
        action=(
            "procurement.order.approved" if decision == "approve" else "procurement.order.rejected"
        ),
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={
            "approval_request_id": str(locked.id),
            "approvals_count": locked.approvals_count,
            "required": locked.required_approvals,
            "status": order.status,
        },
    )
    return locked


def revise_order(
    db: Session,
    *,
    order: PurchaseOrder,
    payload: dict[str, Any],
    reason: str,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> PurchaseOrder:
    """Create a new order revision and require reapproval for material changes."""
    if order.status in {"cancelled", "in_fulfillment", "ready_for_shipment"}:
        raise OrderError("order_locked", f"order in state {order.status} cannot be revised")
    lines = order_lines(db, order)
    db.add(
        PurchaseOrderRevision(
            organization_id=order.organization_id,
            order_id=order.id,
            revision=order.revision,
            status_at_revision=order.status,
            total_amount=order.total_amount,
            currency_code=order.currency_code,
            reason=reason[:500],
            created_by_id=actor_id,
            snapshot=order_snapshot(order, lines),
        )
    )
    order.revision += 1
    order.status = "draft"
    order.approved_snapshot = None
    order.approved_at = None
    order.approved_by_id = None
    update_order(db, order=order, payload=payload, actor_id=actor_id, correlation_id=correlation_id)
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.revised",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={"revision": order.revision, "reason": reason[:200]},
    )
    return order


def cancel_order(
    db: Session,
    *,
    order: PurchaseOrder,
    actor_id: uuid.UUID | None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> PurchaseOrder:
    require_transition(order.status, "cancelled")
    order.status = "cancelled"
    order.cancelled_at = utc_now()
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.cancelled",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={"reason": (reason or "")[:200]},
    )
    return order


def transition_order(
    db: Session,
    *,
    order: PurchaseOrder,
    target: str,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> PurchaseOrder:
    """Apply an allowed transition that has no dedicated service function."""
    transition = require_transition(order.status, target)
    order.status = target
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.order.transitioned",
        entity_type="purchase_order",
        entity_id=order.id,
        correlation_id=correlation_id,
        metadata={"from": transition.source, "to": transition.target},
    )
    return order
