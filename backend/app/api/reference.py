"""Currency reference, synthetic rate storage, and read-only audit API."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.common import Page
from backend.app.core.database import get_db
from backend.app.models import AuditEvent, Currency, ExchangeRate, User
from backend.app.security.auth import require
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1", tags=["reference and audit"])


class CurrencyData(BaseModel):
    code: str = Field(pattern=r"^[A-Z]{3}$")
    name: str = Field(min_length=1, max_length=80)
    minor_units: int = Field(ge=0, le=4)
    active: bool = True


class RateData(BaseModel):
    base_code: str = Field(pattern=r"^[A-Z]{3}$")
    quote_code: str = Field(pattern=r"^[A-Z]{3}$")
    rate: Decimal = Field(gt=0, max_digits=24, decimal_places=10)
    effective_date: date
    source: str = Field(min_length=1, max_length=100)


@router.get("/currencies")
def currencies(
    _: Annotated[User, Depends(require("currency.read"))], db: Annotated[Session, Depends(get_db)]
) -> list[dict]:
    return [
        {"code": x.code, "name": x.name, "minor_units": x.minor_units, "active": x.active}
        for x in db.scalars(select(Currency).order_by(Currency.code))
    ]


@router.put("/currencies/{code}")
def put_currency(
    code: str,
    data: CurrencyData,
    request: Request,
    actor: Annotated[User, Depends(require("currency.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    if code != data.code:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail="currency code mismatch")
    obj = db.get(Currency, code)
    if obj is None:
        obj = Currency(**data.model_dump())
        db.add(obj)
    else:
        obj.name, obj.minor_units, obj.active = data.name, data.minor_units, data.active
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="currency.modified",
        entity_type="currency",
        entity_id=None,
        correlation_id=request.state.correlation_id,
        metadata_safe={"code": code},
    )
    db.commit()
    return {
        "code": obj.code,
        "name": obj.name,
        "minor_units": obj.minor_units,
        "active": obj.active,
    }


@router.get("/exchange-rates")
def rates(
    _: Annotated[User, Depends(require("currency.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    base_code: str | None = None,
    quote_code: str | None = None,
) -> dict:
    stmt = select(ExchangeRate)
    if base_code:
        stmt = stmt.where(ExchangeRate.base_code == base_code)
    if quote_code:
        stmt = stmt.where(ExchangeRate.quote_code == quote_code)
    rows = db.scalars(
        stmt.order_by(ExchangeRate.effective_date.desc(), ExchangeRate.id)
        .offset(page.offset)
        .limit(page.limit)
    )
    return {
        "items": [
            {
                "id": x.id,
                "base_code": x.base_code,
                "quote_code": x.quote_code,
                "rate": x.rate,
                "effective_date": x.effective_date,
                "source": x.source,
                "imported_at": x.imported_at,
            }
            for x in rows
        ],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/exchange-rates", status_code=201)
def create_rate(
    data: RateData,
    request: Request,
    actor: Annotated[User, Depends(require("currency.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    from fastapi import HTTPException

    if (
        data.base_code == data.quote_code
        or not db.get(Currency, data.base_code)
        or not db.get(Currency, data.quote_code)
    ):
        raise HTTPException(status_code=422, detail="invalid currency pair")
    obj = ExchangeRate(**data.model_dump())
    db.add(obj)
    db.flush()
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="exchange_rate.created",
        entity_type="exchange_rate",
        entity_id=obj.id,
        correlation_id=request.state.correlation_id,
        metadata_safe={"source": obj.source, "base": obj.base_code, "quote": obj.quote_code},
    )
    db.commit()
    return {"id": obj.id, **data.model_dump()}


@router.get("/audit-events")
def audit_events(
    actor: Annotated[User, Depends(require("audit.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    action: str | None = None,
    actor_id: uuid.UUID | None = None,
) -> dict:
    stmt = select(AuditEvent).where(AuditEvent.organization_id == actor.organization_id)
    if action:
        stmt = stmt.where(AuditEvent.action == action[:100])
    if actor_id:
        stmt = stmt.where(AuditEvent.actor_id == actor_id)
    rows = db.scalars(
        stmt.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id)
        .offset(page.offset)
        .limit(page.limit)
    )
    return {
        "items": [
            {
                "id": x.id,
                "organization_id": x.organization_id,
                "actor_id": x.actor_id,
                "actor_type": x.actor_type,
                "action": x.action,
                "entity_type": x.entity_type,
                "entity_id": x.entity_id,
                "outcome": x.outcome,
                "correlation_id": x.correlation_id,
                "metadata_safe": x.metadata_safe,
                "occurred_at": x.occurred_at,
            }
            for x in rows
        ],
        "limit": page.limit,
        "offset": page.offset,
    }
