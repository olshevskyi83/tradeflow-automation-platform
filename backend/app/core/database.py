"""Request-scoped database infrastructure. Schema is migration-owned."""

from collections.abc import Iterator
from functools import lru_cache

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    url = get_settings().database_url
    if not url:
        raise RuntimeError("TRADEFLOW_DATABASE_URL is required for database operations")
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_timeout=5)


def get_db() -> Iterator[Session]:
    try:
        factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    with factory() as db:
        yield db
