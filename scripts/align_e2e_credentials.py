"""Align seeded synthetic-organization credentials with TRADEFLOW_E2E_PASSWORD.

Safety guards (TD-022): the tool only runs against an explicitly identified test database and
refuses production-oriented environments or database names.
"""

import os
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.models import Organization, User
from backend.app.security.auth import hash_password

ORGS = ("SYNTHETIC-01", "SYNTHETIC-02")
ALLOWED_ENVIRONMENTS = {"test", "verification"}
PRODUCTION_MARKERS = ("prod", "production", "live", "tradeflow_prod")


def _guard() -> str:
    environment = os.environ.get("TRADEFLOW_ENVIRONMENT", "")
    if environment not in ALLOWED_ENVIRONMENTS:
        raise SystemExit(
            "refusing credential alignment: TRADEFLOW_ENVIRONMENT must be test or verification"
        )
    if os.environ.get("TRADEFLOW_TEST_ACCOUNT_ALIGNMENT_ENABLED") != "true":
        raise SystemExit(
            "refusing credential alignment: TRADEFLOW_TEST_ACCOUNT_ALIGNMENT_ENABLED is not true"
        )
    url = os.environ.get("TRADEFLOW_DATABASE_URL", "")
    database = url.rsplit("/", 1)[-1].split("?", 1)[0].lower()
    if not database.endswith("_test"):
        raise SystemExit(
            f"refusing credential alignment: database {database or 'unknown'} "
            "is not a test database"
        )
    if any(marker in database for marker in PRODUCTION_MARKERS):
        raise SystemExit("refusing credential alignment: production-oriented database name")
    return database


def main() -> int:
    database = _guard()
    password = os.environ.get("TRADEFLOW_E2E_PASSWORD")
    if not password:
        raise SystemExit("TRADEFLOW_E2E_PASSWORD is required")
    if len(password) < 16:
        raise SystemExit("TRADEFLOW_E2E_PASSWORD must be at least 16 characters")
    updated: list[str] = []
    with Session(get_engine()) as db:
        organizations = db.scalars(
            select(Organization).where(Organization.legal_id.in_(ORGS))
        ).all()
        if not organizations:
            raise SystemExit("no synthetic organizations found")
        digest = hash_password(password)
        for organization in organizations:
            users = db.scalars(select(User).where(User.organization_id == organization.id)).all()
            for user in users:
                user.password_hash = digest
                updated.append(f"{organization.legal_id}:{user.email}")
        db.commit()
    Path("reports/.e2e-credential-alignment.log").write_text("\n".join(sorted(updated)) + "\n")
    print(f"aligned {len(updated)} seeded e2e accounts in {database} across {', '.join(ORGS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
