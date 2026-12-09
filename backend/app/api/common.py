"""Shared pagination, tenant lookups, and safe response projections."""

import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import User


class Page(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


def scoped[T](db: Session, model: type[T], organization_id: uuid.UUID, entity_id: uuid.UUID) -> T:
    obj = db.scalar(
        select(model).where(model.id == entity_id, model.organization_id == organization_id)
    )
    if obj is None:
        raise HTTPException(status_code=404, detail="resource not found")
    return obj


def user_view(user: User) -> dict:
    return {
        "id": user.id,
        "organization_id": user.organization_id,
        "email": user.email,
        "display_name": user.display_name,
        "active": user.active,
        "roles": sorted(role.name for role in user.roles),
        "permissions": sorted({p.code for role in user.roles for p in role.permissions}),
    }
