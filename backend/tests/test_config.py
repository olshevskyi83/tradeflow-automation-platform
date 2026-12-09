import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings


def test_configuration_accepts_supported_environment() -> None:
    assert Settings(environment="verification", log_level="WARNING").environment == "verification"


def test_configuration_rejects_unknown_log_level() -> None:
    with pytest.raises(ValidationError):
        Settings(log_level="VERBOSE")
