"""Reference supplier REST API simulator.

This is a **simulated reference integration environment**, not a third-party supplier
system. Scenario control is isolated behind a token-protected control route and is never
used by the application.
"""

import json
import os
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from simulators.supplier_api.data import (
    SUPPLIERS,
    availability_projection,
    catalog_items,
    lead_time_projection,
    price_projection,
)

SCENARIOS = (
    "ok",
    "multipage",
    "updated_prices",
    "new_products",
    "discontinued",
    "invalid_sku",
    "duplicate_id",
    "malformed_json",
    "invalid_schema",
    "supplier_mismatch",
    "http_401",
    "http_403",
    "http_429",
    "http_500",
    "http_503",
    "slow",
    "timeout",
    "interrupted_pagination",
    "oversized",
)
DEFAULT_SUPPLIER = "SUP-ALPHA-ELEC"
Scenario = Literal[
    "ok",
    "multipage",
    "updated_prices",
    "new_products",
    "discontinued",
    "invalid_sku",
    "duplicate_id",
    "malformed_json",
    "invalid_schema",
    "supplier_mismatch",
    "http_401",
    "http_403",
    "http_429",
    "http_500",
    "http_503",
    "slow",
    "timeout",
    "interrupted_pagination",
    "oversized",
]

app = FastAPI(
    title="TradeFlow reference supplier API simulator",
    version="1.0.0",
    description="Simulated supplier integration environment for local verification.",
)
_state = {"scenario": "ok", "purchase_order_submissions": 0}


def _token() -> str | None:
    return os.environ.get("SIM_SUPPLIER_TOKEN") or None


def _control_token() -> str | None:
    return os.environ.get("SIM_CONTROL_TOKEN") or None


def _pick_scenario(header_value: str | None) -> str:
    scenario = header_value or _state["scenario"]
    return scenario if scenario in SCENARIOS else "ok"


def _authorize(authorization: str | None, scenario: str) -> None:
    if scenario == "http_401":
        raise HTTPException(status_code=401, detail="simulated unauthorized")
    if scenario == "http_403":
        raise HTTPException(status_code=403, detail="simulated forbidden")
    token = _token()
    if token is None:
        return
    if authorization != f"Bearer {token}":
        raise HTTPException(status_code=401, detail="invalid simulator credential")


def _scenario_guard(scenario: str, page: int) -> None:
    if scenario == "http_429":
        raise HTTPException(
            status_code=429, detail="simulated rate limit", headers={"Retry-After": "1"}
        )
    if scenario == "http_500":
        raise HTTPException(status_code=500, detail="simulated server error")
    if scenario == "http_503":
        raise HTTPException(status_code=503, detail="simulated unavailable")
    if scenario == "interrupted_pagination" and page > 0:
        raise HTTPException(status_code=500, detail="simulated pagination interruption")
    if scenario == "slow":
        time.sleep(1.5)
    if scenario == "timeout":
        time.sleep(20)


def _filtered_items(
    supplier_id: str, scenario: str, cursor: int, limit: int, mode: str
) -> tuple[list[dict[str, object]], int | None]:
    factor = Decimal("1.08") if scenario == "updated_prices" else Decimal("1")
    items, next_cursor = catalog_items(
        supplier_id, cursor=cursor, limit=limit, mode=mode, price_factor=factor
    )
    if scenario == "new_products":
        items = [
            *items,
            *(
                {
                    "supplier_sku": f"NEW-{cursor + index:05d}",
                    "description": f"Newly introduced product {cursor + index}",
                    "unit": "PCS",
                    "unit_price": "12.5000",
                    "currency": "USD",
                    "lead_days": 21,
                    "effective_date": "2026-09-01",
                    "minimum_order_quantity": "10.000",
                    "available": True,
                    "category": "New Range",
                    "hs_code": "850110",
                    "status": "active",
                }
                for index in range(1, 3)
            ),
        ]
    if scenario == "discontinued" and cursor == 0:
        for item in items[:2]:
            item["status"] = "discontinued"
            item["available"] = False
    if scenario == "invalid_sku" and cursor == 0:
        items[0]["supplier_sku"] = "BAD SKU!!"
    if scenario == "duplicate_id" and cursor == 0:
        items[1]["supplier_sku"] = items[0]["supplier_sku"]
    return items, next_cursor


def _oversized_payload() -> list[dict[str, object]]:
    return [
        {
            "supplier_sku": f"BIG-{index:05d}",
            "description": "x" * 400,
            "unit": "PCS",
            "unit_price": "1.0000",
            "currency": "USD",
            "lead_days": 10,
            "effective_date": "2026-09-01",
        }
        for index in range(1, 501)
    ]


