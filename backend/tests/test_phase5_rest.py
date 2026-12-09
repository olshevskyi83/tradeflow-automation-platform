"""Phase 5 REST connector verification against the real local simulator over sockets."""

import time
import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest

from backend.app.integrations.rest_connector import (
    check_connectivity_sync,
    fetch_catalog_sync,
    retry_delay,
    validate_catalog_payload,
)
from backend.app.integrations.security import validate_outbound_url
from backend.app.integrations.types import ConnectorSpec, IntegrationError
from backend.tests.simulators import running_app
from simulators.supplier_api import app as simulator_app

ALLOWED_CURRENCIES = {"USD", "HKD", "CNY"}
SUPPLIER = "SUP-ALPHA-ELEC"


@pytest.fixture(scope="module")
def simulator() -> Iterator[str]:
    with running_app(simulator_app.app) as base_url:
        yield base_url


@pytest.fixture(autouse=True)
def reset_scenario() -> Iterator[None]:
    yield
    simulator_app._state["scenario"] = "ok"


def spec(base_url: str, **overrides: object) -> ConnectorSpec:
    values: dict[str, object] = {
        "connection_id": uuid.uuid4(),
        "organization_id": uuid.uuid4(),
        "supplier_external_id": SUPPLIER,
        "connector_type": "supplier_rest",
        "base_url": base_url,
        "page_size": 50,
        "request_timeout_seconds": 5,
        "max_retries": 1,
        "allow_private_network": True,
    }
    values.update(overrides)
    return ConnectorSpec(**values)  # type: ignore[arg-type]


def test_ssrf_blocks_loopback_without_explicit_permission() -> None:
    with pytest.raises(IntegrationError) as excinfo:
        validate_outbound_url("http://127.0.0.1:4021/reference/catalog")
    assert excinfo.value.code in {"blocked_destination", "blocked_scheme"}
    assert excinfo.value.retryable is False


def test_ssrf_blocks_metadata_private_ranges_and_credential_urls() -> None:
    for url in (
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/catalog",
        "https://localhost/catalog",
        "file:///etc/passwd",
        "https://user:pass@example.com/catalog",
    ):
        with pytest.raises(IntegrationError):
            validate_outbound_url(url)


def test_pagination_retrieves_every_record(simulator: str) -> None:
    result = fetch_catalog_sync(
        spec(simulator, page_size=25),
        secrets={},
        allowed_currencies=ALLOWED_CURRENCIES,
        mode="full",
    )
    assert result.complete is True
    assert result.pages == 6
    assert len(result.records) == 150
    assert result.requests == 6
    assert result.byte_count > 0
    assert result.records[0].supplier_sku == "AE-00001"
    assert result.records[-1].supplier_sku == "AE-00150"


def test_incremental_mode_returns_subset(simulator: str) -> None:
    result = fetch_catalog_sync(
        spec(simulator, page_size=100),
        secrets={},
        allowed_currencies=ALLOWED_CURRENCIES,
        mode="incremental",
    )
    assert result.complete is True
    assert 0 < len(result.records) < 150


def test_supplier_mismatch_is_rejected(simulator: str) -> None:
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, supplier_external_id="SUP-OTHER"),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    assert excinfo.value.code == "invalid_response_schema"


def test_price_strings_parse_to_exact_decimals(simulator: str) -> None:
    result = fetch_catalog_sync(
        spec(simulator, page_size=5),
        secrets={},
        allowed_currencies=ALLOWED_CURRENCIES,
    )
    value = Decimal(str(result.records[0].unit_price))
    assert value > 0
    assert value == value.quantize(Decimal("0.0001"))


def test_http_401_maps_to_stable_code(simulator: str) -> None:
    simulator_app._state["scenario"] = "http_401"
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(spec(simulator), secrets={}, allowed_currencies=ALLOWED_CURRENCIES)
    assert excinfo.value.code == "http_401"
    assert excinfo.value.retryable is False


