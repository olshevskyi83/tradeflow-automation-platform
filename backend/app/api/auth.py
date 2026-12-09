"""Authentication endpoints with opaque HttpOnly sessions and CSRF defense."""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.api.common import user_view
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.models import AuthenticationSession, Organization, User
from backend.app.security.auth import (
    COOKIE_NAME,
    CSRF_COOKIE,
    authenticated,
    create_session,
    hash_password,
    utc_now,
    verify_password,
)
from backend.app.security.permissions import ensure_catalog
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])


class LoginInput(BaseModel):
    organization: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


def clear_cookies(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def set_cookies(response: Response, token: str, csrf: str) -> None:
    settings = get_settings()
    age = settings.session_hours * 3600
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=age,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=age,
        path="/",
    )


@router.post("/login")
def login(
    data: LoginInput,
    response: Response,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    origin = request.headers.get("origin")
    if origin:
        allowed = set(get_settings().allowed_origins)
        allowed.add(str(request.base_url).rstrip("/"))
        if origin not in allowed:
            raise HTTPException(status_code=403, detail="origin not allowed")
    org = db.scalar(select(Organization).where(Organization.legal_id == data.organization))
    user = None
    if org and org.active:
        user = db.scalar(
            select(User).where(User.organization_id == org.id, User.email == data.email.lower())
        )
    valid = verify_password(data.password, user.password_hash if user else None)
    if (
        not user
        or not user.active
        or not valid
        or (user.locked_until and user.locked_until > utc_now())
    ):
        if user:
            user.failed_logins += 1
            if user.failed_logins >= 5:
                user.locked_until = utc_now() + timedelta(minutes=15)
            record(
                db,
                organization_id=user.organization_id,
                actor_id=user.id,
                action="auth.login_failed",
                entity_type="user",
                entity_id=user.id,
                correlation_id=request.state.correlation_id,
                outcome="failure",
            )
            db.commit()
        elif org:
            record(
                db,
                organization_id=org.id,
                actor_id=None,
                action="auth.login_failed",
                entity_type="user",
                entity_id=None,
                correlation_id=request.state.correlation_id,
                outcome="failure",
            )
            db.commit()
        raise HTTPException(status_code=401, detail="invalid credentials")
    user.failed_logins = 0
    user.locked_until = None
    ensure_catalog(db, user.organization_id)
    session, token, csrf = create_session(db, user)
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="auth.login",
        entity_type="authentication_session",
        entity_id=session.id,
        correlation_id=request.state.correlation_id,
    )
    db.commit()
    set_cookies(response, token, csrf)
    db.refresh(user)
    user = db.scalar(select(User).options(selectinload(User.roles)).where(User.id == user.id))
    assert user is not None
    return {"user": user_view(user)}


@router.post("/logout")
def logout(
    response: Response,
    request: Request,
    user: Annotated[User, Depends(authenticated)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    request.state.session.revoked_at = utc_now()
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="auth.logout",
        entity_type="authentication_session",
        entity_id=request.state.session.id,
        correlation_id=request.state.correlation_id,
    )
    db.commit()
    clear_cookies(response)
    return {"status": "logged_out"}


@router.get("/me")
def me(user: Annotated[User, Depends(authenticated)]) -> dict:
    return user_view(user)


@router.post("/password")
def change_password(
    data: PasswordChange,
    response: Response,
    request: Request,
    user: Annotated[User, Depends(authenticated)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=401, detail="invalid credentials")
    try:
        user.password_hash = hash_password(data.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sessions = db.scalars(
        select(AuthenticationSession).where(
            AuthenticationSession.organization_id == user.organization_id,
            AuthenticationSession.user_id == user.id,
            AuthenticationSession.revoked_at.is_(None),
        )
    ).all()
    for session in sessions:
        session.revoked_at = utc_now()
    record(
        db,
        organization_id=user.organization_id,
        actor_id=user.id,
        action="auth.password_changed",
        entity_type="user",
        entity_id=user.id,
        correlation_id=request.state.correlation_id,
    )
    db.commit()
    clear_cookies(response)
    return {"status": "password_changed"}
