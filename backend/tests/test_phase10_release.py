"""Phase 10 release-readiness tests: production configuration and test isolation guards."""

import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
KEY = base64.b64encode(b"0" * 32).decode()
PRODUCTION = {
    "environment": "production",
    "database_url": "postgresql+psycopg://user:secret@db:5432/tradeflow",
    "cookie_secure": True,
    "seed_enabled": False,
    "expose_api_docs": False,
    "allowed_origins": ["https://tradeflow.example"],
    "integration_secret_key": KEY,
}


def test_production_accepts_hardened_configuration() -> None:
    settings = Settings(**PRODUCTION)
    assert settings.cookie_secure is True
    assert settings.retention_deletion_enabled is False
    assert settings.smtp_allow_external_recipients is False


@pytest.mark.parametrize(
    "override",
    [
        {"cookie_secure": False},
        {"seed_enabled": True},
        {"expose_api_docs": True},
        {"database_url": "sqlite:///./local.db"},
        {"allowed_origins": ["http://tradeflow.example"]},
        {"integration_allow_private_networks": True},
        {"integration_secret_key": None},
    ],
)
def test_production_rejects_insecure_configuration(override: dict) -> None:
    with pytest.raises(ValidationError):
        Settings(**{**PRODUCTION, **override})


def test_retention_deletion_and_external_smtp_are_opt_in() -> None:
    settings = Settings(**PRODUCTION)
    assert settings.retention_deletion_enabled is False
    assert settings.test_account_alignment_enabled is False
    assert "tradeflow.invalid" in settings.smtp_recipient_allowlist


def test_credential_alignment_refuses_non_test_database() -> None:
    environment = {
        **os.environ,
        "TRADEFLOW_ENVIRONMENT": "test",
        "TRADEFLOW_TEST_ACCOUNT_ALIGNMENT_ENABLED": "true",
        "TRADEFLOW_E2E_PASSWORD": "NotARealPassword!1234",
        "TRADEFLOW_DATABASE_URL": "postgresql+psycopg://user:secret@db:5432/tradeflow",
    }
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/align_e2e_credentials.py")],
        capture_output=True,
        text=True,
        env=environment,
        cwd=ROOT,
        timeout=60,
        check=False,
    )
    assert result.returncode != 0
    assert "refusing credential alignment" in (result.stderr + result.stdout)


def test_credential_alignment_refuses_missing_enabling_flag() -> None:
    environment = {
        **os.environ,
        "TRADEFLOW_ENVIRONMENT": "test",
        "TRADEFLOW_E2E_PASSWORD": "NotARealPassword!1234",
        "TRADEFLOW_DATABASE_URL": "postgresql+psycopg://user:secret@db:5432/tradeflow_test",
    }
    environment.pop("TRADEFLOW_TEST_ACCOUNT_ALIGNMENT_ENABLED", None)
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/align_e2e_credentials.py")],
        capture_output=True,
        text=True,
        env=environment,
        cwd=ROOT,
        timeout=60,
        check=False,
    )
    assert result.returncode != 0
    assert "refusing credential alignment" in (result.stderr + result.stdout)