@app.get("/health")
def health(
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    scenario = _pick_scenario(x_simulator_scenario)
    _authorize(authorization, "ok")
    _scenario_guard(scenario, 0)
    return {
        "status": "ok",
        "environment": "reference-simulator",
        "auth_mode": "bearer" if _token() else "open",
        "scenario": scenario,
        "suppliers": [supplier["supplier_id"] for supplier in SUPPLIERS],
        "schema_versions": ["1.0"],
        "checked_at_utc": datetime.now(UTC).isoformat(),
    }


@app.get("/ready")
def ready() -> dict[str, str]:
    return {"status": "ready"}


@app.get("/reference/catalog")
def catalog(
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: int = 0,
    mode: Literal["full", "incremental"] = "full",
    supplier_id: str = DEFAULT_SUPPLIER,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    scenario = _pick_scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    page = cursor // max(limit, 1)
    _scenario_guard(scenario, page)
    if scenario == "multipage":
        limit = 10
    if scenario == "malformed_json":
        return Response(
            content=b'{"schema_version": "1.0", "items": [',
            media_type="application/json",
            status_code=200,
        )
    effective_supplier = "SUP-MISMATCH" if scenario == "supplier_mismatch" else supplier_id
    items, next_cursor = _filtered_items(effective_supplier, scenario, cursor, limit, mode)
    payload: dict[str, object] = {
        "schema_version": "1.0",
        "supplier_id": effective_supplier,
        "as_of_utc": datetime.now(UTC).isoformat(),
        "items": items,
        "next_cursor": None if next_cursor is None else str(next_cursor),
    }
    if scenario == "invalid_schema":
        payload.pop("items", None)
    if scenario == "oversized":
        payload["items"] = _oversized_payload()
    return JSONResponse(content=json.loads(json.dumps(payload, default=str)))


@app.get("/reference/prices")
def prices(
    supplier_id: str = DEFAULT_SUPPLIER,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    scenario = _pick_scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    _scenario_guard(scenario, 0)
    return {
        "schema_version": "1.0",
        "supplier_id": supplier_id,
        "as_of_utc": datetime.now(UTC).isoformat(),
        "items": price_projection(supplier_id),
    }


@app.get("/reference/availability")
def availability(
    supplier_id: str = DEFAULT_SUPPLIER,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    scenario = _pick_scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    _scenario_guard(scenario, 0)
    return {
        "schema_version": "1.0",
        "supplier_id": supplier_id,
        "items": availability_projection(supplier_id),
    }


@app.get("/reference/lead-times")
def lead_times(
    supplier_id: str = DEFAULT_SUPPLIER,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    scenario = _pick_scenario(x_simulator_scenario)
    _authorize(authorization, scenario)
    _scenario_guard(scenario, 0)
    return {
        "schema_version": "1.0",
        "supplier_id": supplier_id,
        "items": lead_time_projection(supplier_id),
    }


@app.get("/_control/scenarios")
def list_scenarios(
    x_control_token: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    token = _control_token()
    if token is None:
        raise HTTPException(status_code=404, detail="not found")
    if x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    return {"scenarios": list(SCENARIOS), "active": _state["scenario"]}


@app.post("/_control/scenario")
def set_scenario(
    payload: dict[str, str],
    x_control_token: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    token = _control_token()
    if token is None:
        raise HTTPException(status_code=404, detail="not found")
    if x_control_token != token:
        raise HTTPException(status_code=403, detail="control token required")
    scenario = payload.get("scenario", "")
    if scenario not in SCENARIOS:
        raise HTTPException(status_code=422, detail="unknown scenario")
    _state["scenario"] = scenario
    return {"active": scenario}


# --------------------------------------------------------------------- purchase order endpoints
PO_SCENARIOS = (
    "po_ok",
    "po_duplicate",
    "po_lost_response",
    "po_partial",
    "po_quantity_diff",
    "po_price_diff",
    "po_currency_diff",
    "po_delivery_change",
    "po_reject",
    "po_unknown_sku",
    "po_401",
    "po_429",
    "po_500",
    "po_timeout",
    "po_accepted_timeout",
    "po_delayed_confirmation",
)
_orders: dict[str, dict[str, object]] = {}


def _po_scenario(requested: str | None) -> str:
    scenario = requested or _state["scenario"]
    return scenario if scenario in PO_SCENARIOS else "po_ok"


def _confirmation_for(order: dict[str, object], scenario: str, revision: int) -> dict[str, object]:
    lines = []
    for line in order["lines"]:  # type: ignore[index]
        quantity = Decimal(str(line["quantity"]))
        price = Decimal(str(line["unit_price"]))
        delivery = "2026-12-20"
        if scenario == "po_quantity_diff":
            quantity = quantity - Decimal("1")
        if scenario == "po_price_diff":
            price = (price * Decimal("1.10")).quantize(Decimal("0.0001"))
        if scenario == "po_delivery_change":
            delivery = "2027-01-15"
        lines.append(
            {
                "supplier_sku": line["sku"],
                "quantity": f"{quantity}",
                "unit_price": f"{price}",
                "delivery_date": delivery,
                "lead_days": 21,
            }
        )
    currency = str(order["currency"])
    if scenario == "po_currency_diff":
        currency = "HKD" if currency != "HKD" else "USD"
    if scenario == "po_unknown_sku" and lines:
        lines[0]["supplier_sku"] = "UNKNOWN-SKU-999"
    status = "partial" if scenario == "po_partial" else "complete"
    if scenario == "po_reject":
        status = "rejected"
    total = sum(Decimal(str(line["quantity"])) * Decimal(str(line["unit_price"])) for line in lines)
    return {
        "schema_version": "1.0",
        "external_confirmation_id": f"SC-{order['tradeflow_po_id'][:8]}-{revision}",
        "tradeflow_po_id": order["tradeflow_po_id"],
        "po_revision": revision,
        "status": status,
        "version": 1,
        "currency": currency,
        "total": f"{total.quantize(Decimal('0.0001'))}",
        "delivery_date": "2026-12-20",
        "comments": "Synthetic supplier confirmation (reference environment)",
        "lines": lines,
        "received_at_utc": datetime.now(UTC).isoformat(),
    }


@app.post("/reference/purchase-orders")
def submit_purchase_order(
    payload: dict[str, object],
    x_simulator_scenario: Annotated[str | None, Header()] = None,
) -> Response:
    scenario = _po_scenario(x_simulator_scenario)
    # Counted before any scenario branch so tests can prove how many POSTs actually arrived.
    _state["purchase_order_submissions"] = int(_state["purchase_order_submissions"]) + 1
    if scenario == "po_401":
        raise HTTPException(status_code=401, detail="simulated unauthorized")
    if scenario == "po_429":
        raise HTTPException(
            status_code=429, detail="simulated rate limit", headers={"Retry-After": "1"}
        )
    if scenario == "po_500":
        raise HTTPException(status_code=500, detail="simulated server error")
    if scenario == "po_timeout":
        time.sleep(20)
    for required in ("tradeflow_po_id", "revision", "supplier_id", "currency", "lines", "total"):
        if required not in payload:
            raise HTTPException(status_code=422, detail=f"missing field {required}")
    po_id = str(payload["tradeflow_po_id"])
    revision = int(str(payload["revision"]))
    if scenario == "po_reject":
        raise HTTPException(status_code=409, detail="simulated supplier rejection")
    existing = _orders.get(po_id)
    if existing is not None:
        _orders[po_id] = {**existing, "revision": revision, "payload": payload}
        response = {
            "schema_version": "1.0",
            "external_order_id": existing["external_order_id"],
            "tradeflow_po_id": po_id,
            "accepted_revision": revision,
            "status": "accepted",
            "duplicate": True,
            "received_at_utc": datetime.now(UTC).isoformat(),
        }
        return JSONResponse(content=response, status_code=409)
    external_id = f"SIMPO-{len(_orders) + 1:05d}"
    _orders[po_id] = {
        "external_order_id": external_id,
        "tradeflow_po_id": po_id,
        "revision": revision,
        "payload": payload,
        "lines": payload.get("lines", []),
        "currency": payload.get("currency"),
        "status": "accepted",
    }
    response = {
        "schema_version": "1.0",
        "external_order_id": external_id,
        "tradeflow_po_id": po_id,
        "accepted_revision": revision,
        "status": "accepted",
        "received_at_utc": datetime.now(UTC).isoformat(),
    }
    if scenario == "po_lost_response":
        raise HTTPException(status_code=504, detail="simulated lost response after commit")
    if scenario == "po_accepted_timeout":
        # The order is stored before the response is dropped, so a caller-side timeout leaves the
        # supplier holding an order whose acknowledgement the caller never received.
        time.sleep(5)
    return JSONResponse(content=response, status_code=201)


@app.get("/reference/purchase-orders/{po_id}")
def lookup_purchase_order(
    po_id: str,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    order = _orders.get(po_id)
    if order is None:
        raise HTTPException(status_code=404, detail="unknown purchase order")
    return {
        "schema_version": "1.0",
        "tradeflow_po_id": po_id,
        "external_order_id": order["external_order_id"],
        "accepted_revision": order["revision"],
        "status": order["status"],
        "received_at_utc": datetime.now(UTC).isoformat(),
    }


@app.get("/reference/purchase-orders/{po_id}/confirmation")
def purchase_order_confirmation(
    po_id: str,
    x_simulator_scenario: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    scenario = _po_scenario(x_simulator_scenario)
    order = _orders.get(po_id)
    if order is None:
        raise HTTPException(status_code=404, detail="unknown purchase order")
    if scenario == "po_delayed_confirmation":
        raise HTTPException(status_code=404, detail="confirmation not yet available")
    return _confirmation_for(order, scenario, int(str(order["revision"])))
