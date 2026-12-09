from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from backend.app.core.database import get_engine

router = APIRouter(tags=["health"])
ROOT = Path(__file__).resolve().parents[3]


@lru_cache
def expected_revision() -> str:
    """Resolve the migration head from the script directory instead of hardcoding it."""
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "backend/migrations"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise RuntimeError("no Alembic head revision found")
    return head


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/health/ready")
def ready() -> dict[str, str]:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            if revision != expected_revision():
                raise RuntimeError("migration revision mismatch")
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="database unavailable or migration pending"
        ) from exc
    return {"status": "ready"}
