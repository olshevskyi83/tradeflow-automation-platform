"""Phase 7 integration tests against the synthetic carrier simulator over real HTTP."""

import uuid
from collections.abc import Iterator
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations.secrets import store_secret
from backend.app.logistics import carrier
from backend.app.models import CarrierRegistration, LogisticsDiscrepancy, Shipment
from backend.tests.simulators import running_app
from backend.tests.test_phase7_units import confirmed_order_rows, create_test_shipment
from simulators.carrier_api import app as carrier_app

TOKEN = "phase7-carrier-token"
CONTROL = "phase7-control-token"


@pytest.fixture(scope="module")
def carrier_url() -> Iterator[str]:
    with running_app(carrier_app.app) as base_url:
        yield base_url


@pytest.fixture(autouse=True)
def carrier_tokens(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SIM_CARRIER_TOKEN", TOKEN)
    monkeypatch.setenv("SIM_CONTROL_TOKEN", CONTROL)
    carrier_app.STATE["shipments"] = {}
    carrier_app.STATE["attempts"] = {}
    carrier_app.STATE["scenario"] = {"default": "normal"}
    yield


def scenario(base_url: str, name: str, reference: str | None = None) -> None:
    body: dict[str, str] = {"scenario": name}
    if reference:
        body["shipment_reference"] = reference
    response = httpx.post(
        f"{base_url}/control/scenario", json=body, headers={"X-Control-Token": CONTROL}, timeout=5
    )
    assert response.status_code == 200, response.text


def connected_shipment(
    db: Session, organization_id: uuid.UUID, base_url: str, mode: str = "ocean"
) -> tuple[Shipment, object]:
    order, line = confirmed_order_rows(db, organization_id)
    connection = _carrier_connection(db, organization_id, base_url)
    shipment = create_test_shipment(
        db,
        organization_id,
        order,
        line,
        mode=mode,
        carrier_connection_id=connection.id,
    )
    return shipment, connection


def _carrier_connection(db: Session, organization_id: uuid.UUID, base_url: str):
    from backend.tests.phase7_helpers import carrier_connection

    connection = carrier_connection(db, organization_id, base_url, token=TOKEN)
    store_secret(
        db,
        connection=connection,
        purpose="http_bearer",
        plaintext=TOKEN,
        actor_id=None,
    )
    db.flush()
    return connection


def test_connectivity_and_registration_are_idempotent(
    db: Session, client, carrier_url: str
) -> None:
    org = db.info["org1"]
    shipment, connection = connected_shipment(db, org.id, carrier_url)
    probe = carrier.test_connection(db, connection=connection)
    assert probe["reachable"] is True
    assert probe["status_code"] == 200
    first = carrier.register_shipment(db, shipment=shipment, connection=connection, actor_id=None)
    assert first.status == "registered"
    assert first.external_reference
    assert shipment.status == "booked"
    assert shipment.tracking_number
    again = carrier.register_shipment(db, shipment=shipment, connection=connection, actor_id=None)
    assert again.id == first.id
    assert again.external_reference == first.external_reference
    assert again.attempts == 1
    assert len(carrier_app.STATE["shipments"]) == 1


def test_lost_registration_response_is_resolved_without_duplicate(
    db: Session, client, carrier_url: str
) -> None:
    org = db.info["org1"]
    scenario(carrier_url, "lost_response")
    shipment, connection = connected_shipment(db, org.id, carrier_url)
    registration = carrier.register_shipment(
        db, shipment=shipment, connection=connection, actor_id=None
    )
    assert registration.status == "ambiguous"
    assert registration.last_error_code == "carrier_lost_response"
    assert shipment.status == "draft"
    resolved = carrier.resolve_registration(
        db, shipment=shipment, connection=connection, actor_id=None
    )
    assert resolved.id == registration.id
    assert resolved.status == "registered"
    assert resolved.external_reference
    assert shipment.status == "booked"
    assert len(carrier_app.STATE["shipments"]) == 1


def _registered(
    db: Session, organization_id: uuid.UUID, base_url: str, name: str
) -> tuple[Shipment, object]:
    scenario(base_url, name)
    shipment, connection = connected_shipment(db, organization_id, base_url)
    registration = carrier.register_shipment(
        db, shipment=shipment, connection=connection, actor_id=None
    )
    assert registration.status == "registered", registration.last_error_message
    scenario(base_url, name, shipment.shipment_number)
    return shipment, connection


def test_normal_progression_reaches_delivered(db: Session, client, carrier_url: str) -> None:
    org = db.info["org1"]
    shipment, connection = _registered(db, org.id, carrier_url, "normal")
    stats = carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    assert stats["received"] == 4
    assert stats["applied"] >= 1
    assert shipment.status == "delivered"
    assert shipment.delivered_at is not None
    repeat = carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    assert repeat["duplicates"] == 4
    assert shipment.status == "delivered"


def test_delayed_shipment_raises_delay_discrepancy(db: Session, client, carrier_url: str) -> None:
    org = db.info["org1"]
    shipment, connection = _registered(db, org.id, carrier_url, "delayed")
    shipment.planned_arrival = date.today() - timedelta(days=4)
    db.flush()
    stats = carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    assert stats["eta_changes"] >= 1
    categories = {
        row.category
        for row in db.scalars(
            select(LogisticsDiscrepancy).where(LogisticsDiscrepancy.shipment_id == shipment.id)
        ).all()
    }
    assert "transit_delay" in categories
    assert "eta_change" in categories


def test_eta_change_and_customs_hold_are_detected(db: Session, client, carrier_url: str) -> None:
    org = db.info["org1"]
    shipment, connection = _registered(db, org.id, carrier_url, "eta_changed")
    carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    first_eta = shipment.estimated_delivery
    assert first_eta is not None
    customs_shipment, customs_connection = _registered(db, org.id, carrier_url, "customs_delay")
    carrier.sync_tracking(
        db, shipment=customs_shipment, connection=customs_connection, actor_id=None
    )
    assert customs_shipment.status == "customs_clearance"
    categories = {
        row.category
        for row in db.scalars(
            select(LogisticsDiscrepancy).where(
                LogisticsDiscrepancy.shipment_id == customs_shipment.id
            )
        ).all()
    }
    assert "customs_hold" in categories


def test_duplicate_and_out_of_order_events_are_handled(
    db: Session, client, carrier_url: str
) -> None:
    org = db.info["org1"]
    shipment, connection = _registered(db, org.id, carrier_url, "duplicate_events")
    stats = carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    assert stats["duplicates"] == 2
    assert stats["received"] == 3
    other, other_connection = _registered(db, org.id, carrier_url, "out_of_order")
    out_of_order = carrier.sync_tracking(
        db, shipment=other, connection=other_connection, actor_id=None
    )
    assert out_of_order["out_of_order"] == 1
    categories = {
        row.category
        for row in db.scalars(
            select(LogisticsDiscrepancy).where(LogisticsDiscrepancy.shipment_id == other.id)
        ).all()
    }
    assert "unexpected_status" in categories


def test_delivery_exception_and_missing_information(db: Session, client, carrier_url: str) -> None:
    org = db.info["org1"]
    shipment, connection = _registered(db, org.id, carrier_url, "exception")
    carrier.sync_tracking(db, shipment=shipment, connection=connection, actor_id=None)
    assert shipment.status == "exception"
    empty, empty_connection = _registered(db, org.id, carrier_url, "missing_info")
    stats = carrier.sync_tracking(db, shipment=empty, connection=empty_connection, actor_id=None)
    assert stats["received"] == 0
    assert shipment.tracking_synced_at is not None


def test_provider_failures_surface_stable_codes_and_recover(
    db: Session, client, carrier_url: str
) -> None:
    org = db.info["org1"]
    limited, limited_connection = _registered(db, org.id, carrier_url, "rate_limited")
    with pytest.raises(carrier.ShipmentError) as rate:
        carrier.sync_tracking(db, shipment=limited, connection=limited_connection, actor_id=None)
    assert rate.value.code == "http_429"
    scenario(carrier_url, "server_error", limited.shipment_number)
    with pytest.raises(carrier.ShipmentError) as server:
        carrier.sync_tracking(db, shipment=limited, connection=limited_connection, actor_id=None)
    assert server.value.code == "http_500"
    scenario(carrier_url, "recover_after", limited.shipment_number)
    for _ in range(2):
        with pytest.raises(carrier.ShipmentError) as unavailable:
            carrier.sync_tracking(
                db, shipment=limited, connection=limited_connection, actor_id=None
            )
        assert unavailable.value.code == "http_503"
    recovered = carrier.sync_tracking(
        db, shipment=limited, connection=limited_connection, actor_id=None
    )
    assert recovered["received"] == 4
    assert limited.status == "delivered"
    unknown, unknown_connection = _registered(db, org.id, carrier_url, "unknown_tracking")
    with pytest.raises(carrier.ShipmentError) as missing:
        carrier.sync_tracking(db, shipment=unknown, connection=unknown_connection, actor_id=None)
    assert missing.value.code == "tracking_not_found"


def test_unauthorized_carrier_credentials_are_rejected(
    db: Session, client, carrier_url: str
) -> None:
    from backend.app.integrations.secrets import store_secret
    from backend.tests.phase7_helpers import carrier_connection

    org = db.info["org1"]
    order, line = confirmed_order_rows(db, org.id)
    connection = carrier_connection(db, org.id, carrier_url)
    store_secret(
        db,
        connection=connection,
        purpose="http_bearer",
        plaintext="wrong-token",
        actor_id=None,
    )
    db.flush()
    shipment = create_test_shipment(db, org.id, order, line, carrier_connection_id=connection.id)
    registration = carrier.register_shipment(
        db, shipment=shipment, connection=connection, actor_id=None
    )
    assert registration.status == "failed"
    assert registration.last_error_code == "http_401"
    assert shipment.status == "draft"


def test_timeout_is_classified_as_ambiguous(db: Session, client, carrier_url: str) -> None:
    org = db.info["org1"]
    scenario(carrier_url, "timeout")
    shipment, connection = connected_shipment(db, org.id, carrier_url)
    with pytest.raises(carrier.ShipmentError) as timeout:
        carrier.register_shipment(db, shipment=shipment, connection=connection, actor_id=None)
    assert timeout.value.code == "carrier_timeout"
    registration = db.scalar(
        select(CarrierRegistration).where(CarrierRegistration.shipment_id == shipment.id)
    )
    assert registration is not None
    assert registration.status == "ambiguous"