def test_http_500_retries_are_bounded(simulator: str) -> None:
    simulator_app._state["scenario"] = "http_500"
    started = time.perf_counter()
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, max_retries=2),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    elapsed = time.perf_counter() - started
    assert excinfo.value.code == "http_500"
    assert excinfo.value.retryable is True
    assert elapsed < 10


def test_rate_limit_honours_retry_after(simulator: str) -> None:
    simulator_app._state["scenario"] = "http_429"
    started = time.perf_counter()
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, max_retries=1),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    elapsed = time.perf_counter() - started
    assert excinfo.value.code == "http_429"
    assert elapsed >= 0.9


def test_timeout_is_reported(simulator: str) -> None:
    simulator_app._state["scenario"] = "timeout"
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, request_timeout_seconds=1, max_retries=0),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    assert excinfo.value.code == "timeout"


def test_interrupted_pagination_is_reported(simulator: str) -> None:
    simulator_app._state["scenario"] = "interrupted_pagination"
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, page_size=10, max_retries=0),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    assert excinfo.value.code == "interrupted_pagination"


def test_malformed_json_is_reported(simulator: str) -> None:
    simulator_app._state["scenario"] = "malformed_json"
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(spec(simulator), secrets={}, allowed_currencies=ALLOWED_CURRENCIES)
    assert excinfo.value.code == "malformed_json"


def test_invalid_schema_is_reported(simulator: str) -> None:
    simulator_app._state["scenario"] = "invalid_schema"
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(spec(simulator), secrets={}, allowed_currencies=ALLOWED_CURRENCIES)
    assert excinfo.value.code == "invalid_response_schema"


def test_bearer_authentication_is_enforced(simulator: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIM_SUPPLIER_TOKEN", "sim-bearer-token")
    with pytest.raises(IntegrationError) as excinfo:
        fetch_catalog_sync(
            spec(simulator, auth_method="bearer"),
            secrets={},
            allowed_currencies=ALLOWED_CURRENCIES,
        )
    assert excinfo.value.code == "missing_credential"
    result = fetch_catalog_sync(
        spec(simulator, auth_method="bearer", page_size=500),
        secrets={"http_bearer": "sim-bearer-token"},
        allowed_currencies=ALLOWED_CURRENCIES,
    )
    assert len(result.records) == 150


def test_connectivity_check(simulator: str) -> None:
    outcome = check_connectivity_sync(spec(simulator), secrets={})
    assert outcome["status_code"] == 200
    assert outcome["endpoint"].endswith("/health")
    assert outcome["duration_ms"] >= 0


def test_duplicate_skus_are_preserved_for_reconciliation(simulator: str) -> None:
    simulator_app._state["scenario"] = "duplicate_id"
    result = fetch_catalog_sync(
        spec(simulator, page_size=50),
        secrets={},
        allowed_currencies=ALLOWED_CURRENCIES,
    )
    skus = [record.supplier_sku for record in result.records]
    assert skus[0] == skus[1]


def test_payload_validation_rejects_bad_currency_price_and_lead_time() -> None:
    payload = {
        "schema_version": "1.0",
        "supplier_id": SUPPLIER,
        "as_of_utc": "2026-09-01T00:00:00Z",
        "items": [
            {
                "supplier_sku": "AE-00001",
                "description": "Item",
                "unit": "PCS",
                "unit_price": "1,20",
                "currency": "XYZ",
                "lead_days": -1,
                "effective_date": "2026-09-01",
            }
        ],
    }
    errors = validate_catalog_payload(
        payload, expected_supplier=SUPPLIER, allowed_currencies={"USD"}
    )
    assert "item_1_invalid_price" in errors
    assert "item_1_unsupported_currency" in errors
    assert "item_1_invalid_lead_days" in errors


def test_retry_delay_is_capped() -> None:
    assert retry_delay(1, "999") == 10.0
    assert retry_delay(1, None) <= 0.35
    assert retry_delay(4, None) <= 2.1
