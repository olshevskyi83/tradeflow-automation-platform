"""Reference carrier/logistics provider API simulator.

This is a **synthetic reference integration environment**, not a commercial carrier
integration. All data is fabricated for deterministic local verification. Scenario control
lives behind a token-protected control route that the application never calls.
"""

import os
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

SCENARIOS = (
    "normal",
    "delayed",
    "eta_changed",
    "partial_delivery",
    "duplicate_events",
    "out_of_order",
    "missing_info",
    "customs_delay",
    "exception",
    "unauthorized",
    "rate_limited",
    "server_error",
    "timeout",
    "recover_after",
    "unknown_tracking",
)
BASE_TIME = datetime(2026, 2, 2, 8, 0, tzinfo=UTC)
app = FastAPI(title="TradeFlow synthetic carrier simulator", version="1.0.0")
STATE: dict[str, Any] = {"shipments": {}, "attempts": {}, "scenario": {"default": "normal"}}


def _token() -> str:
    return os.environ.get("SIM_CARRIER_TOKEN", "")


def _control_token() -> str:
    return os.environ.get("SIM_CONTROL_TOKEN", "")


def _require_auth(authorization: Annotated[str | None, Header()] = None) -> None:
    token = _token()
    if not token or not authorization or authorization != f"Bearer {token}":
        raise HTTPException(status_code=401, detail="invalid carrier credentials")


def _events(reference: str, scenario: str) -> tuple[list[dict[str, Any]], str | None]:
    """Deterministic event sequence and ETA for a scenario."""
    eta = (BASE_TIME + timedelta(days=21)).isoformat()
    if scenario == "delayed":
        eta = (BASE_TIME + timedelta(days=29)).isoformat()
        return (
            [
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shanghai", eta),
                _event(reference, f"{reference}-02", "IN_TRANSIT", 3, "Shanghai", eta),
                _event(reference, f"{reference}-03", "DELAYED", 6, "South China Sea", eta),
            ],
            eta,
        )
    if scenario == "eta_changed":
        moved = (BASE_TIME + timedelta(days=25)).isoformat()
        return (
            [
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", moved),
                _event(reference, f"{reference}-02", "ETA_CHANGED", 4, "Shenzhen", moved),
            ],
            moved,
        )
    if scenario == "partial_delivery":
        return (
            [
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", eta),
                _event(reference, f"{reference}-02", "IN_TRANSIT", 4, "Hong Kong", eta),
                _event(reference, f"{reference}-03", "DELIVERED", 9, "Singapore", eta, partial=6),
            ],
            eta,
        )
    if scenario == "duplicate_events":
        first = _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", eta)
        return [first, first, dict(first)], eta
    if scenario == "out_of_order":
        return (
            [
                _event(reference, f"{reference}-02", "IN_TRANSIT", 5, "Hong Kong", eta),
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", eta),
            ],
            eta,
        )
    if scenario == "missing_info":
        return [], None
    if scenario == "customs_delay":
        return (
            [
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Ningbo", eta),
                _event(reference, f"{reference}-02", "CUSTOMS_HOLD", 7, "Ningbo", eta),
            ],
            eta,
        )
    if scenario == "exception":
        return (
            [
                _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", eta),
                _event(reference, f"{reference}-02", "DELIVERY_FAILED", 8, "Singapore", eta),
            ],
            eta,
        )
    return (
        [
            _event(reference, f"{reference}-01", "PICKED_UP", 1, "Shenzhen", eta),
            _event(reference, f"{reference}-02", "IN_TRANSIT", 3, "Hong Kong", eta),
            _event(reference, f"{reference}-03", "OUT_FOR_DELIVERY", 8, "Singapore", eta),
            _event(reference, f"{reference}-04", "DELIVERED", 9, "Singapore", eta),
        ],
        eta,
    )


def _event(
    reference: str,
    event_id: str,
    code: str,
    day: int,
    location: str,
    eta: str | None,
    partial: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "carrier_id": "SIM-CARRIER",
        "event_id": event_id,
        "mode": "OCEAN",
        "tracking_ref": f"SIMTRK{reference[-6:]}",
        "event_code": code,
        "event_at_utc": (BASE_TIME + timedelta(days=day)).isoformat(),
        "location": location,
        "eta_utc": eta,
    }
    if partial is not None:
        payload["partial_quantity"] = partial
    return payload


