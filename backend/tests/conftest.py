"""PostgreSQL-backed API tests, isolated by an outer rollback transaction."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.models import Currency, Organization, Role, User
from backend.app.security.auth import hash_password
from backend.app.security.permissions import ensure_catalog

PASSWORD = "Strong!TestPassword123"


@pytest.fixture
def db() -> Iterator[Session]:
    settings = get_settings()
    if not settings.database_url or not settings.database_url.endswith("/tradeflow_test"):
        pytest.skip("PostgreSQL integration tests require isolated tradeflow_test database")
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        outer = connection.begin()
        with Session(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as session:
            yield session
        outer.rollback()
    engine.dispose()


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    for code, name in (("USD", "US Dollar"), ("HKD", "Hong Kong Dollar"), ("CNY", "Chinese Yuan")):
        if not db.get(Currency, code):
            db.add(Currency(code=code, name=name, minor_units=2))
    for no in (1, 2):
        org = Organization(name=f"Test Org {no}", legal_id=f"TEST-{uuid.uuid4()}")
        db.add(org)
        db.flush()
        ensure_catalog(db, org.id)
        admin_role = db.query(Role).filter_by(organization_id=org.id, name="Administrator").one()
        user = User(
            organization_id=org.id,
            email=f"admin{no}@example.invalid",
            display_name=f"Admin {no}",
            password_hash=hash_password(PASSWORD),
        )
        user.roles = [admin_role]
        db.add(user)
        db.flush()
        db.info[f"org{no}"] = org
        db.info[f"user{no}"] = user
    db.commit()

    def override() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client
    app.dependency_overrides.clear()


def login(client: TestClient, db: Session, no: int = 1) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization": db.info[f"org{no}"].legal_id,
            "email": f"admin{no}@example.invalid",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
