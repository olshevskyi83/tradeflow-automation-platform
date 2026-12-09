"""Domain metric groups computed with bounded SQL aggregation queries."""

import uuid
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalRequest,
    Document,
    DocumentExtraction,
    DocumentProcessingJob,
    IntegrationConnection,
    IntegrationExecution,
    LogisticsDiscrepancy,
    ProcurementDiscrepancy,
    PurchaseOrder,
    PurchaseRequest,
    ReconciliationRecord,
    Shipment,
    ShipmentCostLine,
    Supplier,
    SupplierCatalogSnapshot,
    SupplierConfirmation,
    SupplierDiscrepancy,
    SupplierOrderRouting,
)
from backend.app.reporting.aggregations import (
    RESOLVED_DISCREPANCY,
    TERMINAL_EXECUTION,
    Filters,
    count_where,
    daily_series,
    exchange_rate_coverage,
    grouped_counts,
    money_by_currency,
    normalize_amounts,
    ratio,
    window,
)
from backend.app.reporting.periods import Period


def order_filters(filters: Filters) -> list[Any]:
    conditions: list[Any] = []
    if filters.supplier_id:
        conditions.append(PurchaseOrder.supplier_id == filters.supplier_id)
    if filters.status:
        conditions.append(PurchaseOrder.status == filters.status)
    if filters.currency:
        conditions.append(PurchaseOrder.currency_code == filters.currency)
    return conditions


def shipment_filters(filters: Filters) -> list[Any]:
    conditions: list[Any] = []
    if filters.supplier_id:
        conditions.append(Shipment.supplier_id == filters.supplier_id)
    if filters.status:
        conditions.append(Shipment.status == filters.status)
    if filters.currency:
        conditions.append(Shipment.currency_code == filters.currency)
    if filters.mode:
        conditions.append(Shipment.mode == filters.mode)
    return conditions


def procurement(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    order_conditions = order_filters(filters)
    request_status = grouped_counts(
        db, PurchaseRequest, PurchaseRequest.status, organization_id, period
    )
    order_status = grouped_counts(
        db, PurchaseOrder, PurchaseOrder.status, organization_id, period, *order_conditions
    )
    pending = (
        db.scalar(
            select(func.count(ApprovalRequest.id))
            .join(
                PurchaseOrder,
                and_(
                    PurchaseOrder.id == ApprovalRequest.order_id,
                    PurchaseOrder.organization_id == ApprovalRequest.organization_id,
                ),
            )
            .where(
                ApprovalRequest.organization_id == organization_id,
                ApprovalRequest.status == "pending",
                window(PurchaseOrder.created_at, period),
                *order_conditions,
            )
        )
        or 0
    )
    approval_seconds = db.scalar(
        select(
            func.avg(func.extract("epoch", ApprovalRequest.decided_at - ApprovalRequest.created_at))
        ).where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.decided_at.is_not(None),
            window(ApprovalRequest.decided_at, period),
        )
    )
    routed = (
        db.scalar(
            select(func.count(SupplierOrderRouting.id))
            .join(
                PurchaseOrder,
                and_(
                    PurchaseOrder.id == SupplierOrderRouting.order_id,
                    PurchaseOrder.organization_id == SupplierOrderRouting.organization_id,
                ),
            )
            .where(
                SupplierOrderRouting.organization_id == organization_id,
                window(SupplierOrderRouting.created_at, period),
                *order_conditions,
            )
        )
        or 0
    )
    confirmed = (
        db.scalar(
            select(func.count(func.distinct(SupplierConfirmation.order_id))).where(
                SupplierConfirmation.organization_id == organization_id,
                SupplierConfirmation.status == "complete",
                window(SupplierConfirmation.created_at, period),
            )
        )
        or 0
    )
    open_discrepancies = count_where(
        db,
        ProcurementDiscrepancy,
        organization_id,
        period,
        ProcurementDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
    )
    return {
        "procurement.requests": count_where(db, PurchaseRequest, organization_id, period),
        "procurement.orders": int(sum(order_status.values())),
        "procurement.pending_approvals": int(pending),
        "procurement.value_by_currency": money_by_currency(
            db,
            PurchaseOrder,
            PurchaseOrder.total_amount,
            PurchaseOrder.currency_code,
            organization_id,
            period,
        ),
        "procurement.avg_approval_hours": (
            round(float(approval_seconds) / 3600, 2) if approval_seconds is not None else None
        ),
        "procurement.confirmation_rate": ratio(confirmed, routed),
        "procurement.open_discrepancies": open_discrepancies,
        "breakdowns": {
            "request_status": request_status,
            "order_status": order_status,
            "confirmation": {"confirmed": int(confirmed), "routed": int(routed)},
        },
        "series": daily_series(db, PurchaseOrder, organization_id, period, *order_conditions),
    }


