"""Organization-scoped logistics API: shipments, tracking, costs and documents."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.api.common import Page, scoped
from backend.app.core.database import get_db
from backend.app.logistics import carrier, costs
from backend.app.logistics import documents as document_service
from backend.app.logistics import shipments as shipment_service
from backend.app.logistics import tracking as tracking_service
from backend.app.logistics.state import ALLOWED
from backend.app.models import (
    Document,
    IntegrationConnection,
    LogisticsDiscrepancy,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentDocument,
    ShipmentItem,
    ShipmentStatusEvent,
    ShipmentTrackingEvent,
    Supplier,
    User,
)
from backend.app.security.auth import require

router = APIRouter(prefix="/api/v1/logistics", tags=["logistics"])

Reader = Annotated[User, Depends(require("shipment.read"))]
Writer = Annotated[User, Depends(require("shipment.write"))]


class AllocationPayload(BaseModel):
    order_id: uuid.UUID
    order_line_id: uuid.UUID
    quantity: str
    package_count: int | None = Field(default=None, ge=0)


class ShipmentPayload(BaseModel):
    mode: Literal["ocean", "road", "rail", "air"]
    order_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    lines: list[AllocationPayload] = Field(min_length=1, max_length=200)
    external_reference: str | None = Field(default=None, max_length=120)
    carrier_connection_id: uuid.UUID | None = None
    carrier_name: str | None = Field(default=None, max_length=120)
    origin_location: str | None = Field(default=None, max_length=200)
    destination_location: str | None = Field(default=None, max_length=200)
    incoterms: str | None = Field(default=None, max_length=20)
    tracking_number: str | None = Field(default=None, max_length=120)
    container_number: str | None = Field(default=None, max_length=60)
    bill_of_lading: str | None = Field(default=None, max_length=80)
    air_waybill: str | None = Field(default=None, max_length=80)
    package_count: int | None = Field(default=None, ge=0)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    planned_departure: date | None = None
    planned_arrival: date | None = None
    estimated_delivery: date | None = None
    notes: str | None = Field(default=None, max_length=1000)


class TransitionPayload(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=500)
    location: str | None = Field(default=None, max_length=200)


class CancelPayload(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class CostPayload(BaseModel):
    cost_type: Literal["freight", "insurance", "handling", "customs", "documentation", "other"]
    amount: str
    currency_code: str = Field(min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=300)
    allocation_method: Literal["by_quantity", "by_value"] = "by_quantity"
    provider_reference: str | None = Field(default=None, max_length=120)


class DocumentLinkPayload(BaseModel):
    document_id: uuid.UUID
    link_type: Literal[
        "packing_list",
        "commercial_invoice",
        "bill_of_lading",
        "air_waybill",
        "transport_instruction",
        "internal_reference",
        "other",
    ]


class ResolutionPayload(BaseModel):
    action: Literal["accept", "reject", "investigate", "escalate", "cancel"]
    comment: str | None = Field(default=None, max_length=1000)


def _correlation(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unknown")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {message}")


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, (shipment_service.ShipmentError, carrier.ShipmentError)):
        code = exc.code
    else:
        raise exc
    message = getattr(exc, "message", str(exc))
    status = 404 if "not_found" in code else 409 if "conflict" in code else 422
    return _error(status, code, message)


def _shipment_view(db: Session, shipment: Shipment) -> dict[str, Any]:
    supplier = db.get(Supplier, shipment.supplier_id)
    orders = shipment_service.shipment_orders(db, shipment=shipment)
    return {
        "id": shipment.id,
        "shipment_number": shipment.shipment_number,
        "status": shipment.status,
        "mode": shipment.mode,
        "external_reference": shipment.external_reference,
        "supplier_id": shipment.supplier_id,
        "supplier_name": supplier.name if supplier else None,
        "carrier_name": shipment.carrier_name,
        "carrier_reference": shipment.carrier_reference,
        "carrier_connection_id": shipment.carrier_connection_id,
        "tracking_number": shipment.tracking_number,
        "container_number": shipment.container_number,
        "bill_of_lading": shipment.bill_of_lading,
        "air_waybill": shipment.air_waybill,
        "incoterms": shipment.incoterms,
        "origin_location": shipment.origin_location,
        "destination_location": shipment.destination_location,
        "package_count": shipment.package_count,
        "total_weight_kg": str(shipment.total_weight_kg) if shipment.total_weight_kg else None,
        "total_volume_m3": str(shipment.total_volume_m3) if shipment.total_volume_m3 else None,
        "currency_code": shipment.currency_code,
        "transport_cost": str(shipment.transport_cost),
        "planned_departure": shipment.planned_departure,
        "planned_arrival": shipment.planned_arrival,
        "actual_departure": shipment.actual_departure,
        "actual_arrival": shipment.actual_arrival,
        "estimated_delivery": shipment.estimated_delivery,
        "delivered_at": shipment.delivered_at,
        "cancelled_at": shipment.cancelled_at,
        "tracking_synced_at": shipment.tracking_synced_at,
        "last_provider_status": shipment.last_provider_status,
        "registered_at": shipment.registered_at,
        "notes": shipment.notes,
        "created_at": shipment.created_at,
        "order_numbers": [order.order_number for order in orders],
        "orders": [
            {
                "id": order.id,
                "order_number": order.order_number,
                "status": order.status,
                "currency_code": order.currency_code,
            }
            for order in orders
        ],
        "allocated_quantity": str(
            sum(Decimal(str(item.quantity_allocated)) for item in _items(db, shipment))
        ),
        "available_transitions": sorted(ALLOWED.get(shipment.status, set())),
        "delayed": bool(
            shipment.planned_arrival
            and shipment.status not in {"delivered", "cancelled"}
            and shipment.planned_arrival < date.today()
        ),
    }


def _items(db: Session, shipment: Shipment) -> list[ShipmentItem]:
    return shipment_service.shipment_items(db, shipment=shipment)


@router.get("/overview")
def overview(db: Annotated[Session, Depends(get_db)], user: Reader) -> dict[str, Any]:
    """Authoritative server-side logistics metrics computed without aggregation caps."""
    org = user.organization_id

    def count(model, *conditions) -> int:
        return (
            db.scalar(select(func.count(model.id)).where(model.organization_id == org, *conditions))
            or 0
        )

    by_status = dict(
        db.execute(
            select(Shipment.status, func.count(Shipment.id))
            .where(Shipment.organization_id == org)
            .group_by(Shipment.status)
        ).all()
    )
    delayed = (
        db.scalar(
            select(func.count(Shipment.id)).where(
                Shipment.organization_id == org,
                Shipment.planned_arrival.is_not(None),
                Shipment.planned_arrival < date.today(),
                Shipment.status.not_in(("delivered", "cancelled")),
            )
        )
        or 0
    )
    open_discrepancies = count(
        LogisticsDiscrepancy, LogisticsDiscrepancy.status.not_in(("accepted", "rejected"))
    )
    return {
        "total_shipments": count(Shipment),
        "by_status": {status: int(total) for status, total in by_status.items()},
        "in_transit": int(
            by_status.get("in_transit", 0)
            + by_status.get("customs_clearance", 0)
            + by_status.get("out_for_delivery", 0)
        ),
        "delivered": int(by_status.get("delivered", 0)),
        "delayed": int(delayed),
        "open_discrepancies": open_discrepancies,
        "blocking_discrepancies": count(
            LogisticsDiscrepancy,
            LogisticsDiscrepancy.severity == "blocking",
            LogisticsDiscrepancy.status.not_in(("accepted", "rejected")),
        ),
        "pending_registrations": count(Shipment, Shipment.status == "draft"),
        "tracking_stale": count(
            Shipment,
            Shipment.tracking_synced_at.is_(None),
            Shipment.status.not_in(("draft", "delivered", "cancelled")),
        ),
    }


@router.get("/selectors/orders")
def selector_orders(
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    """Server-side search over confirmed purchase orders that still have shippable quantity."""
    query = select(PurchaseOrder).where(
        PurchaseOrder.organization_id == user.organization_id,
        PurchaseOrder.status.in_(tuple(shipment_service.SHIPPABLE_STATUSES)),
    )
    if search:
        term = f"%{search}%"
        query = query.where(
            or_(
                PurchaseOrder.order_number.ilike(term),
                PurchaseOrder.supplier_id.in_(
                    select(Supplier.id).where(
                        Supplier.organization_id == user.organization_id,
                        Supplier.name.ilike(term),
                    )
                ),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(PurchaseOrder.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    items = []
    for order in rows:
        supplier = db.get(Supplier, order.supplier_id)
        items.append(
            {
                "id": order.id,
                "order_number": order.order_number,
                "status": order.status,
                "supplier_id": order.supplier_id,
                "supplier_name": supplier.name if supplier else None,
                "currency_code": order.currency_code,
                "incoterms": order.incoterms,
                "order_date": order.order_date,
            }
        )
    return {"items": items, "total": total, "limit": page.limit, "offset": page.offset}


@router.get("/selectors/orders/{order_id}/lines")
def selector_order_lines(
    order_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    """Return allocation candidates with remaining shippable quantity per line."""
    order = scoped(db, PurchaseOrder, user.organization_id, order_id)
    lines = db.scalars(
        select(PurchaseOrderLine)
        .where(
            PurchaseOrderLine.organization_id == user.organization_id,
            PurchaseOrderLine.order_id == order.id,
        )
        .order_by(PurchaseOrderLine.line_number)
    ).all()
    items = []
    for line in lines:
        available = shipment_service.shippable_quantity(db, line=line)
        items.append(
            {
                "id": line.id,
                "line_number": line.line_number,
                "supplier_sku": line.supplier_sku,
                "description": line.description,
                "uom": line.uom,
                "confirmed_quantity": (
                    str(line.confirmed_quantity)
                    if line.confirmed_quantity is not None
                    else str(line.quantity)
                ),
                "allocated_quantity": str(
                    shipment_service.allocated_quantity(db, order_line_id=line.id)
                ),
                "available_quantity": str(available),
            }
        )
    return {"order_number": order.order_number, "items": items}


@router.get("/selectors/connections")
def selector_connections(
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    """Server-side search over configured carrier/logistics provider connections."""
    query = select(IntegrationConnection).where(
        IntegrationConnection.organization_id == user.organization_id,
        IntegrationConnection.connector_type == "carrier_rest",
    )
    if search:
        query = query.where(IntegrationConnection.partner_id.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(IntegrationConnection.partner_id).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "partner_id": row.partner_id,
                "name": row.name,
                "base_url": row.base_url,
                "status": row.status,
                "auth_method": row.auth_method,
            }
            for row in rows
        ],
        "total": total,
    }


@router.get("/selectors/documents")
def selector_documents(
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    """Server-side search over processed documents available for shipment linking."""
    query = select(Document).where(
        Document.organization_id == user.organization_id,
        Document.status.in_(("ready_for_review", "approved")),
    )
    if search:
        query = query.where(Document.filename.ilike(f"%{search}%"))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(Document.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "filename": row.filename,
                "document_type": row.document_type,
                "status": row.status,
                "supplier_id": row.supplier_id,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.get("/shipments")
def list_shipments(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str | None = None,
    mode: str | None = None,
    supplier_id: uuid.UUID | None = None,
    delayed: bool | None = None,
    search: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(Shipment).where(Shipment.organization_id == user.organization_id)
    if status:
        query = query.where(Shipment.status == status)
    if mode:
        query = query.where(Shipment.mode == mode)
    if supplier_id:
        query = query.where(Shipment.supplier_id == supplier_id)
    if delayed:
        query = query.where(
            Shipment.planned_arrival.is_not(None),
            Shipment.planned_arrival < date.today(),
            Shipment.status.not_in(("delivered", "cancelled")),
        )
    if search:
        term = f"%{search}%"
        query = query.where(
            or_(
                Shipment.shipment_number.ilike(term),
                Shipment.tracking_number.ilike(term),
                Shipment.container_number.ilike(term),
                Shipment.external_reference.ilike(term),
                Shipment.carrier_reference.ilike(term),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(Shipment.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [_shipment_view(db, row) for row in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/shipments", status_code=201)
def create_shipment(
    payload: ShipmentPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    try:
        created = shipment_service.create_shipment(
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
    return _shipment_view(db, created)


@router.get("/shipments/{shipment_id}")
def get_shipment(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    timeline = db.scalars(
        select(ShipmentStatusEvent)
        .where(
            ShipmentStatusEvent.organization_id == user.organization_id,
            ShipmentStatusEvent.shipment_id == shipment.id,
        )
        .order_by(ShipmentStatusEvent.sequence)
    ).all()
    tracking = db.scalars(
        select(ShipmentTrackingEvent)
        .where(
            ShipmentTrackingEvent.organization_id == user.organization_id,
            ShipmentTrackingEvent.shipment_id == shipment.id,
        )
        .order_by(ShipmentTrackingEvent.event_at_utc.desc())
    ).all()
    links = document_service.list_links(db, shipment=shipment)
    files = {link.id: db.get(Document, link.document_id) for link in links}
    discrepancy_rows = db.scalars(
        select(LogisticsDiscrepancy)
        .where(
            LogisticsDiscrepancy.organization_id == user.organization_id,
            LogisticsDiscrepancy.shipment_id == shipment.id,
        )
        .order_by(LogisticsDiscrepancy.detected_at.desc())
    ).all()
    view = _shipment_view(db, shipment)
    view.update(
        {
            "items": [
                {
                    "id": item.id,
                    "order_id": item.order_id,
                    "order_line_id": item.order_line_id,
                    "supplier_sku": item.supplier_sku,
                    "description": item.description,
                    "uom": item.uom,
                    "quantity_allocated": str(item.quantity_allocated),
                    "package_count": item.package_count,
                }
                for item in _items(db, shipment)
            ],
            "timeline": [
                {
                    "sequence": row.sequence,
                    "status": row.status,
                    "previous_status": row.previous_status,
                    "source": row.source,
                    "occurred_at": row.occurred_at,
                    "recorded_at": row.recorded_at,
                    "location": row.location,
                    "note": row.note,
                }
                for row in timeline
            ],
            "tracking_events": [
                {
                    "provider_event_id": row.provider_event_id,
                    "event_code": row.event_code,
                    "normalized_status": row.normalized_status,
                    "event_at_utc": row.event_at_utc,
                    "retrieved_at": row.retrieved_at,
                    "location": row.location,
                    "eta_utc": row.eta_utc,
                    "out_of_order": row.out_of_order,
                }
                for row in tracking
            ],
            "documents": [
                {
                    "id": link.id,
                    "document_id": link.document_id,
                    "link_type": link.link_type,
                    "status": link.status,
                    "filename": files[link.id].filename if files.get(link.id) else None,
                    "comparison": link.comparison,
                    "verified_at": link.verified_at,
                }
                for link in links
            ],
            "discrepancies": [_discrepancy_view(row) for row in discrepancy_rows],
            "costs": costs.cost_summary(db, shipment=shipment),
        }
    )
    return view


@router.post("/shipments/{shipment_id}/transition")
def transition_shipment(
    shipment_id: uuid.UUID,
    payload: TransitionPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    try:
        if payload.status == "cancelled":
            shipment_service.cancel_shipment(
                db,
                shipment=shipment,
                actor_id=user.id,
                reason=payload.note,
                correlation_id=_correlation(http_request),
            )
        else:
            shipment_service.transition(
                db,
                shipment=shipment,
                target=payload.status,
                actor_id=user.id,
                note=payload.note,
                location=payload.location,
                correlation_id=_correlation(http_request),
            )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _shipment_view(db, shipment)


@router.post("/shipments/{shipment_id}/register")
def register_with_carrier(
    shipment_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    if shipment.carrier_connection_id is None:
        raise _error(422, "carrier_connection_required", "shipment has no carrier connection")
    connection = scoped(
        db, IntegrationConnection, user.organization_id, shipment.carrier_connection_id
    )
    try:
        registration = carrier.register_shipment(
            db,
            shipment=shipment,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "status": registration.status,
        "carrier_reference": registration.external_reference,
        "tracking_number": registration.tracking_number,
        "attempts": registration.attempts,
        "shipment_status": shipment.status,
    }


@router.post("/shipments/{shipment_id}/registration/resolve")
def resolve_registration(
    shipment_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    if shipment.carrier_connection_id is None:
        raise _error(422, "carrier_connection_required", "shipment has no carrier connection")
    connection = scoped(
        db, IntegrationConnection, user.organization_id, shipment.carrier_connection_id
    )
    try:
        registration = carrier.resolve_registration(
            db,
            shipment=shipment,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {
        "status": registration.status,
        "carrier_reference": registration.external_reference,
        "tracking_number": registration.tracking_number,
        "shipment_status": shipment.status,
    }


@router.post("/shipments/{shipment_id}/sync-tracking")
def sync_tracking(
    shipment_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    if shipment.carrier_connection_id is None:
        raise _error(422, "carrier_connection_required", "shipment has no carrier connection")
    connection = scoped(
        db, IntegrationConnection, user.organization_id, shipment.carrier_connection_id
    )
    try:
        result = carrier.sync_tracking(
            db,
            shipment=shipment,
            connection=connection,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return result


@router.get("/connections/{connection_id}/executions")
def connection_executions(
    connection_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    """Tracking synchronization history for one carrier connection."""
    from backend.app.models import IntegrationExecution

    connection = scoped(db, IntegrationConnection, user.organization_id, connection_id)
    query = select(IntegrationExecution).where(
        IntegrationExecution.organization_id == user.organization_id,
        IntegrationExecution.connection_id == connection.id,
        IntegrationExecution.mode == "tracking",
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(IntegrationExecution.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {
        "items": [
            {
                "id": row.id,
                "external_key": row.external_key,
                "outcome": row.outcome,
                "trigger_type": row.trigger_type,
                "duration_ms": row.duration_ms,
                "records_retrieved": row.records_retrieved,
                "error_code": row.error_code,
                "error_message": row.error_message,
                "started_at": row.started_at,
                "completed_at": row.completed_at,
            }
            for row in rows
        ],
        "total": total,
    }


@router.post("/shipments/{shipment_id}/costs", status_code=201)
def add_cost(
    shipment_id: uuid.UUID,
    payload: CostPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    try:
        line = costs.add_cost_line(
            db,
            shipment=shipment,
            payload=payload.model_dump(exclude_none=True),
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": line.id, "costs": costs.cost_summary(db, shipment=shipment)}


@router.get("/shipments/{shipment_id}/costs")
def get_costs(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    return costs.cost_summary(db, shipment=shipment)


@router.post("/shipments/{shipment_id}/documents", status_code=201)
def link_document(
    shipment_id: uuid.UUID,
    payload: DocumentLinkPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    document = scoped(db, Document, user.organization_id, payload.document_id)
    try:
        link = document_service.link_document(
            db,
            shipment=shipment,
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
        "comparison": link.comparison,
    }


@router.post("/shipments/{shipment_id}/documents/{link_id}/recompare")
def recompare_document(
    shipment_id: uuid.UUID,
    link_id: uuid.UUID,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    link = scoped(db, ShipmentDocument, user.organization_id, link_id)
    document = scoped(db, Document, user.organization_id, link.document_id)
    try:
        updated = document_service.link_document(
            db,
            shipment=shipment,
            document=document,
            link_type=link.link_type,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"id": updated.id, "status": updated.status, "comparison": updated.comparison}


@router.get("/shipments/{shipment_id}/export")
def export_shipment(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    format: Literal["json", "csv"] = "json",
) -> Response:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    payload = document_service.shipment_export(db, shipment=shipment)
    if format == "csv":
        content = document_service.shipment_csv(payload)
        media = "text/csv"
        suffix = "csv"
    else:
        content = document_service.shipment_json(payload)
        media = "application/json"
        suffix = "json"
    return Response(
        content=content,
        media_type=media,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{shipment.shipment_number.lower()}-summary.{suffix}"'
            )
        },
    )


@router.get("/shipments/{shipment_id}/pdf")
def shipment_pdf(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> Response:
    from backend.app.logistics.pdf import render_shipment_pdf

    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    content, filename, checksum = render_shipment_pdf(db, shipment)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Document-SHA256": checksum,
            "X-Document-Class": "internal-reference-summary",
        },
    )


@router.get("/discrepancies")
def list_discrepancies(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    status: str | None = "open",
    category: str | None = None,
    shipment_id: uuid.UUID | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(LogisticsDiscrepancy).where(
        LogisticsDiscrepancy.organization_id == user.organization_id
    )
    if status and status != "all":
        query = query.where(LogisticsDiscrepancy.status == status)
    if category:
        query = query.where(LogisticsDiscrepancy.category == category)
    if shipment_id:
        query = query.where(LogisticsDiscrepancy.shipment_id == shipment_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(LogisticsDiscrepancy.detected_at.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return {"items": [_discrepancy_view(row) for row in rows], "total": total}


@router.post("/discrepancies/{discrepancy_id}/resolve")
def resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    payload: ResolutionPayload,
    http_request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    discrepancy = scoped(db, LogisticsDiscrepancy, user.organization_id, discrepancy_id)
    try:
        tracking_service.resolve_discrepancy(
            db,
            discrepancy=discrepancy,
            action=payload.action,
            comment=payload.comment,
            actor_id=user.id,
            correlation_id=_correlation(http_request),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _discrepancy_view(discrepancy)


@router.post("/connections/{connection_id}/test")
def test_connection(
    connection_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    connection = scoped(db, IntegrationConnection, user.organization_id, connection_id)
    try:
        result = carrier.test_connection(db, connection=connection, actor_id=user.id)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return result


def _discrepancy_view(row: LogisticsDiscrepancy) -> dict[str, Any]:
    return {
        "id": row.id,
        "shipment_id": row.shipment_id,
        "category": row.category,
        "severity": row.severity,
        "status": row.status,
        "summary": row.summary,
        "original_value": row.original_value,
        "observed_value": row.observed_value,
        "difference_days": row.difference_days,
        "difference_amount": str(row.difference_amount) if row.difference_amount else None,
        "currency_code": row.currency_code,
        "detected_at": row.detected_at,
        "resolved_at": row.resolved_at,
        "resolution_action": row.resolution_action,
        "review_comment": row.review_comment,
        "escalation_channel": row.escalation_channel,
    }


@router.get("/shipments/{shipment_id}/discrepancies")
def shipment_discrepancies(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    rows = db.scalars(
        select(LogisticsDiscrepancy)
        .where(
            LogisticsDiscrepancy.organization_id == user.organization_id,
            LogisticsDiscrepancy.shipment_id == shipment.id,
        )
        .order_by(LogisticsDiscrepancy.detected_at.desc())
    ).all()
    return {"items": [_discrepancy_view(row) for row in rows], "total": len(rows)}


@router.post("/shipments/{shipment_id}/detect")
def run_detection(
    shipment_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Writer,
) -> dict[str, Any]:
    """Re-evaluate delay, stale tracking and cost reconciliation for one shipment."""
    shipment = scoped(db, Shipment, user.organization_id, shipment_id)
    try:
        delayed = tracking_service.detect_delay(db, shipment=shipment)
        stale = tracking_service.detect_stale_tracking(db, shipment=shipment)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"delayed": delayed, "stale_tracking": stale, "status": shipment.status}
