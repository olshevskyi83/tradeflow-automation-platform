"""Security and boundary rules independent of PostgreSQL."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.api.catalog import PriceData, ProductData
from backend.app.core.config import Settings
from backend.app.security.auth import hash_password, password_valid, verify_password
from backend.app.security.permissions import CATALOG, ROLE_POLICY


def test_password_hash_and_complexity() -> None:
    password = "Strong!TestPassword123"
    encoded = hash_password(password)
    assert encoded.startswith("$argon2id$")
    assert verify_password(password, encoded)
    assert not verify_password("wrong", encoded)
    assert not password_valid("short")
    with pytest.raises(ValueError):
        hash_password("short")


def test_production_configuration_rejects_insecure_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="production", database_url=None)
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            database_url="postgresql+psycopg://x@db/x",
            cookie_secure=False,
        )


def test_money_and_date_validation() -> None:
    valid = dict(
        supplier_product_id="00000000-0000-0000-0000-000000000001",
        amount="1.2345",
        currency_code="USD",
        minimum_order_quantity="1.000",
        lead_days=1,
        valid_from="2026-01-01",
    )
    assert PriceData(**valid).amount == Decimal("1.2345")
    with pytest.raises(ValidationError):
        PriceData(**(valid | {"amount": "1.23456"}))
    with pytest.raises(ValidationError):
        PriceData(**(valid | {"valid_to": "2025-01-01"}))
    with pytest.raises(ValidationError):
        ProductData(sku="X", description="x", unit="pcs", hs_code="unverified")


def test_permission_policy_is_explicit() -> None:
    assert ROLE_POLICY["Administrator"] == set(CATALOG)
    assert "user.write" not in ROLE_POLICY["Management Viewer"]
    assert "audit.read" in ROLE_POLICY["Auditor"]