def suppliers(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    supplier_conditions: list[Any] = []
    if filters.supplier_id:
        supplier_conditions.append(Supplier.id == filters.supplier_id)
    active = (
        db.scalar(
            select(func.count(Supplier.id)).where(
                Supplier.organization_id == organization_id,
                Supplier.active.is_(True),
                *supplier_conditions,
            )
        )
        or 0
    )
    availability = grouped_counts(
        db, SupplierCatalogSnapshot, SupplierCatalogSnapshot.available, organization_id, period
    )
    previous_amount = func.lag(SupplierCatalogSnapshot.amount).over(
        partition_by=SupplierCatalogSnapshot.supplier_product_id,
        order_by=SupplierCatalogSnapshot.captured_at,
    )
    previous_lead = func.lag(SupplierCatalogSnapshot.lead_days).over(
        partition_by=SupplierCatalogSnapshot.supplier_product_id,
        order_by=SupplierCatalogSnapshot.captured_at,
    )
    snapshots = (
        select(
            SupplierCatalogSnapshot.amount.label("amount"),
            SupplierCatalogSnapshot.lead_days.label("lead_days"),
            previous_amount.label("previous_amount"),
            previous_lead.label("previous_lead"),
            SupplierCatalogSnapshot.captured_at.label("captured_at"),
        )
        .where(SupplierCatalogSnapshot.organization_id == organization_id)
        .subquery()
    )
    start_at, end_at = period.bounds()
    changed = db.execute(
        select(
            func.count().filter(snapshots.c.amount != snapshots.c.previous_amount),
            func.count().filter(snapshots.c.lead_days != snapshots.c.previous_lead),
        ).where(
            snapshots.c.captured_at >= start_at,
            snapshots.c.captured_at < end_at,
            snapshots.c.previous_amount.is_not(None),
        )
    ).first()
    processed = (
        db.scalar(
            select(func.count(SupplierConfirmation.id)).where(
                SupplierConfirmation.organization_id == organization_id,
                SupplierConfirmation.processed_at.is_not(None),
                window(SupplierConfirmation.processed_at, period),
            )
        )
        or 0
    )
    complete = (
        db.scalar(
            select(func.count(SupplierConfirmation.id)).where(
                SupplierConfirmation.organization_id == organization_id,
                SupplierConfirmation.processed_at.is_not(None),
                SupplierConfirmation.status == "complete",
                window(SupplierConfirmation.processed_at, period),
            )
        )
        or 0
    )
    discrepancy_status = grouped_counts(
        db, SupplierDiscrepancy, SupplierDiscrepancy.status, organization_id, period
    )
    rows = db.execute(
        select(IntegrationExecution.outcome, func.count(IntegrationExecution.id))
        .join(
            IntegrationConnection,
            and_(
                IntegrationConnection.id == IntegrationExecution.connection_id,
                IntegrationConnection.organization_id == IntegrationExecution.organization_id,
            ),
        )
        .where(
            IntegrationExecution.organization_id == organization_id,
            IntegrationConnection.connector_type.in_(("supplier_rest", "supplier_sftp")),
            IntegrationExecution.completed_at.is_not(None),
            window(IntegrationExecution.completed_at, period),
        )
        .group_by(IntegrationExecution.outcome)
    ).all()
    outcome_counts = {str(outcome): int(total) for outcome, total in rows}
    succeeded = outcome_counts.get("succeeded", 0)
    terminal = sum(outcome_counts.get(key, 0) for key in TERMINAL_EXECUTION)
    return {
        "suppliers.active": int(active),
        "suppliers.catalog_items": {
            "available": availability.get("True", 0),
            "unavailable": availability.get("False", 0),
            "total": int(sum(availability.values())),
        },
        "suppliers.price_changes": int(changed[0]) if changed else 0,
        "suppliers.lead_time_changes": int(changed[1]) if changed and changed[1] else 0,
        "suppliers.confirmation_accuracy": ratio(complete, processed),
        "suppliers.discrepancies": int(sum(discrepancy_status.values())),
        "suppliers.integration_success_rate": ratio(succeeded, terminal),
        "breakdowns": {"availability": availability, "discrepancy_status": discrepancy_status},
    }


def logistics(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    conditions = shipment_filters(filters)
    status_counts = grouped_counts(
        db, Shipment, Shipment.status, organization_id, period, *conditions
    )
    mode_counts = grouped_counts(db, Shipment, Shipment.mode, organization_id, period, *conditions)
    terminal = {"delivered", "cancelled"}
    active = sum(total for key, total in status_counts.items() if key not in terminal)
    today = period.end
    delayed = (
        db.scalar(
            select(func.count(Shipment.id)).where(
                Shipment.organization_id == organization_id,
                Shipment.planned_arrival.is_not(None),
                Shipment.planned_arrival < today,
                Shipment.status.not_in(terminal),
                *conditions,
            )
        )
        or 0
    )
    delivered_rows = db.execute(
        select(
            func.count(Shipment.id),
            func.count().filter(Shipment.actual_arrival <= Shipment.planned_arrival),
            func.avg(Shipment.actual_arrival - Shipment.actual_departure),
        ).where(
            Shipment.organization_id == organization_id,
            Shipment.status == "delivered",
            window(Shipment.updated_at, period),
            *conditions,
        )
    ).first()
    delivered_total = int(delivered_rows[0] or 0) if delivered_rows else 0
    on_time = int(delivered_rows[1] or 0) if delivered_rows else 0
    transit_days = delivered_rows[2] if delivered_rows else None
    costs = money_by_currency(
        db,
        ShipmentCostLine,
        ShipmentCostLine.amount,
        ShipmentCostLine.currency_code,
        organization_id,
        period,
    )
    open_discrepancies = count_where(
        db,
        LogisticsDiscrepancy,
        organization_id,
        period,
        LogisticsDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
    )
    return {
        "logistics.active_shipments": int(active),
        "logistics.shipments_by_mode": mode_counts,
        "logistics.shipments_by_status": status_counts,
        "logistics.on_time_delivery_rate": ratio(on_time, delivered_total),
        "logistics.delayed_shipments": int(delayed),
        "logistics.avg_transit_days": (
            round(float(transit_days), 2) if transit_days is not None else None
        ),
        "logistics.transport_cost_by_currency": costs,
        "logistics.open_discrepancies": open_discrepancies,
        "breakdowns": {"modes": mode_counts, "statuses": status_counts},
        "series": daily_series(db, Shipment, organization_id, period, *conditions),
    }


def finance(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    order_conditions = order_filters(filters)
    reconciled = count_where(
        db,
        ReconciliationRecord,
        organization_id,
        period,
        ReconciliationRecord.status == "balanced",
    )
    confirmed_orders = (
        db.scalar(
            select(func.count(PurchaseOrder.id)).where(
                PurchaseOrder.organization_id == organization_id,
                PurchaseOrder.status.in_(("confirmed", "partially_confirmed")),
                window(PurchaseOrder.created_at, period),
                *order_conditions,
            )
        )
        or 0
    )
    balanced_orders = (
        db.scalar(
            select(func.count(func.distinct(ReconciliationRecord.order_id))).where(
                ReconciliationRecord.organization_id == organization_id,
                ReconciliationRecord.status == "balanced",
                window(ReconciliationRecord.created_at, period),
            )
        )
        or 0
    )
    discrepancies = (
        db.scalar(
            select(func.count(ReconciliationRecord.id)).where(
                ReconciliationRecord.organization_id == organization_id,
                ReconciliationRecord.difference > 0,
                window(ReconciliationRecord.created_at, period),
            )
        )
        or 0
    )
    amounts = money_by_currency(
        db,
        PurchaseOrder,
        PurchaseOrder.total_amount,
        PurchaseOrder.currency_code,
        organization_id,
        period,
    )
    coverage = exchange_rate_coverage(db, organization_id, list(amounts), period.end)
    normalized = normalize_amounts(amounts, coverage)
    transport = money_by_currency(
        db,
        ShipmentCostLine,
        ShipmentCostLine.amount,
        ShipmentCostLine.currency_code,
        organization_id,
        period,
    )
    return {
        "finance.reconciled_orders": reconciled,
        "finance.unreconciled_orders": max(0, int(confirmed_orders) - int(balanced_orders)),
        "finance.financial_discrepancies": int(discrepancies),
        "finance.rate_coverage": {
            "resolved": len(coverage["resolved"]),
            "missing": len(coverage["missing"]),
            "stale": len(coverage["stale"]),
        },
        "finance.amounts_by_currency": amounts,
        "finance.normalized_total": normalized,
        "breakdowns": {
            "rate_coverage": coverage,
            "transport_cost_by_currency": transport,
        },
    }


def documents(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    status_counts = grouped_counts(db, Document, Document.status, organization_id, period)
    extraction_rows = db.execute(
        select(DocumentExtraction.status, func.count(DocumentExtraction.id))
        .join(
            Document,
            and_(
                Document.id == DocumentExtraction.document_id,
                Document.organization_id == DocumentExtraction.organization_id,
            ),
        )
        .where(Document.organization_id == organization_id, window(Document.created_at, period))
        .group_by(DocumentExtraction.status)
    ).all()
    extraction_counts = {str(status): int(total) for status, total in extraction_rows}
    succeeded = extraction_counts.get("succeeded", 0)
    total_revisions = sum(extraction_counts.values())
    awaiting = sum(
        total
        for key, total in status_counts.items()
        if key in {"ready_for_review", "validation_failed", "uploaded"}
    )
    failed_jobs = count_where(
        db,
        DocumentProcessingJob,
        organization_id,
        period,
        DocumentProcessingJob.status == "failed",
    )
    return {
        "documents.processed": status_counts,
        "documents.ocr_success_rate": ratio(succeeded, total_revisions),
        "documents.awaiting_review": int(awaiting),
        "documents.failed_jobs": failed_jobs,
        "breakdowns": {"statuses": status_counts, "extraction_statuses": extraction_counts},
        "series": daily_series(db, Document, organization_id, period),
    }


def integrations(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    outcome_counts = grouped_counts(
        db,
        IntegrationExecution,
        IntegrationExecution.outcome,
        organization_id,
        period,
    )
    succeeded = outcome_counts.get("succeeded", 0)
    terminal = sum(outcome_counts.get(key, 0) for key in TERMINAL_EXECUTION)
    failures = (
        db.scalar(
            select(func.count(IntegrationExecution.id)).where(
                IntegrationExecution.organization_id == organization_id,
                IntegrationExecution.outcome == "failed",
                window(IntegrationExecution.created_at, period),
            )
        )
        or 0
    )
    return {
        "integrations.executions": outcome_counts,
        "integrations.success_rate": ratio(succeeded, terminal),
        "integrations.recent_failures": int(failures),
        "breakdowns": {"outcomes": outcome_counts},
    }


def exceptions(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    procurement_open = (
        db.scalar(
            select(func.count(ProcurementDiscrepancy.id)).where(
                ProcurementDiscrepancy.organization_id == organization_id,
                ProcurementDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
            )
        )
        or 0
    )
    supplier_open = (
        db.scalar(
            select(func.count(SupplierDiscrepancy.id)).where(
                SupplierDiscrepancy.organization_id == organization_id,
                SupplierDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
            )
        )
        or 0
    )
    logistics_open = (
        db.scalar(
            select(func.count(LogisticsDiscrepancy.id)).where(
                LogisticsDiscrepancy.organization_id == organization_id,
                LogisticsDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
            )
        )
        or 0
    )
    failed_jobs = (
        db.scalar(
            select(func.count(DocumentProcessingJob.id)).where(
                DocumentProcessingJob.organization_id == organization_id,
                DocumentProcessingJob.status == "failed",
            )
        )
        or 0
    )
    return {
        "exceptions.open_total": int(
            procurement_open + supplier_open + logistics_open + failed_jobs
        ),
        "breakdowns": {
            "procurement_open": int(procurement_open),
            "supplier_open": int(supplier_open),
            "logistics_open": int(logistics_open),
            "document_jobs_failed": int(failed_jobs),
        },
    }
