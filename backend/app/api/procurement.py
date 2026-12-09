"""Organization-scoped procurement API: requests, orders, approvals, routing, ERP, FX."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.common import Page, scoped
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.models import (
    ApprovalDecision,
    ApprovalRequest,
    ERPRecordMapping,
    ERPSynchronizationRecord,
    ExchangeRate,
    ExchangeRateImport,
    IntegrationConnection,
    ProcurementDiscrepancy,
    PurchaseOrder,
    PurchaseOrderRevision,
    PurchaseRequest,
    PurchaseRequestLine,
    ReconciliationLine,
    ReconciliationRecord,
    SupplierConfirmation,
    SupplierConfirmationLine,
    SupplierOrderRouting,
    User,
)
from backend.app.procurement import catalog, documents, erp, fx, reconciliation, routing
from backend.app.procurement import confirmations as confirmations_service
from backend.app.procurement import discrepancies as discrepancy_service
from backend.app.procurement import orders as order_service
from backend.app.procurement.financial import FinancialRuleError
from backend.app.procurement.state import TransitionError
from backend.app.security.auth import require

router = APIRouter(prefix="/api/v1/procurement", tags=["procurement"])

Reader = Annotated[User, Depends(require("purchase_order.read"))]
Writer = Annotated[User, Depends(require("purchase_order.write"))]
Approver = Annotated[User, Depends(require("purchase_order.approve"))]
Router_ = Annotated[User, Depends(require("purchase_order.route"))]
ConfirmationProcessor = Annotated[User, Depends(require("procurement.confirmation.process"))]
DiscrepancyResolver = Annotated[User, Depends(require("procurement.discrepancy.resolve"))]
ErpReader = Annotated[User, Depends(require("erp.read"))]
ErpExecutor = Annotated[User, Depends(require("erp.execute"))]
FxReader = Annotated[User, Depends(require("reconciliation.read"))]
FxWriter = Annotated[User, Depends(require("reconciliation.write"))]


class LinePayload(BaseModel):
    line_number: int | None = None
    product_id: uuid.UUID | None = None
    supplier_product_id: uuid.UUID | None = None
    internal_sku: str | None = None
    supplier_sku: str | None = None
    description: str = Field(min_length=1, max_length=500)
    quantity: str
    uom: str = Field(min_length=1, max_length=20)
    unit_price: str
    discount_percent: str | None = None


class RequestLinePayload(BaseModel):
    line_number: int | None = None
    product_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=500)
    quantity: str
    uom: str | None = Field(default=None, max_length=20)
    estimated_unit_price: str


class RequestPayload(BaseModel):
    currency_code: str
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    required_by: date | None = None
    justification: str | None = None
    notes: str | None = None
    preferred_supplier_id: uuid.UUID | None = None
    lines: list[RequestLinePayload]


class RequestLinePayload(BaseModel):
    product_id: uuid.UUID | None = None
    description: str | None = None
    quantity: str
    uom: str | None = None
    estimated_unit_price: str


class OrderPayload(BaseModel):
    supplier_id: uuid.UUID
    currency_code: str
    purchase_request_id: uuid.UUID | None = None
    order_date: date | None = None
    requested_delivery_date: date | None = None
    payment_terms: str | None = None
    incoterms: str | None = None
    shipping_destination: str | None = None
    internal_notes: str | None = None
    supplier_notes: str | None = None
    charges: str | None = None
    lines: list[LinePayload]


class OrderUpdatePayload(BaseModel):
    payment_terms: str | None = None
    incoterms: str | None = None
    shipping_destination: str | None = None
    internal_notes: str | None = None
    supplier_notes: str | None = None
    requested_delivery_date: date | None = None
    supplier_id: uuid.UUID | None = None
    charges: str | None = None
    lines: list[LinePayload] | None = None


class DecisionPayload(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = None


class RevisePayload(OrderUpdatePayload):
    reason: str = Field(min_length=3, max_length=500)


class ResolutionPayload(BaseModel):
    action: Literal[
        "accept_supplier_change",
        "reject_supplier_change",
        "request_clarification",
        "create_amendment",
        "escalate",
        "cancel_order",
    ]
    comment: str | None = None


class IngestPayload(BaseModel):
    effective_date: date | None = None
    provider: Literal["reference", "ecb"] | None = None
    currencies: list[str] | None = None


class ReconciliationPayload(BaseModel):
    report_currency: str | None = None
    rate_date: date | None = None
    tolerance_percent: str | None = None


def _correlation(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unknown")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {message}")


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, (order_service.OrderError, routing.OrderError)):
        code = exc.code
    elif isinstance(exc, TransitionError):
        code = exc.code
    elif isinstance(exc, FinancialRuleError):
        code = exc.code
    elif isinstance(exc, fx.FxError):
        code = exc.code
    elif isinstance(exc, erp.ErpError):
        code = exc.code
    else:
        raise exc
    message = getattr(exc, "message", str(exc))
    if code in {"routing_ambiguous", "routing_in_progress"}:
        # An unresolved or in-flight supplier attempt is a state conflict, not a malformed request.
        return _error(409, code, message)
    status = 404 if "not_found" in code else 409 if "conflict" in code else 422
    return _error(status, code, message)


def _order_view(db: Session, order: PurchaseOrder) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "revision": order.revision,
        "supplier_id": order.supplier_id,
        "currency_code": order.currency_code,
        "order_date": order.order_date,
        "requested_delivery_date": order.requested_delivery_date,
        "payment_terms": order.payment_terms,
        "incoterms": order.incoterms,
        "shipping_destination": order.shipping_destination,
        "internal_notes": order.internal_notes,
        "supplier_notes": order.supplier_notes,
        "subtotal": str(order.subtotal),
        "discount_total": str(order.discount_total),
        "charges_total": str(order.charges_total),
        "total_amount": str(order.total_amount),
        "base_currency": order.base_currency,
        "normalized_total": str(order.normalized_total) if order.normalized_total else None,
        "fx_rate_to_base": str(order.fx_rate_to_base) if order.fx_rate_to_base else None,
        "fx_rate_date": order.fx_rate_date,
        "approved_at": order.approved_at,
        "erp_synced_at": order.erp_synced_at,
        "lines": [
            {
                "id": line.id,
                "line_number": line.line_number,
                "internal_sku": line.internal_sku,
                "supplier_sku": line.supplier_sku,
                "description": line.description,
                "quantity": str(line.quantity),
                "uom": line.uom,
                "unit_price": str(line.unit_price),
                "discount_percent": str(line.discount_percent),
                "discount_amount": str(line.discount_amount),
                "line_amount": str(line.line_amount),
            }
            for line in order_service.order_lines(db, order)
        ],
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


@router.get("/overview")
def overview(db: Annotated[Session, Depends(get_db)], user: Reader) -> dict[str, Any]:
    """Authoritative server-side procurement metrics; currencies are never merged."""
    org = user.organization_id

    def count(model, *conditions) -> int:
        return (
            db.scalar(select(func.count(model.id)).where(model.organization_id == org, *conditions))
            or 0
        )

    totals = db.execute(
        select(PurchaseOrder.currency_code, func.sum(PurchaseOrder.total_amount))
        .where(PurchaseOrder.organization_id == org, PurchaseOrder.status != "cancelled")
        .group_by(PurchaseOrder.currency_code)
    ).all()
    return {
        "purchase_requests": count(PurchaseRequest),
        "submitted_requests": count(PurchaseRequest, PurchaseRequest.status == "submitted"),
        "draft_orders": count(PurchaseOrder, PurchaseOrder.status == "draft"),
        "pending_approvals": count(ApprovalRequest, ApprovalRequest.status == "pending"),
        "approved_orders": count(PurchaseOrder, PurchaseOrder.status == "approved"),
        "awaiting_confirmation": count(
            PurchaseOrder, PurchaseOrder.status.in_(("sent", "awaiting_confirmation"))
        ),
        "confirmed_orders": count(PurchaseOrder, PurchaseOrder.status == "confirmed"),
        "partially_confirmed_orders": count(
            PurchaseOrder, PurchaseOrder.status == "partially_confirmed"
        ),
        "open_discrepancies": count(
            ProcurementDiscrepancy, ProcurementDiscrepancy.status == "open"
        ),
        "failed_synchronizations": count(
            ERPSynchronizationRecord, ERPSynchronizationRecord.status == "failed"
        ),
        "totals_by_currency": [
            {"currency": currency, "total": str(total)} for currency, total in totals
        ],
        "base_currency": get_settings().procurement_base_currency,
    }


@router.get("/lookups/suppliers")
def lookup_suppliers(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    items, total = catalog.search_suppliers(
        db,
        organization_id=user.organization_id,
        term=search,
        limit=page.limit,
        offset=page.offset,
    )
    return {"items": items, "total": total}


@router.get("/lookups/products")
def lookup_products(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    items, total = catalog.search_products(
        db,
        organization_id=user.organization_id,
        term=search,
        limit=page.limit,
        offset=page.offset,
    )
    return {"items": items, "total": total}


@router.get("/lookups/supplier-products")
def lookup_supplier_products(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    items, total = catalog.search_supplier_products(
        db,
        organization_id=user.organization_id,
        term=search,
        limit=page.limit,
        offset=page.offset,
    )
    return {"items": items, "total": total}


@router.get("/supplier-options")
def supplier_options(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    product_id: uuid.UUID,
    quantity: str = "1",
    on_date: date | None = None,
) -> dict[str, Any]:
    options = catalog.supplier_options(
        db,
        organization_id=user.organization_id,
        product_id=product_id,
        quantity=Decimal(quantity),
        on_date=on_date or date.today(),
    )
    return {"items": _json_safe(options), "total": len(options)}


@router.get("/purchase-requests")
def list_requests(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str | None = None,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(PurchaseRequest).where(PurchaseRequest.organization_id == user.organization_id)
    if status:
        query = query.where(PurchaseRequest.status == status)
    if search:
        query = query.where(PurchaseRequest.request_number.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(PurchaseRequest.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "request_number": row.request_number,
                "status": row.status,
                "priority": row.priority,
                "currency_code": row.currency_code,
                "estimated_total": str(row.estimated_total),
                "required_by": row.required_by,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.get("/purchase-requests/{request_id}")
def get_request(
    request_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseRequest, user.organization_id, request_id)
    lines = db.scalars(
        select(PurchaseRequestLine)
        .where(
            PurchaseRequestLine.organization_id == user.organization_id,
            PurchaseRequestLine.request_id == entity.id,
        )
        .order_by(PurchaseRequestLine.line_number)
    ).all()
    return {
        "id": entity.id,
        "request_number": entity.request_number,
        "status": entity.status,
        "priority": entity.priority,
        "currency_code": entity.currency_code,
        "required_by": entity.required_by,
        "justification": entity.justification,
        "notes": entity.notes,
        "preferred_supplier_id": entity.preferred_supplier_id,
        "estimated_total": str(entity.estimated_total),
        "lines": [
            {
                "line_number": line.line_number,
                "product_id": line.product_id,
                "description": line.description,
                "quantity": str(line.quantity),
                "uom": line.uom,
                "estimated_unit_price": str(line.estimated_unit_price),
                "line_amount": str(line.line_amount),
            }
            for line in lines
        ],
    }


@router.post("/purchase-requests", status_code=201)
def create_request(
    payload: RequestPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    try:
        created = order_service.create_request(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            payload=payload.model_dump(exclude_none=True),
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": created.id, "request_number": created.request_number}


@router.post("/purchase-requests/{request_id}/submit")
def submit_request(
    request_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseRequest, user.organization_id, request_id)
    try:
        order_service.submit_request(
            db, request=entity, actor_id=user.id, correlation_id=_correlation(http_request)
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": entity.id, "status": entity.status}


@router.post("/purchase-requests/{request_id}/cancel")
def cancel_request(
    request_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseRequest, user.organization_id, request_id)
    try:
        order_service.cancel_request(
            db, request=entity, actor_id=user.id, correlation_id=_correlation(http_request)
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": entity.id, "status": entity.status}


@router.get("/purchase-orders")
def list_orders(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str | None = None,
    supplier_id: uuid.UUID | None = None,
    currency: str | None = None,
    search: str | None = None,
    sort: Literal["created_at", "order_number", "total_amount"] = "created_at",
    direction: Literal["asc", "desc"] = "desc",
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(PurchaseOrder).where(PurchaseOrder.organization_id == user.organization_id)
    if status:
        query = query.where(PurchaseOrder.status == status)
    if supplier_id:
        query = query.where(PurchaseOrder.supplier_id == supplier_id)
    if currency:
        query = query.where(PurchaseOrder.currency_code == currency)
    if search:
        query = query.where(PurchaseOrder.order_number.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    column = {
        "created_at": PurchaseOrder.created_at,
        "order_number": PurchaseOrder.order_number,
        "total_amount": PurchaseOrder.total_amount,
    }[sort]
    ordering = column.asc() if direction == "asc" else column.desc()
    rows = db.scalars(query.order_by(ordering).limit(page.limit).offset(page.offset)).all()
    return {
        "items": [
            {
                "id": row.id,
                "order_number": row.order_number,
                "status": row.status,
                "revision": row.revision,
                "supplier_id": row.supplier_id,
                "currency_code": row.currency_code,
                "total_amount": str(row.total_amount),
                "order_date": row.order_date,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
        "sort": sort,
        "direction": direction,
    }


@router.post("/purchase-orders", status_code=201)
def create_order(
    payload: OrderPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    try:
        created = order_service.create_order(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            payload=payload.model_dump(exclude_none=True),
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "id": created.id,
        "order_number": created.order_number,
        "total_amount": str(created.total_amount),
    }


@router.get("/purchase-orders/{order_id}")
def get_order(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    return _order_view(db, scoped(db, PurchaseOrder, user.organization_id, order_id))


@router.patch("/purchase-orders/{order_id}")
def update_order(
    order_id: uuid.UUID,
    payload: OrderUpdatePayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    try:
        order_service.update_order(
            db,
            order=entity,
            payload=payload.model_dump(exclude_none=True),
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _order_view(db, entity)


@router.post("/purchase-orders/{order_id}/validate")
def validate_order(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    try:
        return order_service.validate_order(db, entity)
    except Exception as exc:
        raise _handle(exc) from exc


@router.post("/purchase-orders/{order_id}/submit-approval", status_code=201)
def submit_approval(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    try:
        approval = order_service.submit_for_approval(
            db, order=entity, actor_id=user.id, correlation_id=_correlation(http_request)
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "approval_request_id": approval.id,
        "required_approvals": approval.required_approvals,
        "policy": approval.policy_snapshot.get("name"),
        "order_status": entity.status,
    }


@router.get("/approvals")
def approval_queue(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str = "pending",
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(ApprovalRequest).where(
        ApprovalRequest.organization_id == user.organization_id,
        ApprovalRequest.status == status,
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ApprovalRequest.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    items = []
    for row in rows:
        order = db.get(PurchaseOrder, row.order_id)
        snapshot = row.policy_snapshot or {}
        items.append(
            {
                "id": row.id,
                "order_id": row.order_id,
                "order_number": order.order_number if order else None,
                "order_status": order.status if order else None,
                "currency_code": order.currency_code if order else None,
                "total_amount": str(order.total_amount) if order else None,
                "normalized_total": snapshot.get("normalized_amount"),
                "base_currency": snapshot.get("base_currency"),
                "policy": snapshot.get("name"),
                "required_role": snapshot.get("required_role"),
                "required_approvals": row.required_approvals,
                "approvals_count": row.approvals_count,
                "order_revision": row.order_revision,
                "created_at": row.created_at,
            }
        )
    return {"items": items, "total": total}


@router.get("/approvals/{approval_id}")
def approval_detail(
    approval_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    approval = scoped(db, ApprovalRequest, user.organization_id, approval_id)
    decisions = db.scalars(
        select(ApprovalDecision)
        .where(
            ApprovalDecision.organization_id == user.organization_id,
            ApprovalDecision.approval_request_id == approval.id,
        )
        .order_by(ApprovalDecision.decided_at)
    ).all()
    order = db.get(PurchaseOrder, approval.order_id)
    return {
        "id": approval.id,
        "status": approval.status,
        "policy": approval.policy_snapshot,
        "required_approvals": approval.required_approvals,
        "approvals_count": approval.approvals_count,
        "order": _order_view(db, order) if order else None,
        "decisions": [
            {
                "actor_id": decision.actor_id,
                "actor_role": decision.actor_role,
                "decision": decision.decision,
                "comment": decision.comment,
                "decided_at": decision.decided_at,
            }
            for decision in decisions
        ],
    }


@router.post("/approvals/{approval_id}/decision")
def decide(
    approval_id: uuid.UUID,
    payload: DecisionPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Approver,
) -> dict[str, Any]:
    approval = scoped(db, ApprovalRequest, user.organization_id, approval_id)
    roles = {role.name for role in user.roles}
    try:
        decision = order_service.decide_approval(
            db,
            approval=approval,
            actor_id=user.id,
            actor_roles=roles,
            decision=payload.decision,
            comment=payload.comment,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    order = db.get(PurchaseOrder, decision.order_id)
    return {
        "approval_request_id": decision.id,
        "status": decision.status,
        "approvals_count": decision.approvals_count,
        "order_status": order.status if order else None,
    }


@router.post("/purchase-orders/{order_id}/revise")
def revise_order(
    order_id: uuid.UUID,
    payload: RevisePayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    changes = payload.model_dump(exclude_none=True)
    reason = changes.pop("reason")
    try:
        order_service.revise_order(
            db,
            order=entity,
            payload=changes,
            reason=reason,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": entity.id, "revision": entity.revision, "status": entity.status}


@router.post("/purchase-orders/{order_id}/cancel")
def cancel_order(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
    reason: str | None = None,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    try:
        order_service.cancel_order(
            db,
            order=entity,
            actor_id=user.id,
            reason=reason,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": entity.id, "status": entity.status}


@router.get("/purchase-orders/{order_id}/revisions")
def order_revisions(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    scoped(db, PurchaseOrder, user.organization_id, order_id)
    rows = db.scalars(
        select(PurchaseOrderRevision)
        .where(
            PurchaseOrderRevision.organization_id == user.organization_id,
            PurchaseOrderRevision.order_id == order_id,
        )
        .order_by(PurchaseOrderRevision.revision)
    ).all()
    return {
        "items": [
            {
                "revision": row.revision,
                "status_at_revision": row.status_at_revision,
                "total_amount": str(row.total_amount),
                "currency_code": row.currency_code,
                "reason": row.reason,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    }


def _connection(db: Session, user: User, connection_id: uuid.UUID) -> IntegrationConnection:
    connection = scoped(db, IntegrationConnection, user.organization_id, connection_id)
    if connection.connector_type not in {"supplier_rest", "reference_erp"}:
        raise _error(422, "connector_not_supported", "unsupported connector type")
    return connection


@router.post("/purchase-orders/{order_id}/route", status_code=201)
def route_order(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Router_,
    connection_id: uuid.UUID,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    connection = _connection(db, user, connection_id)
    try:
        routing_row = routing.submit_order(
            db,
            order=entity,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except routing.RouteAttemptError as exc:
        # The supplier may have accepted the order even though its response never arrived. The
        # attempt, ambiguity status and audit event are committed before the error is returned so
        # that /route/resolve can look the order up instead of resubmitting it.
        db.commit()
        raise _handle(exc) from exc
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "routing_id": routing_row.id,
        "status": routing_row.status,
        "external_order_id": routing_row.external_order_id,
        "attempts": routing_row.attempts,
    }


@router.post("/purchase-orders/{order_id}/route/resolve")
def resolve_routing(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Router_,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    routing_row = db.scalar(
        select(SupplierOrderRouting)
        .where(
            SupplierOrderRouting.organization_id == user.organization_id,
            SupplierOrderRouting.order_id == entity.id,
        )
        .order_by(SupplierOrderRouting.created_at.desc())
        # Reconciliation must not race a concurrent submission of the same attempt.
        .with_for_update()
    )
    if routing_row is None:
        raise _error(404, "routing_not_found", "no routing attempt recorded")
    connection = _connection(db, user, routing_row.connection_id)
    try:
        resolved = routing.resolve_ambiguous(
            db,
            routing=routing_row,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "routing_id": resolved.id,
        "status": resolved.status,
        "external_order_id": resolved.external_order_id,
    }


@router.post("/purchase-orders/{order_id}/confirmations/retrieve")
def retrieve_confirmation(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: ConfirmationProcessor,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    routing_row = db.scalar(
        select(SupplierOrderRouting)
        .where(
            SupplierOrderRouting.organization_id == user.organization_id,
            SupplierOrderRouting.order_id == entity.id,
        )
        .order_by(SupplierOrderRouting.created_at.desc())
    )
    if routing_row is None:
        raise _error(404, "routing_not_found", "order has not been routed")
    connection = _connection(db, user, routing_row.connection_id)
    try:
        result = confirmations_service.fetch_and_process(
            db,
            order=entity,
            routing=routing_row,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    if result is None:
        raise _error(404, "confirmation_not_available", "supplier has no confirmation yet")
    return result


@router.get("/purchase-orders/{order_id}/confirmations")
def list_confirmations(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    scoped(db, PurchaseOrder, user.organization_id, order_id)
    rows = db.scalars(
        select(SupplierConfirmation)
        .where(
            SupplierConfirmation.organization_id == user.organization_id,
            SupplierConfirmation.order_id == order_id,
        )
        .order_by(SupplierConfirmation.received_at.desc())
    ).all()
    items = []
    for row in rows:
        lines = db.scalars(
            select(SupplierConfirmationLine)
            .where(
                SupplierConfirmationLine.organization_id == user.organization_id,
                SupplierConfirmationLine.confirmation_id == row.id,
            )
            .order_by(SupplierConfirmationLine.line_number)
        ).all()
        items.append(
            {
                "id": row.id,
                "external_confirmation_id": row.external_confirmation_id,
                "status": row.status,
                "version": row.version,
                "po_revision": row.po_revision,
                "currency_code": row.currency_code,
                "total_amount": str(row.total_amount) if row.total_amount else None,
                "confirmed_delivery_date": row.confirmed_delivery_date,
                "received_at": row.received_at,
                "lines": [
                    {
                        "supplier_sku": line.supplier_sku,
                        "quantity": str(line.quantity),
                        "unit_price": str(line.unit_price),
                        "line_amount": str(line.line_amount),
                        "delivery_date": line.delivery_date,
                    }
                    for line in lines
                ],
            }
        )
    return {"items": items}


@router.get("/discrepancies")
def list_discrepancies(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str = "open",
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(ProcurementDiscrepancy).where(
        ProcurementDiscrepancy.organization_id == user.organization_id,
        ProcurementDiscrepancy.status == status,
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ProcurementDiscrepancy.detected_at.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "order_id": row.order_id,
                "category": row.category,
                "severity": row.severity,
                "status": row.status,
                "supplier_sku": row.supplier_sku,
                "original_value": row.original_value,
                "confirmed_value": row.confirmed_value,
                "difference_amount": (
                    str(row.difference_amount) if row.difference_amount is not None else None
                ),
                "currency_code": row.currency_code,
                "requires_reapproval": row.requires_reapproval,
                "detected_at": row.detected_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.post("/discrepancies/{discrepancy_id}/resolve")
def resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    payload: ResolutionPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: DiscrepancyResolver,
) -> dict[str, Any]:
    entity = scoped(db, ProcurementDiscrepancy, user.organization_id, discrepancy_id)
    try:
        resolved = discrepancy_service.resolve_discrepancy(
            db,
            discrepancy=entity,
            action=payload.action,
            comment=payload.comment,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        order = db.get(PurchaseOrder, resolved.order_id)
        if (
            payload.action in {"accept_supplier_change", "create_amendment"}
            and resolved.requires_reapproval
            and order is not None
            and order.status in {"confirmed", "partially_confirmed"}
        ):
            order.status = "discrepancy_detected"
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "id": resolved.id,
        "status": resolved.status,
        "resolution_action": resolved.resolution_action,
        "order_status": db.get(PurchaseOrder, resolved.order_id).status,
    }


@router.post("/connections/{connection_id}/erp/test")
def erp_connectivity(
    connection_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: ErpExecutor,
) -> dict[str, Any]:
    connection = _connection(db, user, connection_id)
    try:
        result = erp.test_connection(db, connection=connection, actor_id=user.id)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return result


@router.post("/purchase-orders/{order_id}/erp-sync")
def erp_sync(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: ErpExecutor,
    connection_id: uuid.UUID,
    recover: bool = False,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    connection = _connection(db, user, connection_id)
    try:
        if recover:
            result = erp.recover_after_failure(
                db,
                order=entity,
                connection=connection,
                actor_id=user.id,
                correlation_id=_correlation(http_request),
            )
        else:
            result = erp.synchronize_order(
                db,
                order=entity,
                connection=connection,
                actor_id=user.id,
                correlation_id=_correlation(http_request),
            )
        db.commit()
    except Exception as exc:
        # Failure records, discrepancies and audit events are durable evidence of the attempt.
        db.commit()
        raise _handle(exc) from exc
    return result


@router.post("/purchase-orders/{order_id}/erp-status")
def erp_status(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: ErpExecutor,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    mapping = db.scalar(
        select(ERPRecordMapping).where(
            ERPRecordMapping.organization_id == user.organization_id,
            ERPRecordMapping.order_id == entity.id,
        )
    )
    if mapping is None:
        raise _error(404, "not_mapped", "order has no ERP mapping")
    connection = _connection(db, user, mapping.connection_id)
    try:
        result = erp.pull_status(
            db,
            order=entity,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return result


@router.get("/purchase-orders/{order_id}/erp-history")
def erp_history(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: ErpReader,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    scoped(db, PurchaseOrder, user.organization_id, order_id)
    query = select(ERPSynchronizationRecord).where(
        ERPSynchronizationRecord.organization_id == user.organization_id,
        ERPSynchronizationRecord.order_id == order_id,
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ERPSynchronizationRecord.created_at.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    mapping = db.scalar(
        select(ERPRecordMapping).where(
            ERPRecordMapping.organization_id == user.organization_id,
            ERPRecordMapping.order_id == order_id,
        )
    )
    return {
        "mapping": (
            {
                "external_id": mapping.external_id,
                "erp_revision": mapping.erp_revision,
                "sync_status": mapping.sync_status,
                "erp_status": mapping.erp_status,
                "last_synced_at": mapping.last_synced_at,
            }
            if mapping
            else None
        ),
        "items": [
            {
                "id": row.id,
                "direction": row.direction,
                "status": row.status,
                "conflict": row.conflict,
                "error_code": row.error_code,
                "erp_revision_before": row.erp_revision_before,
                "erp_revision_after": row.erp_revision_after,
                "duration_ms": row.duration_ms,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.get("/exchange-rates")
def exchange_rates(
    db: Annotated[Session, Depends(get_db)],
    user: FxReader,
    base: str | None = None,
    quote: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    query = select(ExchangeRate)
    if base:
        query = query.where(ExchangeRate.base_code == base.upper())
    if quote:
        query = query.where(ExchangeRate.quote_code == quote.upper())
    rows = db.scalars(
        query.order_by(ExchangeRate.effective_date.desc(), ExchangeRate.quote_code).limit(limit)
    ).all()
    imports = db.scalars(
        select(ExchangeRateImport)
        .where(ExchangeRateImport.organization_id == user.organization_id)
        .order_by(ExchangeRateImport.retrieved_at.desc())
        .limit(10)
    ).all()
    return {
        "rates": [
            {
                "base": row.base_code,
                "quote": row.quote_code,
                "rate": str(row.rate),
                "effective_date": row.effective_date,
                "source": row.source,
            }
            for row in rows
        ],
        "imports": [
            {
                "provider": row.provider,
                "effective_date": row.effective_date,
                "status": row.status,
                "rate_count": row.rate_count,
                "retrieval_mode": row.retrieval_mode,
                "retrieved_at": row.retrieved_at,
                "metadata": row.source_metadata,
            }
            for row in imports
        ],
        "providers": fx.provider_catalog(),
    }


@router.post("/exchange-rates/ingest")
def ingest_rates(
    payload: IngestPayload,
    db: Annotated[Session, Depends(get_db)],
    user: FxWriter,
) -> dict[str, Any]:
    try:
        record = fx.ingest(
            db,
            organization_id=user.organization_id,
            effective_date=payload.effective_date,
            provider_name=payload.provider,
            currencies=payload.currencies,
            mode="manual",
            actor_id=user.id,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "provider": record.provider,
        "effective_date": record.effective_date,
        "rate_count": record.rate_count,
        "status": record.status,
        "metadata": record.source_metadata,
    }


@router.post("/purchase-orders/{order_id}/reconciliations", status_code=201)
def create_reconciliation(
    order_id: uuid.UUID,
    payload: ReconciliationPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: FxWriter,
) -> dict[str, Any]:
    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    try:
        record = reconciliation.create_reconciliation(
            db,
            order=entity,
            actor_id=user.id,
            report_currency=payload.report_currency,
            rate_date=payload.rate_date,
            tolerance_percent=payload.tolerance_percent,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "id": record.id,
        "reconciliation_number": record.reconciliation_number,
        "status": record.status,
        "base_currency": record.base_currency,
        "report_currency": record.report_currency,
        "order_total": str(record.order_total),
        "confirmed_total": str(record.confirmed_total) if record.confirmed_total else None,
        "converted_total": str(record.converted_total) if record.converted_total else None,
        "difference": str(record.difference) if record.difference is not None else None,
        "difference_percent": (
            str(record.difference_percent) if record.difference_percent is not None else None
        ),
        "tolerance_percent": str(record.tolerance_percent),
        "rate_snapshot": record.rate_snapshot,
    }


@router.get("/reconciliations")
def list_reconciliations(
    db: Annotated[Session, Depends(get_db)],
    user: FxReader,
    order_id: uuid.UUID | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(ReconciliationRecord).where(
        ReconciliationRecord.organization_id == user.organization_id
    )
    if order_id:
        query = query.where(ReconciliationRecord.order_id == order_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ReconciliationRecord.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "reconciliation_number": row.reconciliation_number,
                "order_id": row.order_id,
                "status": row.status,
                "base_currency": row.base_currency,
                "report_currency": row.report_currency,
                "rate_date": row.rate_date,
                "order_total": str(row.order_total),
                "confirmed_total": (
                    str(row.confirmed_total) if row.confirmed_total is not None else None
                ),
                "difference": str(row.difference) if row.difference is not None else None,
                "difference_percent": (
                    str(row.difference_percent) if row.difference_percent is not None else None
                ),
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.get("/reconciliations/{reconciliation_id}")
def reconciliation_detail(
    reconciliation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: FxReader,
) -> dict[str, Any]:
    record = scoped(db, ReconciliationRecord, user.organization_id, reconciliation_id)
    lines = db.scalars(
        select(ReconciliationLine)
        .where(
            ReconciliationLine.organization_id == user.organization_id,
            ReconciliationLine.reconciliation_id == record.id,
        )
        .order_by(ReconciliationLine.line_number)
    ).all()
    return {
        "id": record.id,
        "reconciliation_number": record.reconciliation_number,
        "status": record.status,
        "base_currency": record.base_currency,
        "report_currency": record.report_currency,
        "rate_date": record.rate_date,
        "order_total": str(record.order_total),
        "expected_total": str(record.expected_total) if record.expected_total else None,
        "confirmed_total": str(record.confirmed_total) if record.confirmed_total else None,
        "erp_total": str(record.erp_total) if record.erp_total else None,
        "converted_total": str(record.converted_total) if record.converted_total else None,
        "difference": str(record.difference) if record.difference is not None else None,
        "difference_percent": (
            str(record.difference_percent) if record.difference_percent is not None else None
        ),
        "tolerance_percent": str(record.tolerance_percent),
        "rate_snapshot": record.rate_snapshot,
        "lines": [
            {
                "line_number": line.line_number,
                "supplier_sku": line.supplier_sku,
                "source_currency": line.source_currency,
                "original_amount": str(line.original_amount),
                "rate": str(line.rate) if line.rate else None,
                "converted_amount": (str(line.converted_amount) if line.converted_amount else None),
                "confirmed_amount": (str(line.confirmed_amount) if line.confirmed_amount else None),
                "difference": str(line.difference) if line.difference else None,
                "status": line.status,
            }
            for line in lines
        ],
    }


@router.get("/purchase-orders/{order_id}/document")
def order_document(
    order_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    format: Literal["pdf", "json", "csv"] = "pdf",
    download: bool = False,
) -> Response:
    from backend.app.procurement import pdf as pdf_module

    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    if entity.status in {"draft", "pending_approval"}:
        raise _error(409, "order_not_approved", "documents require an approved order")
    pages: int | None = None
    content_type = "application/pdf"
    filename = f"{entity.order_number}-r{entity.revision}.pdf"
    if format == "pdf":
        payload, checksum, pages = pdf_module.render_purchase_order_pdf(db, entity)
    elif format == "json":
        payload, checksum = documents.export_json(db, entity)
        content_type = "application/json"
        filename = f"{entity.order_number}-r{entity.revision}.json"
    else:
        payload, checksum = documents.export_csv(db, entity)
        content_type = "text/csv"
        filename = f"{entity.order_number}-r{entity.revision}.csv"
    documents.record_generation(
        db,
        order=entity,
        fmt=format,
        checksum=checksum,
        size_bytes=len(payload),
        pages=pages,
        actor_id=user.id,
        correlation_id=_correlation(http_request),
    )
    db.commit()
    headers = {
        "X-Document-Checksum": checksum,
        "X-Document-Synthetic": "true",
        "Content-Disposition": (f"{'attachment' if download else 'inline'}; filename={filename}"),
    }
    return Response(content=payload, media_type=content_type, headers=headers)


class DocumentLinkPayload(BaseModel):
    document_id: uuid.UUID
    link_type: str = "commercial_invoice"


@router.post("/purchase-orders/{order_id}/documents", status_code=201)
def link_order_document(
    order_id: uuid.UUID,
    payload: DocumentLinkPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    """Associate an existing trade document with an approved purchase order."""
    from backend.app.models import Document
    from backend.app.procurement import document_link

    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    document = db.scalar(
        select(Document).where(
            Document.organization_id == user.organization_id,
            Document.id == payload.document_id,
        )
    )
    if document is None:
        raise _error(404, "document_not_found", "document does not belong to this organization")
    try:
        link = document_link.link_document(
            db,
            order=entity,
            document=document,
            link_type=payload.link_type,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "id": link.id,
        "status": link.status,
        "supplier_match": link.supplier_match,
        "comparison": link.comparison,
    }


@router.get("/purchase-orders/{order_id}/documents")
def list_order_documents(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    """List associated trade documents with comparison status and provenance."""
    from backend.app.procurement import document_link

    entity = scoped(db, PurchaseOrder, user.organization_id, order_id)
    items = document_link.list_links(db, order=entity)
    return {"items": items, "total": len(items)}
