"""Daily exchange-rate ingestion scheduling (idempotent per organization and effective date)."""

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import ExchangeRateImport, Organization
from backend.app.procurement import fx


def _ingested(db: Session, *, organization_id, effective_date: date) -> bool:
    return (
        db.scalar(
            select(ExchangeRateImport.id).where(
                ExchangeRateImport.organization_id == organization_id,
                ExchangeRateImport.effective_date == effective_date,
                ExchangeRateImport.status.in_(("succeeded", "skipped")),
            )
        )
        is not None
    )


def rates_are_due(db: Session, *, organization_id, now: datetime | None = None) -> bool:
    """Rates are due when no successful import exists for the effective (UTC) date."""
    moment = now or datetime.now(UTC)
    return not _ingested(db, organization_id=organization_id, effective_date=moment.date())


def run_daily_ingestion(
    db: Session,
    *,
    provider_name: str | None = None,
    now: datetime | None = None,
    mode: str = "scheduled",
) -> list[ExchangeRateImport]:
    """Ingest once per organization per day; repeated calls skip already ingested dates."""
    moment = now or datetime.now(UTC)
    created: list[ExchangeRateImport] = []
    organizations = db.scalars(select(Organization).order_by(Organization.created_at)).all()
    for organization in organizations:
        if not rates_are_due(db, organization_id=organization.id, now=moment):
            continue
        record = fx.ingest(
            db,
            organization_id=organization.id,
            effective_date=moment.date(),
            provider_name=provider_name,
            currencies=["USD", "HKD", "CNY"],
            mode=mode,
        )
        created.append(record)
    return created
