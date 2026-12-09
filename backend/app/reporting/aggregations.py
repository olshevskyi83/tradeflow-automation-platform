"""Server-side SQL aggregation for dashboards, workspaces and exports."""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import ExchangeRate
from backend.app.reporting.periods import Period

RESOLVED_DISCREPANCY = ("accepted", "rejected", "cancelled")
TERMINAL_EXECUTION = ("succeeded", "failed")
ROUND = 4


@dataclass(frozen=True)
class Filters:
    """Optional organization-scoped filters shared by dashboards, drills and exports."""

    supplier_id: uuid.UUID | None = None
    status: str | None = None
    currency: str | None = None
    mode: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "supplier_id": str(self.supplier_id) if self.supplier_id else None,
            "status": self.status,
            "currency": self.currency,
            "mode": self.mode,
        }


def ratio(numerator: int | float | None, denominator: int | float | None) -> dict[str, Any]:
    """Return a ratio with explicit handling for empty data and zero denominators."""
    if not denominator:
        return {
            "value": None,
            "numerator": int(numerator or 0),
            "denominator": int(denominator or 0),
            "reason": "no_data" if not numerator else "zero_denominator",
        }
    return {
        "value": round(float(numerator or 0) / float(denominator), ROUND),
        "numerator": int(numerator or 0),
        "denominator": int(denominator),
    }


def money(value: Decimal | None) -> str:
    return str((value or Decimal("0")).quantize(Decimal("0.01")))


def window(column, period: Period):
    start_at, end_at = period.bounds()
    return and_(column >= start_at, column < end_at)


def count_where(db: Session, model, organization_id: uuid.UUID, period: Period, *conditions) -> int:
    return (
        db.scalar(
            select(func.count(model.id)).where(
                model.organization_id == organization_id,
                window(model.created_at, period),
                *conditions,
            )
        )
        or 0
    )


def grouped_counts(
    db: Session, model, column, organization_id: uuid.UUID, period: Period, *conditions
) -> dict[str, int]:
    rows = db.execute(
        select(column, func.count(model.id))
        .where(
            model.organization_id == organization_id,
            window(model.created_at, period),
            *conditions,
        )
        .group_by(column)
        .order_by(column)
    ).all()
    return {str(key): int(total) for key, total in rows}


def money_by_currency(
    db: Session,
    model,
    amount_column,
    currency_column,
    organization_id: uuid.UUID,
    period: Period,
) -> dict[str, str]:
    rows = db.execute(
        select(currency_column, func.sum(amount_column))
        .where(model.organization_id == organization_id, window(model.created_at, period))
        .group_by(currency_column)
        .order_by(currency_column)
    ).all()
    return {str(currency): money(total) for currency, total in rows}


def daily_series(
    db: Session,
    model,
    organization_id: uuid.UUID,
    period: Period,
    *conditions,
    date_column=None,
) -> list[dict[str, Any]]:
    """Count records per UTC day for chart rendering; empty days are filled with zero."""
    column = date_column if date_column is not None else model.created_at
    rows = db.execute(
        select(func.date(column), func.count(model.id))
        .where(model.organization_id == organization_id, window(column, period), *conditions)
        .group_by(func.date(column))
    ).all()
    counts = {str(row[0]): int(row[1]) for row in rows}
    series: list[dict[str, Any]] = []
    cursor = period.start
    while cursor <= period.end:
        key = cursor.isoformat()
        series.append({"date": key, "count": counts.get(key, 0)})
        cursor += timedelta(days=1)
    return series


def exchange_rate_coverage(
    db: Session, organization_id: uuid.UUID, currencies: list[str], as_of: date
) -> dict[str, Any]:
    """Latest rate per currency as of the period end, with missing and stale detection."""
    settings = get_settings()
    base = settings.procurement_base_currency
    stale_days = settings.reporting_rate_stale_days
    resolved: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    stale: list[str] = []
    for currency in sorted(set(currencies)):
        if currency == base:
            resolved[currency] = {
                "rate": "1",
                "rate_date": as_of.isoformat(),
                "source": "base_currency",
            }
            continue
        row = db.execute(
            select(ExchangeRate.rate, ExchangeRate.effective_date, ExchangeRate.source)
            .where(
                ExchangeRate.base_code == currency,
                ExchangeRate.quote_code == base,
                ExchangeRate.effective_date <= as_of,
            )
            .order_by(ExchangeRate.effective_date.desc())
            .limit(1)
        ).first()
        if row is None:
            missing.append(currency)
            continue
        rate, effective, source = row
        resolved[currency] = {
            "rate": str(rate),
            "rate_date": effective.isoformat(),
            "source": source,
        }
        if (as_of - effective).days > stale_days:
            stale.append(currency)
    return {
        "base_currency": base,
        "as_of": as_of.isoformat(),
        "stale_after_days": stale_days,
        "resolved": resolved,
        "missing": missing,
        "stale": stale,
    }


def normalize_amounts(amounts: dict[str, str], coverage: dict[str, Any]) -> dict[str, Any]:
    """Convert per-currency totals with resolved rates; unconverted currencies stay listed."""
    base = coverage["base_currency"]
    total = Decimal("0")
    converted: list[dict[str, str]] = []
    unconverted: list[str] = []
    for currency, amount in sorted(amounts.items()):
        rate_info = coverage["resolved"].get(currency)
        if rate_info is None:
            unconverted.append(currency)
            continue
        converted_amount = (Decimal(amount) * Decimal(rate_info["rate"])).quantize(Decimal("0.01"))
        total += converted_amount
        converted.append(
            {
                "currency": currency,
                "amount": amount,
                "rate": rate_info["rate"],
                "rate_date": rate_info["rate_date"],
                "source": rate_info["source"],
                "converted": str(converted_amount),
            }
        )
    return {
        "base_currency": base,
        "total": str(total.quantize(Decimal("0.01"))),
        "components": converted,
        "unconverted_currencies": unconverted,
        "complete": not unconverted,
    }
