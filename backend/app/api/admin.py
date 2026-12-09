"""Organization-scoped user and role administration."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.api.common import Page, scoped, user_view
from backend.app.core.database import get_db
from backend.app.models import AuthenticationSession, Organization, Permission, Role, User
from backend.app.security.auth import hash_password, require, utc_now
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1", tags=["administration"])


@router.get("/organizations/current")
def current_organization(
    actor: Annotated[User, Depends(require("organization.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    org = db.get(Organization, actor.organization_id)
    assert org is not None
    return {"id": org.id, "name": org.name, "legal_id": org.legal_id, "active": org.active}


class UserCreate(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    password: str


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    active: bool | None = None


class PasswordReset(BaseModel):
    password: str


class RoleAssignment(BaseModel):
    role_ids: list[uuid.UUID]


class PermissionAssignment(BaseModel):
    permission_codes: list[str]


def active_admin_count(db: Session, org_id: uuid.UUID) -> int:
    users = db.scalars(
        select(User)
        .options(selectinload(User.roles))
        .where(User.organization_id == org_id, User.active.is_(True))
    ).all()
    return sum(any(role.name == "Administrator" for role in user.roles) for user in users)


def protect_last_admin(db: Session, target: User, removes_admin: bool) -> None:
    if removes_admin and any(role.name == "Administrator" for role in target.roles):
        if active_admin_count(db, target.organization_id) <= 1:
            raise HTTPException(
                status_code=409, detail="last active administrator cannot be removed"
            )


@router.get("/users")
def list_users(
    actor: Annotated[User, Depends(require("user.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    search: str = "",
) -> dict:
    stmt = (
        select(User)
        .options(selectinload(User.roles))
        .where(User.organization_id == actor.organization_id)
    )
    if search:
        stmt = stmt.where(User.email.ilike(f"%{search[:100]}%"))
    rows = db.scalars(
        stmt.order_by(User.email, User.id).offset(page.offset).limit(page.limit)
    ).all()
    return {"items": [user_view(row) for row in rows], "limit": page.limit, "offset": page.offset}


@router.get("/users/{user_id}")
def get_user(
    user_id: uuid.UUID,
    actor: Annotated[User, Depends(require("user.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    return user_view(scoped(db, User, actor.organization_id, user_id))


@router.post("/users", status_code=201)
def create_user(
    data: UserCreate,
    request: Request,
    actor: Annotated[User, Depends(require("user.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    try:
        encoded = hash_password(data.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user = User(
        organization_id=actor.organization_id,
        email=data.email.lower(),
        display_name=data.display_name,
        password_hash=encoded,
        active=True,
    )
    db.add(user)
    db.flush()
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        correlation_id=request.state.correlation_id,
    )
    db.commit()
    return user_view(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: uuid.UUID,
    data: UserUpdate,
    request: Request,
    actor: Annotated[User, Depends(require("user.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    target = scoped(db, User, actor.organization_id, user_id)
    if data.active is False and target.active:
        protect_last_admin(db, target, True)
        for session in db.scalars(
            select(AuthenticationSession).where(
                AuthenticationSession.user_id == target.id,
                AuthenticationSession.organization_id == actor.organization_id,
                AuthenticationSession.revoked_at.is_(None),
            )
        ):
            session.revoked_at = utc_now()
    if data.display_name is not None:
        target.display_name = data.display_name
    if data.active is not None:
        target.active = data.active
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="user.modified",
        entity_type="user",
        entity_id=target.id,
        correlation_id=request.state.correlation_id,
        metadata_safe={"active": target.active},
    )
    db.commit()
    return user_view(target)


@router.put("/users/{user_id}/roles")
def assign_roles(
    user_id: uuid.UUID,
    data: RoleAssignment,
    request: Request,
    actor: Annotated[User, Depends(require("role.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    target = scoped(db, User, actor.organization_id, user_id)
    roles = db.scalars(
        select(Role).where(
            Role.organization_id == actor.organization_id, Role.id.in_(data.role_ids)
        )
    ).all()
    if len(roles) != len(set(data.role_ids)):
        raise HTTPException(status_code=404, detail="role not found")
    if not any(role.name == "Administrator" for role in roles):
        protect_last_admin(db, target, True)
    target.roles = roles
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="role.assigned",
        entity_type="user",
        entity_id=target.id,
        correlation_id=request.state.correlation_id,
        metadata_safe={"roles": sorted(role.name for role in roles)},
    )
    db.commit()
    return user_view(target)


@router.post("/users/{user_id}/password-reset")
def reset_password(
    user_id: uuid.UUID,
    data: PasswordReset,
    request: Request,
    actor: Annotated[User, Depends(require("user.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    target = scoped(db, User, actor.organization_id, user_id)
    try:
        target.password_hash = hash_password(data.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for session in db.scalars(
        select(AuthenticationSession).where(
            AuthenticationSession.user_id == target.id,
            AuthenticationSession.organization_id == actor.organization_id,
            AuthenticationSession.revoked_at.is_(None),
        )
    ):
        session.revoked_at = utc_now()
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="user.password_reset",
        entity_type="user",
        entity_id=target.id,
        correlation_id=request.state.correlation_id,
    )
    db.commit()
    return {"status": "reset"}


@router.get("/roles")
def list_roles(
    actor: Annotated[User, Depends(require("role.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    roles = db.scalars(
        select(Role)
        .options(selectinload(Role.permissions))
        .where(Role.organization_id == actor.organization_id)
        .order_by(Role.name)
    ).all()
    return [
        {"id": role.id, "name": role.name, "permissions": sorted(p.code for p in role.permissions)}
        for role in roles
    ]


@router.get("/permissions")
def list_permissions(
    _: Annotated[User, Depends(require("role.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    return [
        {"code": p.code, "description": p.description}
        for p in db.scalars(select(Permission).order_by(Permission.code))
    ]


@router.put("/roles/{role_id}/permissions")
def assign_permissions(
    role_id: uuid.UUID,
    data: PermissionAssignment,
    request: Request,
    actor: Annotated[User, Depends(require("role.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    role = scoped(db, Role, actor.organization_id, role_id)
    if role.name == "Administrator":
        raise HTTPException(status_code=409, detail="administrator policy is immutable")
    permissions = db.scalars(
        select(Permission).where(Permission.code.in_(data.permission_codes))
    ).all()
    if len(permissions) != len(set(data.permission_codes)):
        raise HTTPException(status_code=404, detail="permission not found")
    role.permissions = permissions
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action="role.permissions_changed",
        entity_type="role",
        entity_id=role.id,
        correlation_id=request.state.correlation_id,
        metadata_safe={"permissions": sorted(p.code for p in permissions)},
    )
    db.commit()
    return {
        "id": role.id,
        "name": role.name,
        "permissions": sorted(p.code for p in role.permissions),
    }
