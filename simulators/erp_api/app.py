"""Reference ERP simulator: idempotent purchase-order intake with version control."""

import os
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException

SCENARIOS = (
    "ok",
    "duplicate",
    "lost_response",
    "version_conflict",
    "stale_status",
    "currency_mismatch",
    "total_mismatch",
    "invalid_schema",
    "unauthorized",
    "rate_limit",
    "server_error",
    "timeout",
    "unavailable",
)
app = FastAPI(
    title="TradeFlow reference ERP simulator",
    version="1.0.0",
    description="Simulated ERP integration environment. Not SAP, Oracle, Odoo or Dynamics.",
)
_lock = threading.Lock()
_orders: dict[str, dict[str, Any]] = {}
_state = {"scenario": "ok", "available": True}


def _token() -> str | None:
    return os.environ.get("SIM_ERP_TOKEN") or None


def _scenario(header: str | None) -> str:
    chosen = header or _state["scenario"]
    return chosen if chosen in SCENARIOS else "ok"


def _authorize(authorization: str | None, scenario: str) -> None:
    if scenario == "unauthorized":
        raise HTTPException(status_code=401, detail="simulated unauthorized")
    token = _token()
    if token is None:
        return
    if authorization != f"Bearer {token}":
        raise HTTPException(status_code=401, detail="invalid ERP simulator credential")


def _guard(scenario: str) -> None:
    if scenario == "rate_limit":
        raise HTTPException(
            status_code=429, detail="simulated rate limit", headers={"Retry-After": "1"}
        )
    if scenario == "server_error":
        raise HTTPException(status_code=500, detail="simulated ERP failure")
    if scenario == "unavailable" or not _state["available"]:
        raise HTTPException(status_code=503, detail="simulated ERP unavailability")
    if scenario == "timeout":
        time.sleep(20)


@app.get("/health")
def health(x_simulator_scenario: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    scenario = _scenario(x_simulator_scenario)
    if scenario == "unavailable" or not _state["available"]:
        raise HTTPException(status_code=503, detail="simulated ERP unavailability")
    return {
        "status": "ok",
        "environment": "reference-erp-simulator",
        "auth_mode": "bearer" if _token() else "open",
        "orders": len(_orders),
        "checked_at_utc": datetime.now(UTC).isoformat(),
    }


@app.get("/ready")
def ready() -> dict[str, str]:
    return {"status": "ready"}


@app.post("/erp/purchase-orders")
def create_purchase_order(
    payload: dict[str, Any],
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    scenario = _scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    _guard(scenario)
    required = ("tradeflow_po_id", "revision", "supplier_id", "currency", "lines", "total")
    if scenario == "invalid_schema" or any(field not in payload for field in required):
        raise HTTPException(status_code=422, detail="invalid purchase order schema")
    po_id = str(payload["tradeflow_po_id"])
    total = Decimal(str(payload["total"]))
    currency = payload["currency"]
    if scenario == "currency_mismatch":
        currency = "HKD" if currency != "HKD" else "USD"
    if scenario == "total_mismatch":
        total = (total * Decimal("1.05")).quantize(Decimal("0.0001"))
    with _lock:
        existing = _orders.get(po_id)
        if existing is not None:
            if scenario == "version_conflict":
                raise HTTPException(status_code=409, detail="erp version conflict")
            revision = int(str(payload["revision"]))
            _orders[po_id] = {
                **existing,
                "revision": revision,
                "total": f"{total}",
                "currency": currency,
                "updated_at": datetime.now(UTC).isoformat(),
            }
            if scenario == "lost_response":
                raise HTTPException(status_code=504, detail="simulated lost response")
            return {
                "schema_version": "1.0",
                "erp_order_id": existing["erp_order_id"],
                "tradeflow_po_id": po_id,
                "erp_revision": f"1.{revision}",
                "status": "posted",
                "updated_at_utc": datetime.now(UTC).isoformat(),
                "duplicate": True,
            }
        erp_id = f"ERP-{len(_orders) + 1:05d}"
        _orders[po_id] = {
            "erp_order_id": erp_id,
            "revision": int(str(payload["revision"])),
            "total": f"{total}",
            "currency": currency,
            "status": "posted",
            "created_at": datetime.now(UTC).isoformat(),
        }
    if scenario == "lost_response":
        raise HTTPException(status_code=504, detail="simulated lost response after commit")
    return {
        "schema_version": "1.0",
        "erp_order_id": erp_id,
        "tradeflow_po_id": po_id,
        "erp_revision": f"1.{payload['revision']}",
        "status": "posted",
        "updated_at_utc": datetime.now(UTC).isoformat(),
        "duplicate": False,
    }


@app.get("/erp/purchase-orders/{po_id}")
def get_purchase_order(
    po_id: str,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    scenario = _scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    _guard(scenario)
    order = _orders.get(po_id)
    if order is None:
        raise HTTPException(status_code=404, detail="unknown ERP order")
    return {
        "schema_version": "1.0",
        "tradeflow_po_id": po_id,
        "erp_order_id": order["erp_order_id"],
        "erp_revision": f"1.{order['revision']}",
        "status": "held" if scenario == "stale_status" else order["status"],
        "total": order["total"],
        "currency": order["currency"],
        "updated_at_utc": datetime.now(UTC).isoformat(),
    }


@app.get("/_control/scenarios")
def list_scenarios(x_control_token: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    token = os.environ.get("SIM_CONTROL_TOKEN")
    if token is None:
        raise HTTPException(status_code=404, detail="not found")
    if x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    return {"scenarios": list(SCENARIOS), "active": _state["scenario"]}


@app.post("/_control/scenario")
def set_scenario(
    payload: dict[str, str], x_control_token: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    token = os.environ.get("SIM_CONTROL_TOKEN")
    if token is None:
        raise HTTPException(status_code=404, detail="not found")
    if x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    scenario = payload.get("scenario", "")
    if scenario == "availability":
        _state["available"] = str(payload.get("value", "true")).lower() == "true"
        return {"available": _state["available"]}
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=422, detail="unknown scenario")
    _state["scenario"] = scenario
    return {"active": scenario}
