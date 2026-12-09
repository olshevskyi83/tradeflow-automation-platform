"""Dashboard composition, freshness indicators and metric comparison."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import (
    Document,
    ExchangeRate,
    IntegrationExecution,
    PurchaseOrder,
    Shipment,
)
from backend.app.reporting import domains
from backend.app.reporting.aggregations import Filters
from backend.app.reporting.metrics import GROUP_LABELS, METRICS, metric_catalog
from backend.app.reporting.periods import Period, change, completeness, previous_period

DOMAINS = {
    "procurement": domains.procurement,
    "suppliers": domains.suppliers,
    "logistics": domains.logistics,
    "finance": domains.finance,
    "documents": domains.documents,
    "integrations": domains.integrations,
    "exceptions": domains.exceptions,
}

WORKSpace_DOMAIN = {
    "procurement_performance": "procurement",
    "supplier_performance": "suppliers",
    "shipment_performance": "logistics",
    "transport_costs": "logistics",
    "financial_reconciliation": "finance",
    "document_processing": "documents",
    "integration_reliability": "integrations",
    "operational_discrepancies": "exceptions",
    "dashboard_summary": None,
}


def _scalar(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def data_freshness(db: Session, organization_id: uuid.UUID) -> dict[str, Any]:
    """Report the most recent operational timestamps so staleness is visible."""

    def latest(model, column) -> str | None:
        moment = db.scalar(select(func.max(column)).where(model.organization_id == organization_id))
        return moment.isoformat() if moment else None

    rate = db.scalar(
        select(func.max(ExchangeRate.effective_date)).where(ExchangeRate.quote_code == "USD")
    )
    return {
        "purchase_orders_updated_at": latest(PurchaseOrder, PurchaseOrder.updated_at),
        "shipments_updated_at": latest(Shipment, Shipment.updated_at),
        "documents_created_at": latest(Document, Document.created_at),
        "integrations_completed_at": latest(
            IntegrationExecution, IntegrationExecution.completed_at
        ),
        "latest_exchange_rate_date": rate.isoformat() if rate else None,
        "evaluated_at_utc": datetime.now(UTC).isoformat(),
    }


def _group(name: str, current: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    for key, value in current.items():
        if key in ("breakdowns", "series"):
            continue
        previous_value = prior.get(key)
        metrics[key] = {
            "definition": METRICS[key],
            "value": value,
            "previous_value": previous_value,
            "change": (
                change(_scalar(value), _scalar(previous_value))
                if _scalar(value) is not None
                else {"absolute": None, "percent": None, "reason": "non_scalar_metric"}
            ),
        }
    return {
        "label": GROUP_LABELS[name],
        "metrics": metrics,
        "breakdowns": current.get("breakdowns", {}),
        "series": current.get("series", []),
    }


def dashboard(
    db: Session,
    *,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    today: date | None = None,
) -> dict[str, Any]:
    """Compose the authoritative management dashboard with previous-period comparison."""
    prior = previous_period(period)
    current = compute(db, organization_id, period, filters)
    earlier = compute(db, organization_id, prior, filters)
    groups = {name: _group(name, current[name], earlier[name]) for name in DOMAINS}
    return {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "period": period.as_dict(),
        "previous_period": prior.as_dict(),
        "completeness": completeness(period, today),
        "filters": filters.as_dict(),
        "reporting_currency": {
            "base": get_settings().procurement_base_currency,
            "note": (
                "Per-currency values are reported separately; conversions use the base "
                "currency rate on or before the period end."
            ),
        },
        "freshness": data_freshness(db, organization_id),
        "groups": groups,
        "metric_catalog": metric_catalog(),
    }


def compute(
    db: Session, organization_id: uuid.UUID, period: Period, filters: Filters
) -> dict[str, Any]:
    """Compute every domain in one call; reused by exports so numbers cannot diverge."""
    result: dict[str, Any] = {}
    for name, function in DOMAINS.items():
        result[name] = function(db, organization_id, period, filters)
    return result