def _shipment(reference: str) -> dict[str, Any] | None:
    record = STATE["shipments"].get(reference)
    if record is not None:
        return record
    candidate = reference[4:] if reference.startswith("SIM-") else None
    if candidate and candidate in STATE["shipments"]:
        return STATE["shipments"][candidate]
    for stored in STATE["shipments"].values():
        if stored["carrier_reference"] == reference:
            return stored
    return None


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "simulator": "synthetic-carrier",
        "synthetic": True,
        "shipments": len(STATE["shipments"]),
    }


@app.post("/carrier/shipments")
def register_shipment(
    payload: dict[str, Any], authorization: Annotated[str | None, Header()] = None
) -> JSONResponse:
    _require_auth(authorization)
    reference = str(payload.get("shipment_reference") or "")
    if not reference:
        raise HTTPException(status_code=422, detail="shipment_reference is required")
    scenario = str(payload.get("simulation_scenario") or STATE["scenario"].get("default", "normal"))
    existing = _shipment(reference)
    if existing is not None:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "shipment already registered",
                "carrier_reference": existing["carrier_reference"],
                "tracking_number": existing["tracking_number"],
            },
        )
    record = {
        "shipment_reference": reference,
        "carrier_reference": f"SIM-{reference}",
        "tracking_number": f"SIMTRK{reference[-6:]}",
        "scenario": scenario,
        "registered_at_utc": datetime.now(UTC).isoformat(),
        "synthetic": True,
    }
    STATE["shipments"][reference] = record
    if scenario == "timeout":
        time.sleep(8)
    if scenario == "lost_response":
        return JSONResponse(status_code=504, content={"detail": "gateway timeout after commit"})
    return JSONResponse(
        status_code=201,
        content={
            "schema_version": "1.0",
            "carrier_reference": record["carrier_reference"],
            "tracking_number": record["tracking_number"],
            "synthetic": True,
        },
    )


@app.get("/carrier/shipments/{reference}")
def get_shipment(
    reference: str, authorization: Annotated[str | None, Header()] = None
) -> JSONResponse:
    _require_auth(authorization)
    record = _shipment(reference)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown shipment reference")
    return JSONResponse(status_code=200, content=record)


@app.get("/carrier/shipments/{reference}/tracking")
def get_tracking(
    reference: str, authorization: Annotated[str | None, Header()] = None
) -> JSONResponse:
    _require_auth(authorization)
    record = _shipment(reference)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown shipment reference")
    scenario = record["scenario"]
    canonical = record["shipment_reference"]
    attempts = STATE["attempts"].get(canonical, 0) + 1
    STATE["attempts"][canonical] = attempts
    if scenario == "unauthorized":
        raise HTTPException(status_code=401, detail="carrier rejected the credentials")
    if scenario == "rate_limited":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "1"},
            content={"detail": "too many requests"},
        )
    if scenario == "server_error":
        return JSONResponse(status_code=500, content={"detail": "internal carrier error"})
    if scenario == "timeout":
        time.sleep(8)
    if scenario == "recover_after" and attempts <= 2:
        return JSONResponse(status_code=503, content={"detail": "carrier temporarily unavailable"})
    if scenario == "unknown_tracking":
        raise HTTPException(status_code=404, detail="unknown tracking number")
    events, eta = _events(reference, scenario)
    return JSONResponse(
        status_code=200,
        content={
            "schema_version": "1.0",
            "carrier_id": "SIM-CARRIER",
            "tracking_ref": record["tracking_number"],
            "status": "IN_TRANSIT",
            "eta_utc": eta,
            "events": events,
            "synthetic": True,
            "retrieved_at_utc": datetime.now(UTC).isoformat(),
        },
    )


@app.post("/control/scenario")
def set_scenario(
    payload: dict[str, Any], x_control_token: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    token = _control_token()
    if not token or x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    scenario = str(payload.get("scenario") or "normal")
    if scenario not in SCENARIOS and scenario != "lost_response":
        raise HTTPException(status_code=422, detail="unknown scenario")
    reference = payload.get("shipment_reference")
    if reference:
        record = _shipment(str(reference))
        if record is None:
            raise HTTPException(status_code=404, detail="unknown shipment reference")
        record["scenario"] = scenario
        STATE["attempts"].pop(str(reference), None)
        return {"shipment_reference": reference, "scenario": scenario, "synthetic": True}
    STATE["scenario"] = {"default": scenario}
    return {"default_scenario": scenario, "synthetic": True}


@app.post("/control/reset")
def reset(x_control_token: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    token = _control_token()
    if not token or x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    STATE["shipments"] = {}
    STATE["attempts"] = {}
    STATE["scenario"] = {"default": "normal"}
    return {"reset": True, "synthetic": True}
