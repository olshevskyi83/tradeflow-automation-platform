"""Argon2id and opaque server-side cookie sessions."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.models import AuthenticationSession, Role, User

COOKIE_NAME = "tradeflow_session"
CSRF_COOKIE = "tradeflow_csrf"
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, type=Type.ID)
DUMMY_HASH = HASHER.hash("a-never-valid-password-placeholder")


def password_valid(password: str) -> bool:
    return (
        len(password) >= 14
        and len(password) <= 256
        and any(c.islower() for c in password)
        and any(c.isupper() for c in password)
        and any(c.isdigit() for c in password)
        and any(not c.isalnum() for c in password)
    )


def hash_password(password: str) -> str:
    if not password_valid(password):
        raise ValueError("password must be 14–256 characters with upper, lower, digit and symbol")
    return HASHER.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    try:
        return HASHER.verify(stored_hash or DUMMY_HASH, password)
    except (VerifyMismatchError, Exception):
        return False


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


def create_session(db: Session, user: User) -> tuple[AuthenticationSession, str, str]:
    token = secrets.token_urlsafe(48)
    csrf = secrets.token_urlsafe(32)
    record = AuthenticationSession(
        organization_id=user.organization_id,
        user_id=user.id,
        token_hash=token_digest(token),
        csrf_hash=token_digest(csrf),
        expires_at=utc_now() + timedelta(hours=get_settings().session_hours),
    )
    db.add(record)
    db.flush()
    return record, token, csrf


def authenticated(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="authentication required")
    record = db.scalar(
        select(AuthenticationSession).where(AuthenticationSession.token_hash == token_digest(token))
    )
    if not record or record.revoked_at or record.expires_at <= utc_now():
        raise HTTPException(status_code=401, detail="session invalid or expired")
    user = db.scalar(
        select(User)
        .options(selectinload(User.roles).selectinload(Role.permissions))
        .where(User.id == record.user_id, User.organization_id == record.organization_id)
    )
    if not user or not user.active:
        raise HTTPException(status_code=401, detail="account unavailable")
    request.state.session = record
    request.state.user = user
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        csrf = request.headers.get("X-CSRF-Token", "")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if (
            not csrf
            or not cookie
            or not secrets.compare_digest(csrf, cookie)
            or not secrets.compare_digest(token_digest(csrf), record.csrf_hash)
        ):
            raise HTTPException(status_code=403, detail="csrf validation failed")
    return user


def require(code: str):
    def check(user: Annotated[User, Depends(authenticated)]) -> User:
        if code not in {p.code for role in user.roles for p in role.permissions}:
            raise HTTPException(status_code=403, detail="permission denied")
        return user

    return check
