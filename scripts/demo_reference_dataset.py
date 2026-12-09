"""Reference demo dataset, isolated simulators and one end-to-end trade workflow.

Runs inside the deployed backend container of the reference environment.

Design rules:
- Reference configuration with no HTTP surface (integration connections and their encrypted
  secrets) is created through the existing integration secret service and model layer, exactly as
  `scripts/seed_phase5_integration.py` and `scripts/prepare_phase7_e2e_state.py` already do.
- Every business record and every workflow step goes through the running application API, so
  approvals, routing, supplier confirmation, ERP export, reconciliation, shipment transitions,
  tracking ingestion and reporting are all enforced by the application itself.
- Idempotent: natural keys (supplier `external_id`, product `sku`, marker strings on requests,
  orders, shipments and documents) are reused, nothing is deleted, and existing server data is
  preserved.

The only credentials it needs come from the environment of the deployment host:
`TRADEFLOW_REFERENCE_ADMIN_PASSWORD` (existing reference administrator),
`TRADEFLOW_DEMO_USERS_PASSWORD` (shared password for the four demonstration users) and the
simulator tokens. None of them is printed or written to evidence.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.integrations.secrets import store_secret
from backend.app.models import IntegrationConnection, Organization

ORG_KEY = "REFERENCE-01"
ADMIN_EMAIL = "reference-admin@tradeflow.invalid"
MARKER = "demo-reference"
CURRENT_PERIOD = date(2026, 11, 20)
PREVIOUS_PERIOD = date(2025, 11, 6)
# The synthetic supplier confirms one fixed delivery date; matching it avoids false discrepancies.
SUPPLIER_CONFIRMED_DELIVERY = date(2026, 12, 20)
SUPPLIER_SIM = "http://supplier-api-sim:4021"
ERP_SIM = "http://erp-sim:4023"
CARRIER_SIM = "http://carrier-api-sim:4024"

SUPPLIERS = (
    ("DEMO-SUP-01", "Lumen Components (HK) Ltd", "HK", "USD"),
    ("DEMO-SUP-02", "Pearl River Textiles", "CN", "CNY"),
    ("DEMO-SUP-03", "Harbour Fasteners Ltd", "HK", "HKD"),
    ("DEMO-SUP-04", "Shenzhen Circuit Works", "CN", "CNY"),
    ("DEMO-SUP-05", "Pacific Tooling Ltd", "SG", "USD"),
)
_partner_ids = {
    "DEMO-SUP-01": "SUP-ALPHA-ELEC",
    "DEMO-SUP-02": "SUP-BETA-TEXT",
    "DEMO-SUP-03": "SUP-ALPHA-ELEC",
    "DEMO-SUP-05": "SUP-BETA-TEXT",
}
CATEGORIES = (
    ("Fasteners", "pcs"),
    ("Bearings", "pcs"),
    ("Cable assemblies", "set"),
    ("Sheet metal", "kg"),
    ("Textile rolls", "roll"),
    ("Electronics", "pcs"),
)
DEMO_USERS = (
    ("demo.procurement@tradeflow.invalid", "Demo Procurement Manager", "Procurement Manager"),
    ("demo.logistics@tradeflow.invalid", "Demo Logistics Operator", "Logistics Operator"),
    ("demo.documents@tradeflow.invalid", "Demo Document Reviewer", "Document Reviewer"),
    ("demo.management@tradeflow.invalid", "Demo Management Viewer", "Management Viewer"),
)


class ApiError(RuntimeError):
    """Raised when the application returns an unexpected status."""


class Client:
    """Small authenticated JSON client with CSRF handling for the deployed API."""

    def __init__(self, base: str, organization: str) -> None:
        self.http = httpx.Client(base_url=base, verify=False, timeout=120.0, follow_redirects=True)
        self.organization = organization
        self.user: dict[str, Any] = {}

    def login(self, email: str, password: str) -> dict[str, Any]:
        body = self.request(
            "POST",
            "/api/v1/auth/login",
            expect=(200,),
            json={"organization": self.organization, "email": email, "password": password},
        )
        self.user = body.get("user", {})
        return self.user

    def _headers(self) -> dict[str, str]:
        token = self.http.cookies.get("tradeflow_csrf", "")
        return {"X-CSRF-Token": token} if token else {}

    def request(
        self, method: str, path: str, *, expect: tuple[int, ...] = (200,), **kwargs: Any
    ) -> dict[str, Any]:
        # The web tier applies a 20 r/s per-client request limit, so a seeding burst can be
        # rejected by nginx with 429/503 before the request reaches the application. Those
        # rejections have no server-side effect, so a bounded retry with backoff is safe.
        for attempt in range(5):
            response = self.http.request(method, path, headers=self._headers(), **kwargs)
            if response.status_code in {429, 503} and attempt < 4:
                time.sleep(1.0 * (attempt + 1))
                continue
            break
        if response.status_code not in expect:
            raise ApiError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:  # pragma: no cover - binary responses are handled by callers
            return {}

    def get(self, path: str, *, expect: tuple[int, ...] = (200,), **params: Any) -> dict[str, Any]:
        return self.request("GET", path, expect=expect, params=params or None)

    def post(
        self, path: str, *, expect: tuple[int, ...] = (200, 201), **kwargs: Any
    ) -> dict[str, Any]:
        return self.request("POST", path, expect=expect, **kwargs)

    def put(self, path: str, *, expect: tuple[int, ...] = (200,), **kwargs: Any) -> dict[str, Any]:
        return self.request("PUT", path, expect=expect, **kwargs)


def _all_items(client: Client, path: str, *, limit: int = 100) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = client.get(path, limit=limit, offset=offset)
        if isinstance(page, list):
            return page
        batch = page.get("items", [])
        items.extend(batch)
        if len(batch) < limit:
            return items
        offset += limit


def _connection(
    db: Session,
    organization: Organization,
    *,
    name: str,
    kind: str,
    base_url: str,
    partner_id: str,
    token: str,
    supplier_id: Any = None,
) -> IntegrationConnection:
    """Ensure one synthetic connector and (re)store its bearer secret."""
    existing = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.organization_id == organization.id,
            IntegrationConnection.name == name,
        )
    )
    if existing is None:
        existing = IntegrationConnection(
            organization_id=organization.id,
            name=name,
            connector_type=kind,
            kind=kind,
            partner_id=partner_id,
            base_url=base_url,
            auth_method="bearer",
            request_timeout_seconds=10,
            max_retries=1,
            allow_private_network=True,
            status="enabled",
            supplier_id=supplier_id,
        )
        db.add(existing)
        db.flush()
    else:
        existing.base_url = base_url
        existing.auth_method = "bearer"
        existing.allow_private_network = True
        existing.status = "enabled"
        existing.partner_id = partner_id
        existing.supplier_id = supplier_id
        db.flush()
    store_secret(
        db,
        connection=existing,
        purpose="http_bearer",
        plaintext=token,
        actor_id=None,
    )
    return existing


def ensure_connectors(client: Client) -> dict[str, str]:
    """Create the synthetic supplier, ERP and carrier connectors and return their identifiers."""
    tokens = {
        "supplier": os.environ.get("TRADEFLOW_SIM_SUPPLIER_TOKEN", ""),
        "erp": os.environ.get("TRADEFLOW_SIM_ERP_TOKEN", ""),
        "carrier": os.environ.get("TRADEFLOW_SIM_CARRIER_TOKEN", ""),
    }
    missing = [key for key, value in tokens.items() if not value]
    if missing:
        raise SystemExit(f"missing simulator tokens: {', '.join(missing)}")
    suppliers = {item["external_id"]: item for item in _all_items(client, "/api/v1/suppliers")}
    missing_suppliers = [code for code, *_rest in SUPPLIERS if code not in suppliers]
    if missing_suppliers:
        raise SystemExit(f"demo suppliers missing: {', '.join(missing_suppliers)}")
    with Session(get_engine()) as db, db.begin():
        organization = db.scalar(select(Organization).where(Organization.legal_id == ORG_KEY))
        if organization is None:
            raise SystemExit(f"organization {ORG_KEY} missing")
        catalogue: dict[str, str] = {}
        for code, _name, _country, _currency in SUPPLIERS:
            broken = code == "DEMO-SUP-04"
            connection = _connection(
                db,
                organization,
                name=f"Demo supplier catalogue ({code}{' - invalid credential' if broken else ''})",
                kind="supplier_rest",
                base_url=SUPPLIER_SIM,
                partner_id=(
                    # The simulator publishes two supplier identities; connectors must match one.
                    _partner_ids.get(code, f"SIM-SUPPLIER-{code[-2:]}")
                ),
                token="synthetic-invalid-token" if broken else tokens["supplier"],
                supplier_id=suppliers[code]["id"],
            )
            catalogue[code] = str(connection.id)
        erp = _connection(
            db,
            organization,
            name="Demo ERP reference",
            kind="reference_erp",
            base_url=ERP_SIM,
            partner_id="SIM-ERP",
            token=tokens["erp"],
        )
        carrier = _connection(
            db,
            organization,
            name="Demo carrier reference",
            kind="carrier_rest",
            base_url=CARRIER_SIM,
            partner_id="SIM-CARRIER",
            token=tokens["carrier"],
        )
        return {
            "supplier_connections": catalogue,
            "erp_connection_id": str(erp.id),
            "carrier_connection_id": str(carrier.id),
        }


def ensure_currencies(client: Client) -> dict[str, Any]:
    """Ensure the three demo currencies exist (the reference organization starts empty)."""
    existing = {row["code"] for row in client.get("/api/v1/currencies")}
    created = []
    for code, name, minor_units in (
        ("USD", "US Dollar", 2),
        ("HKD", "Hong Kong Dollar", 2),
        ("CNY", "Chinese Yuan", 2),
    ):
        if code in existing:
            continue
        client.put(
            f"/api/v1/currencies/{code}",
            json={"code": code, "name": name, "minor_units": minor_units, "active": True},
        )
        created.append(code)
    return {"created": created, "existing": sorted(existing)}


def ensure_catalog(client: Client) -> dict[str, Any]:
    """Create 5 suppliers, 50 products, 100 supplier mappings and 100 price records."""
    suppliers = {row["external_id"]: row for row in _all_items(client, "/api/v1/suppliers")}
    for external_id, name, country, currency in SUPPLIERS:
        if external_id not in suppliers:
            suppliers[external_id] = client.post(
                "/api/v1/suppliers",
                json={
                    "name": name,
                    "external_id": external_id,
                    "country": country,
                    "currency_code": currency,
                },
            )
    products = {row["sku"]: row for row in _all_items(client, "/api/v1/products")}
    for index in range(1, 51):
        sku = f"DEMO-PRD-{index:03d}"
        if sku in products:
            continue
        category, unit = CATEGORIES[(index - 1) % len(CATEGORIES)]
        products[sku] = client.post(
            "/api/v1/products",
            json={
                "sku": sku,
                "description": f"Demo {category.lower()} item {index:02d} (synthetic)",
                "unit": unit,
            },
        )
    mappings = {
        (row["supplier_id"], row["product_id"]): row
        for row in _all_items(client, "/api/v1/supplier-products")
    }
    prices = {
        (row["supplier_product_id"], str(row["valid_from"]))
        for row in _all_items(client, "/api/v1/prices")
    }
    created_prices = 0
    for supplier_index, (external_id, _name, _country, currency) in enumerate(SUPPLIERS):
        supplier = suppliers[external_id]
        for offset in range(20):
            product_index = (supplier_index * 10 + offset) % 50 + 1
            product = products[f"DEMO-PRD-{product_index:03d}"]
            mapping = mappings.get((supplier["id"], product["id"]))
            if mapping is None:
                mapping = client.post(
                    "/api/v1/supplier-products",
                    json={
                        "supplier_id": supplier["id"],
                        "product_id": product["id"],
                        "supplier_sku": f"DEMO-SKU-{supplier_index + 1:02d}-{offset:02d}",
                    },
                )
                mappings[(supplier["id"], product["id"])] = mapping
            valid_from = PREVIOUS_PERIOD if offset % 5 == 0 else CURRENT_PERIOD
            if (mapping["id"], str(valid_from)) in prices:
                continue
            amount = (
                Decimal("5.00")
                + Decimal(product_index) * Decimal("1.35")
                + Decimal(supplier_index) * Decimal("0.40")
            )
            client.post(
                "/api/v1/prices",
                json={
                    "supplier_product_id": mapping["id"],
                    "amount": str(amount.quantize(Decimal("0.01"))),
                    "currency_code": currency,
                    "minimum_order_quantity": "1.000",
                    "lead_days": 7 + (product_index % 14),
                    "valid_from": str(valid_from),
                },
            )
            prices.add((mapping["id"], str(valid_from)))
            created_prices += 1
    return {
        "suppliers": len(SUPPLIERS),
        "products": 50,
        "supplier_products": len(mappings),
        "prices": len(prices),
        "prices_created_this_run": created_prices,
    }


def ensure_exchange_rates(client: Client) -> dict[str, Any]:
    """Ingest reference FX rates for the current and the previous reporting period."""
    ingested = []
    for moment in (PREVIOUS_PERIOD, CURRENT_PERIOD):
        result = client.post(
            "/api/v1/procurement/exchange-rates/ingest",
            json={
                "effective_date": str(moment),
                "provider": "reference",
                "currencies": ["USD", "HKD", "CNY"],
            },
            expect=(200, 201, 409),
        )
        ingested.append({"effective_date": str(moment), "result": result})
    return {"ingested": ingested}


def catalog_index(client: Client) -> dict[str, Any]:
    """Load the reference catalogue once and index it for deterministic order building."""
    suppliers = {row["external_id"]: row for row in _all_items(client, "/api/v1/suppliers")}
    products = {row["id"]: row for row in _all_items(client, "/api/v1/products")}
    mappings = _all_items(client, "/api/v1/supplier-products")
    prices = {
        (row["supplier_product_id"], row["valid_from"]): row
        for row in _all_items(client, "/api/v1/prices")
    }
    offers: dict[str, list[dict[str, Any]]] = {code: [] for code in suppliers}
    by_supplier = {
        supplier_id: code
        for code, supplier_id in ((code, row["id"]) for code, row in suppliers.items())
    }
    for mapping in sorted(mappings, key=lambda row: row["supplier_sku"]):
        code = by_supplier.get(mapping["supplier_id"])
        if code is None:
            continue
        product = products.get(mapping["product_id"])
        if product is None:
            continue
        valid = sorted((key for key in prices if key[0] == mapping["id"]), key=lambda key: key[1])
        if not valid:
            continue
        price = prices[valid[-1]]
        offers[code].append({"mapping": mapping, "product": product, "price": price})
    return {"suppliers": suppliers, "offers": offers}


def _order_lines(
    index: dict[str, Any], code: str, count: int, quantity: int
) -> list[dict[str, Any]]:
    offers = index["offers"][code]
    lines = []
    for position in range(count):
        offer = offers[position % len(offers)]
        lines.append(
            {
                "product_id": offer["product"]["id"],
                "supplier_product_id": offer["mapping"]["id"],
                "internal_sku": offer["product"]["sku"],
                "supplier_sku": offer["mapping"]["supplier_sku"],
                "description": offer["product"]["description"],
                "quantity": str(quantity),
                "uom": offer["product"]["unit"],
                "unit_price": str(offer["price"]["amount"]),
                "discount_percent": "0",
            }
        )
    return lines


def ensure_requests(client: Client, index: dict[str, Any]) -> dict[str, Any]:
    """Create 15 purchase requests (12 submitted, 3 left as drafts)."""
    existing = {
        row.get("justification") or ""
        for row in _all_items(client, "/api/v1/procurement/purchase-requests")
    }
    created = 0
    identifiers: list[dict[str, str]] = []
    for number in range(1, 16):
        marker = f"{MARKER}:PR-{number:02d}"
        code = SUPPLIERS[(number - 1) % len(SUPPLIERS)][0]
        currency = SUPPLIERS[(number - 1) % len(SUPPLIERS)][3]
        lines = [
            {
                "product_id": offer["product"]["id"],
                "description": offer["product"]["description"],
                "quantity": str(10 + number),
                "uom": offer["product"]["unit"],
                "estimated_unit_price": str(offer["price"]["amount"]),
            }
            for offer in index["offers"][code][:3]
        ]
        if marker in existing:
            identifiers.append({"marker": marker, "state": "reused"})
            continue
        request = client.post(
            "/api/v1/procurement/purchase-requests",
            json={
                "currency_code": currency,
                "priority": ("high" if number % 5 == 0 else "normal"),
                "required_by": str(CURRENT_PERIOD + timedelta(days=21 + number)),
                "justification": marker,
                "notes": f"Synthetic demo request {number:02d} for the reference environment",
                "preferred_supplier_id": index["suppliers"][code]["id"],
                "lines": lines,
            },
        )
        if number <= 12:
            client.post(f"/api/v1/procurement/purchase-requests/{request['id']}/submit")
        identifiers.append(
            {"marker": marker, "id": request["id"], "number": request["request_number"]}
        )
        created += 1
    return {"created": created, "requests": identifiers}


def ensure_approval_policies() -> dict[str, Any]:
    """Create the reference approval policies (configuration; there is no HTTP surface for them)."""
    from backend.app.models import ApprovalPolicy

    with Session(get_engine()) as db, db.begin():
        organization = db.scalar(select(Organization).where(Organization.legal_id == ORG_KEY))
        if organization is None:
            raise SystemExit(f"organization {ORG_KEY} missing")
        existing = {
            row.name
            for row in db.scalars(
                select(ApprovalPolicy).where(ApprovalPolicy.organization_id == organization.id)
            )
        }
        policies = (
            {
                "name": "Reference standard purchase",
                "min_amount": Decimal("0"),
                "max_amount": Decimal("10000"),
                "required_role": "Procurement Manager",
                "required_approvals": 1,
                "priority": 10,
                "notes": "Synthetic demo policy: single approval below the review threshold.",
            },
            {
                "name": "Reference high value purchase",
                "min_amount": Decimal("10000"),
                "max_amount": None,
                "required_role": "Procurement Manager",
                "required_approvals": 1,
                "priority": 20,
                "notes": "Synthetic demo policy: management review above the threshold.",
            },
        )
        created = []
        for policy in policies:
            if policy["name"] in existing:
                continue
            db.add(
                ApprovalPolicy(
                    organization_id=organization.id,
                    active=True,
                    enforce_separation=True,
                    **policy,
                )
            )
            created.append(policy["name"])
    return {"created": created, "existing": sorted(existing)}


def ensure_users(client: Client, password: str) -> dict[str, str]:
    """Create the four demonstration users and assign their roles through the admin API."""
    roles = {row["name"]: row["id"] for row in _all_items(client, "/api/v1/roles")}
    existing = {row["email"]: row for row in _all_items(client, "/api/v1/users")}
    created: dict[str, str] = {}
    for email, display_name, role_name in DEMO_USERS:
        user = existing.get(email)
        if user is None:
            user = client.post(
                "/api/v1/users",
                json={"email": email, "display_name": display_name, "password": password},
            )
            created[email] = "created"
        else:
            created[email] = "reused"
        client.put(f"/api/v1/users/{user['id']}/roles", json={"role_ids": [roles[role_name]]})
    return created


# (marker, supplier code, lifecycle target, order date, purchase request index or None)
ORDER_PLAN: tuple[tuple[str, str, str, date, int | None], ...] = (
    ("PO-01", "DEMO-SUP-01", "draft", CURRENT_PERIOD, 1),
    ("PO-02", "DEMO-SUP-02", "draft", PREVIOUS_PERIOD, None),
    ("PO-03", "DEMO-SUP-03", "draft", CURRENT_PERIOD, 2),
    ("PO-04", "DEMO-SUP-01", "pending_approval", CURRENT_PERIOD, 3),
    ("PO-05", "DEMO-SUP-02", "pending_approval", CURRENT_PERIOD, None),
    ("PO-06", "DEMO-SUP-03", "pending_approval", PREVIOUS_PERIOD, 4),
    ("PO-07", "DEMO-SUP-05", "pending_approval", CURRENT_PERIOD, None),
    ("PO-08", "DEMO-SUP-01", "approved", CURRENT_PERIOD, 5),
    ("PO-09", "DEMO-SUP-03", "approved", CURRENT_PERIOD, None),
    ("PO-10", "DEMO-SUP-02", "approved", PREVIOUS_PERIOD, 6),
    ("PO-11", "DEMO-SUP-04", "rejected", CURRENT_PERIOD, None),
    ("PO-12", "DEMO-SUP-01", "confirmed", CURRENT_PERIOD, 7),
    ("PO-13", "DEMO-SUP-02", "confirmed", CURRENT_PERIOD, None),
    ("PO-14", "DEMO-SUP-03", "confirmed", CURRENT_PERIOD, 8),
    ("PO-15", "DEMO-SUP-05", "confirmed", CURRENT_PERIOD, None),
    ("PO-16", "DEMO-SUP-01", "erp_synced", CURRENT_PERIOD, 9),
    ("PO-17", "DEMO-SUP-03", "erp_synced", CURRENT_PERIOD, None),
    ("PO-18", "DEMO-SUP-02", "awaiting_confirmation", CURRENT_PERIOD, None),
    ("PO-19", "DEMO-SUP-01", "discrepancy_detected", CURRENT_PERIOD, None),
    ("PO-20", "DEMO-SUP-04", "cancelled", CURRENT_PERIOD, None),
)


def supplier_scenario(scenario: str) -> None:
    """Drive the synthetic supplier simulator into a named scenario (control token required)."""
    token = os.environ.get("TRADEFLOW_SIM_CONTROL_TOKEN", "")
    with httpx.Client(base_url=SUPPLIER_SIM, timeout=20.0) as client:
        response = client.post(
            "/_control/scenario", json={"scenario": scenario}, headers={"x-control-token": token}
        )
        if response.status_code != 200:
            raise ApiError(f"supplier scenario control failed: {response.status_code}")


def erp_scenario(scenario: str) -> None:
    """Drive the synthetic ERP simulator into a named scenario (control token required)."""
    token = os.environ.get("TRADEFLOW_SIM_CONTROL_TOKEN", "")
    with httpx.Client(base_url=ERP_SIM, timeout=20.0) as client:
        response = client.post(
            "/_control/scenario", json={"scenario": scenario}, headers={"x-control-token": token}
        )
        if response.status_code != 200:
            raise ApiError(f"ERP scenario control failed: {response.status_code}")


def approve_order(
    client: Client, order_id: str, *, approver_password: str, decision: str = "approve"
) -> dict[str, Any]:
    """Submit an order for approval and record the decision as the procurement manager."""
    submitted = client.post(f"/api/v1/procurement/purchase-orders/{order_id}/submit-approval")
    approval_id = submitted["approval_request_id"]
    client.login("demo.procurement@tradeflow.invalid", approver_password)
    try:
        result: dict[str, Any] = {}
        for _ in range(int(submitted.get("required_approvals") or 1)):
            result = client.post(
                f"/api/v1/procurement/approvals/{approval_id}/decision",
                json={"decision": decision, "comment": f"Synthetic {decision} (demo reference)"},
            )
            if result.get("order_status") != "pending_approval":
                break
    finally:
        client.login(ADMIN_EMAIL, os.environ["TRADEFLOW_REFERENCE_ADMIN_PASSWORD"])
    return {
        "approval_request_id": approval_id,
        "policy": submitted.get("policy"),
        "required_approvals": submitted.get("required_approvals"),
        "decision": result,
    }


def _decide_pending(client: Client, order_id: str, approver_password: str, decision: str) -> None:
    """Record a decision for the pending approval request of one order."""
    pending = client.get("/api/v1/procurement/approvals", status="pending", limit=100).get(
        "items", []
    )
    for row in pending:
        if row.get("order_id") != order_id:
            continue
        client.login("demo.procurement@tradeflow.invalid", approver_password)
        try:
            client.post(
                f"/api/v1/procurement/approvals/{row['id']}/decision",
                json={"decision": decision, "comment": f"Synthetic {decision} (demo reference)"},
                expect=(200, 201, 409, 422),
            )
        finally:
            client.login(ADMIN_EMAIL, os.environ["TRADEFLOW_REFERENCE_ADMIN_PASSWORD"])
        return


def advance_order(
    client: Client,
    order_id: str,
    target: str,
    *,
    connection_id: str,
    erp_connection_id: str,
    approver_password: str,
) -> list[str]:
    """Drive one order towards its planned state, tolerating an already-progressed order."""
    steps: list[str] = []

    def status() -> str:
        return client.get(f"/api/v1/procurement/purchase-orders/{order_id}")["status"]

    current = status()
    if target == "draft":
        return [current]
    if target == "cancelled":
        if current != "cancelled":
            client.post(
                f"/api/v1/procurement/purchase-orders/{order_id}/cancel",
                json={"reason": "Synthetic cancellation (demo reference)"},
                expect=(200, 201, 409, 422),
            )
            steps.append("cancelled")
        return steps or [status()]
    decision = "reject" if target == "rejected" else "approve"
    if current in {"draft", "rejected", "discrepancy_detected"}:
        approval = approve_order(
            client, order_id, approver_password=approver_password, decision=decision
        )
        steps.append(f"approval:{approval['decision'].get('order_status')}")
    elif current == "pending_approval":
        _decide_pending(client, order_id, approver_password, decision)
        steps.append(f"approval:{status()}")
    current = status()
    if target in {"pending_approval", "rejected", "approved"}:
        return steps or [current]
    if current == "approved":
        routing = client.post(
            f"/api/v1/procurement/purchase-orders/{order_id}/route",
            params={"connection_id": connection_id},
        )
        steps.append(f"routed:{routing.get('status')}")
        current = status()
    if current in {"sent", "awaiting_confirmation"} and target != "awaiting_confirmation":
        confirmation = client.post(
            f"/api/v1/procurement/purchase-orders/{order_id}/confirmations/retrieve"
        )
        steps.append(f"confirmation:{confirmation.get('order_status')}")
    if target == "discrepancy_detected":
        client.post(
            f"/api/v1/procurement/purchase-orders/{order_id}/erp-sync",
            params={"connection_id": erp_connection_id},
            expect=(200, 201, 409, 422),
        )
        client.post(
            f"/api/v1/procurement/purchase-orders/{order_id}/revise",
            json={"reason": "Synthetic revision for the reference discrepancy demo"},
            expect=(200, 201, 409, 422),
        )
        approve_order(client, order_id, approver_password=approver_password)
        erp_scenario("version_conflict")
        try:
            conflict = client.post(
                f"/api/v1/procurement/purchase-orders/{order_id}/erp-sync",
                params={"connection_id": erp_connection_id},
                expect=(200, 201, 409, 422),
            )
        finally:
            erp_scenario("ok")
        steps.append(f"erp_conflict:{'recorded' if conflict else 'none'}")
    if target == "erp_synced":
        detail = client.get(f"/api/v1/procurement/purchase-orders/{order_id}")
        if not detail.get("erp_synced_at"):
            erp = client.post(
                f"/api/v1/procurement/purchase-orders/{order_id}/erp-sync",
                params={"connection_id": erp_connection_id},
            )
            steps.append(f"erp:{erp.get('erp_status')}")
    return steps or [status()]


def _demo_requests(client: Client) -> dict[str, dict[str, Any]]:
    """Map demo markers to existing purchase requests using detail reads."""
    found: dict[str, dict[str, Any]] = {}
    for row in _all_items(client, "/api/v1/procurement/purchase-requests"):
        detail = client.get(f"/api/v1/procurement/purchase-requests/{row['id']}")
        marker = detail.get("justification") or ""
        if marker.startswith(f"{MARKER}:"):
            found.setdefault(marker, detail)
    return found


def _demo_orders(client: Client) -> dict[str, dict[str, Any]]:
    """Map demo markers to existing orders using detail reads (list views omit notes)."""
    found: dict[str, dict[str, Any]] = {}
    for row in _all_items(client, "/api/v1/procurement/purchase-orders"):
        detail = client.get(f"/api/v1/procurement/purchase-orders/{row['id']}")
        marker = detail.get("internal_notes") or ""
        if marker.startswith(f"{MARKER}:"):
            found.setdefault(marker, detail)
    return found


def ensure_orders(
    client: Client, index: dict[str, Any], connections: dict[str, Any], *, approver_password: str
) -> dict[str, Any]:
    """Create 20 purchase orders and drive each into its planned valid lifecycle state."""
    requests_by_marker: dict[str, dict[str, Any]] = {}
    for row in _all_items(client, "/api/v1/procurement/purchase-requests"):
        detail = client.get(f"/api/v1/procurement/purchase-requests/{row['id']}")
        marker = detail.get("justification") or ""
        if marker.startswith(f"{MARKER}:"):
            requests_by_marker.setdefault(marker, detail)
    existing = _demo_orders(client)
    codes = [item[0] for item in SUPPLIERS]
    orders: list[dict[str, Any]] = []
    for number, (marker, code, target, order_date, request_index) in enumerate(ORDER_PLAN, 1):
        note = f"{MARKER}:{marker}"
        currency = SUPPLIERS[codes.index(code)][3]
        order = existing.get(note)
        created = False
        if order is None:
            request_row = (
                requests_by_marker.get(f"{MARKER}:PR-{request_index:02d}")
                if request_index
                else None
            )
            payload: dict[str, Any] = {
                "supplier_id": index["suppliers"][code]["id"],
                "currency_code": currency,
                "order_date": str(order_date),
                "requested_delivery_date": str(
                    SUPPLIER_CONFIRMED_DELIVERY
                    if order_date == CURRENT_PERIOD
                    else order_date + timedelta(days=28)
                ),
                "payment_terms": "Net 30",
                "incoterms": "FOB",
                "shipping_destination": "Singapore",
                "internal_notes": note,
                "supplier_notes": "Synthetic demo order for the reference environment",
                "lines": _order_lines(index, code, 2 + (number % 2), 20 + number),
            }
            if request_row and request_row.get("id"):
                payload["purchase_request_id"] = request_row["id"]
            order = client.post("/api/v1/procurement/purchase-orders", json=payload)
            created = True
        order_id = order["id"]
        steps = advance_order(
            client,
            order_id,
            target,
            connection_id=connections["supplier_connections"][code],
            erp_connection_id=connections["erp_connection_id"],
            approver_password=approver_password,
        )
        detail = client.get(f"/api/v1/procurement/purchase-orders/{order_id}")
        orders.append(
            {
                "marker": marker,
                "id": order_id,
                "number": detail.get("order_number"),
                "target": target,
                "status": detail.get("status"),
                "currency": detail.get("currency_code"),
                "order_date": detail.get("order_date"),
                "total_amount": detail.get("total_amount"),
                "normalized_total": detail.get("normalized_total"),
                "created_this_run": created,
                "steps": steps,
            }
        )
    return {"orders": orders}


SHIPMENT_PLAN: tuple[tuple[str, str, str], ...] = (
    ("SHP-01", "draft", "PO-12"),
    ("SHP-02", "booked", "PO-12"),
    ("SHP-03", "in_transit", "PO-13"),
    ("SHP-04", "customs_clearance", "PO-14"),
    ("SHP-05", "out_for_delivery", "PO-15"),
    ("SHP-06", "delivered", "PO-16"),
    ("SHP-07", "delivered", "PO-17"),
    ("SHP-08", "exception", "PO-13"),
    ("SHP-09", "booked", "PO-16"),
    ("SHP-10", "cancelled", "PO-17"),
)
SHIPMENT_PATH = {
    "draft": [],
    "booked": ["booked"],
    "in_transit": ["booked", "in_transit"],
    "customs_clearance": ["booked", "in_transit", "customs_clearance"],
    "out_for_delivery": ["booked", "in_transit", "customs_clearance", "out_for_delivery"],
    "delivered": ["booked", "in_transit", "out_for_delivery", "delivered"],
    "exception": ["booked", "exception"],
    "cancelled": [],
}


def _document_bytes(number: int, document_type: str) -> bytes:
    """Render a small synthetic trade document as a scanned PDF."""
    image = Image.new("RGB", (1000, 1300), "white")
    draw = ImageDraw.Draw(image)
    title = ImageFont.load_default(size=30)
    body = ImageFont.load_default(size=22)
    draw.text((60, 70), document_type.replace("_", " ").upper(), fill="black", font=title)
    draw.text((60, 130), f"Reference: DEMO-DOC-{number:02d}", fill="black", font=body)
    draw.text((60, 180), "Supplier: Demo Reference Supplier (synthetic)", fill="black", font=body)
    draw.text((60, 230), "Currency: USD   Incoterm: FOB   Origin: HK", fill="black", font=body)
    draw.text((60, 300), "Item      Description            Qty   Unit    Amount", font=body)
    for row in range(3):
        draw.text(
            (60, 350 + row * 45),
            f"REF-{1000 + row}  Demo item {row + 1}     {5 + row}   {10 + row}.00",
            fill="black",
            font=body,
        )
    draw.text((60, 520), f"Total amount: USD {number * 125}.00", fill="black", font=body)
    draw.text(
        (60, 600),
        "Synthetic reference fixture - not a real trade document",
        fill="black",
        font=body,
    )
    image = image.rotate(1.2, expand=True, fillcolor="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=150.0)
    return buffer.getvalue()


def ensure_documents(client: Client, index: dict[str, Any]) -> dict[str, Any]:
    """Upload 15 representative synthetic trade documents through the real ingest API."""
    existing = {row["filename"] for row in _all_items(client, "/api/v1/documents")}
    codes = [item[0] for item in SUPPLIERS]
    created: list[dict[str, Any]] = []
    for number in range(1, 16):
        filename = f"demo-reference-doc-{number:02d}.pdf"
        if filename in existing:
            continue
        code = codes[(number - 1) % len(codes)]
        document_type = (
            "commercial_invoice",
            "packing_list",
            "supplier_quotation",
            "bill_of_lading",
        )[(number - 1) % 4]
        response = client.http.post(
            "/api/v1/documents",
            files={"file": (filename, _document_bytes(number, document_type), "application/pdf")},
            data={
                "auto_process": "true" if number % 3 == 0 else "false",
                "document_type": document_type,
                "supplier_id": index["suppliers"][code]["id"],
            },
            headers=client._headers(),
        )
        if response.status_code not in {200, 201}:
            raise ApiError(f"document upload failed: {response.status_code} {response.text[:200]}")
        body = response.json()
        created.append(
            {
                "filename": filename,
                "document_type": document_type,
                "id": body["document"]["id"],
                "status": body["document"]["status"],
            }
        )
    return {"created_this_run": created, "expected_total": 15}


def ensure_shipments(
    client: Client, orders: list[dict[str, Any]], connections: dict[str, Any]
) -> dict[str, Any]:
    """Create 10 shipments with carrier registration, transitions and tracking histories."""
    by_marker = {row["marker"]: row for row in orders}
    shippable = [
        row
        for row in orders
        if row["status"]
        in {"confirmed", "in_fulfillment", "ready_for_shipment", "partially_confirmed"}
    ]
    if not shippable:
        raise ApiError("no shippable confirmed orders available for the demo shipments")
    existing = {
        (row.get("external_reference") or ""): row
        for row in _all_items(client, "/api/v1/logistics/shipments")
    }
    shipments: list[dict[str, Any]] = []
    for index, (marker, target, order_marker) in enumerate(SHIPMENT_PLAN):
        reference = f"{MARKER}:{marker}"
        planned = by_marker[order_marker]
        order = planned if planned in shippable else shippable[index % len(shippable)]
        detail = client.get(f"/api/v1/procurement/purchase-orders/{order['id']}")
        lines = [
            {
                "order_id": order["id"],
                "order_line_id": line["id"],
                "quantity": "2.000",
                "package_count": 1,
            }
            for line in detail["lines"][:2]
        ]
        shipment = existing.get(reference)
        if shipment is None:
            shipment = client.post(
                "/api/v1/logistics/shipments",
                json={
                    "mode": "ocean",
                    "order_ids": [order["id"]],
                    "lines": lines,
                    "external_reference": reference,
                    "carrier_connection_id": connections["carrier_connection_id"],
                    "carrier_name": "Demo carrier reference",
                    "origin_location": "Hong Kong",
                    "destination_location": "Singapore",
                    "incoterms": "FOB",
                    "currency_code": "USD",
                    "planned_departure": str(CURRENT_PERIOD),
                    "planned_arrival": str(CURRENT_PERIOD + timedelta(days=18)),
                    "estimated_delivery": str(CURRENT_PERIOD + timedelta(days=20)),
                    "notes": f"{MARKER}:{marker} synthetic shipment",
                },
            )
        shipment_id = shipment["id"]
        steps: list[str] = [shipment["status"]]
        if target != "draft":
            client.post(
                f"/api/v1/logistics/shipments/{shipment_id}/register",
                expect=(200, 201, 409, 422),
            )
            for status in SHIPMENT_PATH[target]:
                current = client.get(f"/api/v1/logistics/shipments/{shipment_id}")["status"]
                if current == status:
                    continue
                client.post(
                    f"/api/v1/logistics/shipments/{shipment_id}/transition",
                    json={"status": status, "note": f"Synthetic {status} (demo reference)"},
                    expect=(200, 201, 409, 422),
                )
                steps.append(status)
            if index in {2, 4, 5, 6, 7}:
                first = client.post(
                    f"/api/v1/logistics/shipments/{shipment_id}/sync-tracking",
                    expect=(200, 201, 409, 422),
                )
                second = client.post(
                    f"/api/v1/logistics/shipments/{shipment_id}/sync-tracking",
                    expect=(200, 201, 409, 422),
                )
                events = second.get("events", first.get("events"))
                steps.append(f"tracking:events={events}")
        if target == "cancelled":
            client.post(
                f"/api/v1/logistics/shipments/{shipment_id}/transition",
                json={"status": "cancelled", "note": "Synthetic cancellation (demo reference)"},
                expect=(200, 201, 409, 422),
            )
            steps.append("cancelled")
        final = client.get(f"/api/v1/logistics/shipments/{shipment_id}")
        shipments.append(
            {
                "marker": marker,
                "id": shipment_id,
                "number": final.get("shipment_number"),
                "target": target,
                "status": final.get("status"),
                "order_id": order["id"],
                "order_marker": order_marker,
                "tracking_number": final.get("tracking_number"),
                "carrier_reference": final.get("carrier_reference"),
                "steps": steps,
            }
        )
    return {"shipments": shipments}


NOTIFICATIONS = (
    (
        "integration",
        "high",
        "Supplier catalogue import failed",
        "The synthetic supplier connector rejected its credential; the import needs operator "
        "review before the next catalogue synchronization.",
        f"{MARKER}:notification:integration",
        "/integrations",
    ),
    (
        "logistics",
        "medium",
        "Shipment exception requires review",
        "A synthetic shipment is in exception state after a carrier tracking update.",
        f"{MARKER}:notification:logistics",
        "/shipments",
    ),
    (
        "procurement",
        "medium",
        "Purchase orders awaiting approval",
        "Approval requests for synthetic demo orders are pending a procurement decision.",
        f"{MARKER}:notification:procurement",
        "/approvals",
    ),
)


def ensure_notifications(client: Client) -> dict[str, Any]:
    """Publish representative inbox notifications idempotently and dispatch the queue."""
    from backend.app.notifications import service as notification_service

    with Session(get_engine()) as db, db.begin():
        organization = db.scalar(select(Organization).where(Organization.legal_id == ORG_KEY))
        if organization is None:
            raise SystemExit(f"organization {ORG_KEY} missing")
        published = []
        for category, severity, title, body, dedupe, link in NOTIFICATIONS:
            notification, created = notification_service.publish(
                db,
                organization_id=organization.id,
                category=category,
                severity=severity,
                title=title,
                body=body,
                dedupe_key=dedupe,
                link_path=link,
            )
            published.append({"dedupe_key": dedupe, "created": created, "id": str(notification.id)})
    dispatched = client.post("/api/v1/notifications/dispatch", expect=(200, 201, 409, 422))
    return {"published": published, "dispatch": dispatched}


def record_integration_failure(client: Client) -> dict[str, Any]:
    """Exercise the failing synthetic connector so a genuine failure record exists."""
    connection_id = None
    for row in _all_items(client, "/api/v1/integrations/connections"):
        if "invalid credential" in row["name"]:
            connection_id = row["id"]
    if connection_id is None:
        raise ApiError("failing demo connector not found")
    test = client.post(
        f"/api/v1/integrations/connections/{connection_id}/test", expect=(200, 201, 409, 422)
    )
    execution = client.post(
        f"/api/v1/integrations/connections/{connection_id}/synchronizations",
        expect=(200, 202, 409, 422),
    )
    return {"connection_id": connection_id, "test": test, "synchronization": execution}


def _wait_execution(
    client: Client, connection_id: str, *, after: str | None = None, timeout: float = 90.0
) -> dict[str, Any]:
    """Wait for a terminal execution started after the given timestamp (newest first)."""
    deadline = time.monotonic() + timeout
    seen: dict[str, Any] = {}
    while time.monotonic() < deadline:
        rows = client.get(
            "/api/v1/integrations/executions", connection_id=connection_id, limit=5
        ).get("items", [])
        for row in rows:
            if after and str(row.get("started_at") or "") <= after:
                continue
            if row.get("outcome") in {"succeeded", "failed", "skipped"}:
                return row
            seen = row
        time.sleep(2)
    return seen


def run_workflow(
    client: Client, index: dict[str, Any], connections: dict[str, Any], *, approver_password: str
) -> dict[str, Any]:
    """Execute one genuine end-to-end workflow through the deployed application APIs."""
    steps: list[dict[str, Any]] = []

    def step(name: str, payload: dict[str, Any]) -> None:
        steps.append({"step": name, "payload": payload})

    supplier_connection = connections["supplier_connections"]["DEMO-SUP-01"]
    baseline = (
        client.get(
            "/api/v1/integrations/executions", connection_id=supplier_connection, limit=1
        ).get("items")
        or [{}]
    )[0].get("started_at")
    synchronization = client.post(
        f"/api/v1/integrations/connections/{supplier_connection}/synchronizations",
        json={"mode": "incremental"},
        expect=(200, 201, 202, 409, 422),
    )
    execution = _wait_execution(client, supplier_connection, after=str(baseline or ""))
    batches = client.get("/api/v1/integrations/imports", connection_id=supplier_connection, limit=5)
    batch = (batches.get("items") or [{}])[0]
    applied: dict[str, Any] = {}
    applicable = {"staged", "validated", "pending_review", "ready_to_apply"}
    if batch.get("id") and batch.get("status") in applicable:
        applied = client.post(
            f"/api/v1/integrations/imports/{batch['id']}/apply",
            json={"mode": "apply"},
            expect=(200, 201, 409, 422),
        )
    step(
        "1.supplier_catalog_import",
        {
            "job_id": synchronization.get("job_id"),
            "execution_outcome": execution.get("outcome"),
            "records_retrieved": execution.get("records_retrieved"),
            "records_inserted": execution.get("records_inserted"),
            "records_updated": execution.get("records_updated"),
            "import_batch_id": batch.get("id"),
            "import_batch_status": batch.get("status"),
            "applied": applied.get("status") if applied else None,
        },
    )

    request = client.post(
        "/api/v1/procurement/purchase-requests",
        json={
            "currency_code": "USD",
            "priority": "high",
            "required_by": str(CURRENT_PERIOD + timedelta(days=14)),
            "justification": f"{MARKER}:WF-REQUEST",
            "notes": "End-to-end workflow purchase request (synthetic)",
            "preferred_supplier_id": index["suppliers"]["DEMO-SUP-01"]["id"],
            "lines": [
                {
                    "product_id": offer["product"]["id"],
                    "description": offer["product"]["description"],
                    "quantity": "40",
                    "uom": offer["product"]["unit"],
                    "estimated_unit_price": str(offer["price"]["amount"]),
                }
                for offer in index["offers"]["DEMO-SUP-01"][:2]
            ],
        },
        expect=(201, 409),
    )
    client.post(f"/api/v1/procurement/purchase-requests/{request['id']}/submit", expect=(200, 409))
    step("2.purchase_request", {"id": request["id"], "number": request.get("request_number")})

    order = client.post(
        "/api/v1/procurement/purchase-orders",
        json={
            "supplier_id": index["suppliers"]["DEMO-SUP-01"]["id"],
            "currency_code": "USD",
            "purchase_request_id": request["id"],
            "order_date": str(CURRENT_PERIOD),
            "requested_delivery_date": str(SUPPLIER_CONFIRMED_DELIVERY),
            "payment_terms": "Net 30",
            "incoterms": "FOB",
            "shipping_destination": "Singapore",
            "internal_notes": f"{MARKER}:WF-ORDER",
            "lines": _order_lines(index, "DEMO-SUP-01", 3, 40),
        },
        expect=(201, 409),
    )
    step("3.purchase_order", order)

    approval = approve_order(client, order["id"], approver_password=approver_password)
    approved = client.get(f"/api/v1/procurement/purchase-orders/{order['id']}")
    step(
        "4.approval",
        {
            "approval_request_id": approval["approval_request_id"],
            "policy": approval["policy"],
            "required_approvals": approval["required_approvals"],
            "decision_status": approval["decision"].get("status"),
            "order_status": approved["status"],
            "approved_at": approved.get("approved_at"),
            "fx_rate_to_base": approved.get("fx_rate_to_base"),
            "lines": len(approved["lines"]),
            "total_amount": approved["total_amount"],
        },
    )

    routing = client.post(
        f"/api/v1/procurement/purchase-orders/{order['id']}/route",
        params={"connection_id": supplier_connection},
    )
    confirmation = client.post(
        f"/api/v1/procurement/purchase-orders/{order['id']}/confirmations/retrieve"
    )
    step(
        "5.supplier_confirmation",
        {
            "routing_status": routing.get("status"),
            "external_order_id": routing.get("external_order_id"),
            "confirmation_status": confirmation.get("status"),
            "order_status": confirmation.get("order_status"),
            "discrepancies": confirmation.get("discrepancies"),
        },
    )

    erp = client.post(
        f"/api/v1/procurement/purchase-orders/{order['id']}/erp-sync",
        params={"connection_id": connections["erp_connection_id"]},
    )
    step("6.erp_synchronization", erp)

    reconciliation = client.post(
        f"/api/v1/procurement/purchase-orders/{order['id']}/reconciliations",
        json={"report_currency": "HKD"},
    )
    step("7.financial_reconciliation", reconciliation)

    detail = client.get(f"/api/v1/procurement/purchase-orders/{order['id']}")
    reused = [
        row
        for row in _all_items(client, "/api/v1/logistics/shipments")
        if row.get("external_reference") == f"{MARKER}:WF-SHIPMENT"
    ]
    if reused:
        shipment = client.get(f"/api/v1/logistics/shipments/{reused[0]['id']}")
    else:
        shipment = client.post(
            "/api/v1/logistics/shipments",
            json={
                "mode": "ocean",
                "order_ids": [order["id"]],
                "lines": [
                    {
                        "order_id": order["id"],
                        "order_line_id": line["id"],
                        "quantity": "20.000",
                        "package_count": 2,
                    }
                    for line in detail["lines"][:2]
                ],
                "external_reference": f"{MARKER}:WF-SHIPMENT",
                "carrier_connection_id": connections["carrier_connection_id"],
                "carrier_name": "Demo carrier reference",
                "origin_location": "Hong Kong",
                "destination_location": "Singapore",
                "incoterms": "FOB",
                "currency_code": "USD",
                "planned_departure": str(CURRENT_PERIOD),
                "planned_arrival": str(CURRENT_PERIOD + timedelta(days=16)),
                "notes": "End-to-end workflow shipment (synthetic)",
            },
            expect=(201, 409),
        )
    registration = client.post(
        f"/api/v1/logistics/shipments/{shipment['id']}/register",
        expect=(200, 201, 409, 422),
    )
    for status in ("booked", "in_transit", "out_for_delivery", "delivered"):
        client.post(
            f"/api/v1/logistics/shipments/{shipment['id']}/transition",
            json={"status": status, "note": f"Workflow {status} (synthetic)"},
            expect=(200, 201, 409, 422),
        )
    step(
        "8.shipment",
        {
            "id": shipment["id"],
            "number": shipment.get("shipment_number"),
            "carrier_reference": registration.get("carrier_reference"),
            "tracking_number": registration.get("tracking_number"),
        },
    )

    tracking = client.post(
        f"/api/v1/logistics/shipments/{shipment['id']}/sync-tracking",
        expect=(200, 201, 409, 422),
    )
    final_shipment = client.get(f"/api/v1/logistics/shipments/{shipment['id']}")
    step(
        "9.tracking",
        {
            "events": tracking.get("events"),
            "status": final_shipment.get("status"),
            "tracking_events": len(final_shipment.get("tracking_events") or []),
        },
    )

    report = client.post(
        "/api/v1/reporting/reports",
        json={"kind": "procurement_performance", "export_format": "json"},
    )
    download = client.http.get(f"/api/v1/reporting/reports/executions/{report['id']}/download")
    overview = client.get("/api/v1/reporting/overview")
    step(
        "10.management_report",
        {
            "execution_id": report.get("id"),
            "status": report.get("status"),
            "size_bytes": report.get("size_bytes"),
            "download_status": download.status_code,
            "dashboard_keys": sorted(overview.keys()),
        },
    )
    return {
        "order_id": order["id"],
        "request_id": request["id"],
        "shipment_id": shipment["id"],
        "report_execution_id": report.get("id"),
        "steps": steps,
    }


def _money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def verify(client: Client, workflow: dict[str, Any], connections: dict[str, Any]) -> dict[str, Any]:
    """Verify counts, financial totals, state transitions and cross-module relationships."""
    checks: dict[str, Any] = {}

    def check(name: str, ok: bool, detail: Any) -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}

    prefix = "DEMO-SUP-"
    suppliers = [
        row
        for row in _all_items(client, "/api/v1/suppliers")
        if row["external_id"].startswith(prefix)
    ]
    products = [
        row for row in _all_items(client, "/api/v1/products") if row["sku"].startswith("DEMO-PRD-")
    ]
    mappings = [
        row
        for row in _all_items(client, "/api/v1/supplier-products")
        if row["supplier_sku"].startswith("DEMO-SKU-")
    ]
    prices = _all_items(client, "/api/v1/prices")
    check(
        "dataset_counts",
        len(suppliers) == 5 and len(products) == 50 and len(mappings) == 100,
        {
            "suppliers": len(suppliers),
            "products": len(products),
            "supplier_products": len(mappings),
            "prices_total": len(prices),
        },
    )

    requests = list(_demo_requests(client).values())
    check(
        "purchase_requests",
        len(requests) >= 15,
        {"total": len(requests), "submitted": sum(row["status"] != "draft" for row in requests)},
    )

    orders = list(_demo_orders(client).values())
    statuses: dict[str, int] = {}
    for row in orders:
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
    check("purchase_orders", len(orders) >= 20, {"total": len(orders), "statuses": statuses})
    currencies = sorted({row["currency_code"] for row in orders})
    check("multi_currency", {"USD", "HKD", "CNY"}.issubset(set(currencies)), currencies)
    periods = sorted({row["order_date"][:7] for row in orders})
    check(
        "reporting_periods",
        any(month.startswith("2025") for month in periods)
        and any(month.startswith("2026") for month in periods),
        periods,
    )

    totals_ok = 0
    for row in orders:
        detail = client.get(f"/api/v1/procurement/purchase-orders/{row['id']}")
        computed = sum(
            (
                _money(line["quantity"])
                * _money(line["unit_price"])
                * (Decimal("1") - _money(line["discount_percent"]) / Decimal("100"))
            ).quantize(Decimal("0.0001"))
            for line in detail["lines"]
        )
        expected = (
            _money(detail["subtotal"])
            - _money(detail["discount_total"])
            + _money(detail["charges_total"])
        )
        if computed == _money(detail["subtotal"]) and expected == _money(detail["total_amount"]):
            totals_ok += 1
    check(
        "financial_totals",
        totals_ok == len(orders),
        {"checked": len(orders), "consistent": totals_ok},
    )

    shipments = [
        row
        for row in _all_items(client, "/api/v1/logistics/shipments")
        if (row.get("external_reference") or "").startswith(MARKER)
    ]
    shipment_states: dict[str, int] = {}
    for row in shipments:
        shipment_states[row["status"]] = shipment_states.get(row["status"], 0) + 1
    tracked = 0
    for row in shipments:
        detail = client.get(f"/api/v1/logistics/shipments/{row['id']}")
        if detail.get("tracking_events"):
            tracked += 1
    check(
        "shipments",
        len(shipments) >= 10,
        {"total": len(shipments), "statuses": shipment_states, "with_tracking_events": tracked},
    )

    documents = [
        row
        for row in _all_items(client, "/api/v1/documents")
        if row["filename"].startswith("demo-reference-doc-")
    ]
    check("documents", len(documents) == 15, {"total": len(documents)})

    notifications = _all_items(client, "/api/v1/notifications")
    titles = {entry[2] for entry in NOTIFICATIONS}
    inbox = [row for row in notifications if row.get("title") in titles]
    check("notifications", len(inbox) >= 3, {"inbox_total": len(notifications), "demo": len(inbox)})

    procurement_discrepancies = _all_items(client, "/api/v1/procurement/discrepancies")
    logistics_discrepancies = _all_items(client, "/api/v1/logistics/discrepancies")
    check(
        "discrepancies",
        bool(procurement_discrepancies) and bool(logistics_discrepancies),
        {"procurement": len(procurement_discrepancies), "logistics": len(logistics_discrepancies)},
    )

    executions = client.get("/api/v1/integrations/executions", limit=25).get("items", [])
    check(
        "integration_failures",
        any(row["outcome"] == "failed" for row in executions),
        {"failed_executions": sum(row["outcome"] == "failed" for row in executions)},
    )

    order = client.get(f"/api/v1/procurement/purchase-orders/{workflow['order_id']}")
    from backend.app.models import PurchaseOrder as _Order

    with Session(get_engine()) as db:
        linked_request = db.scalar(
            select(_Order.purchase_request_id).where(
                _Order.id == uuid.UUID(str(workflow["order_id"]))
            )
        )
    confirmations = client.get(
        f"/api/v1/procurement/purchase-orders/{workflow['order_id']}/confirmations"
    )
    erp_history = client.get(
        f"/api/v1/procurement/purchase-orders/{workflow['order_id']}/erp-history"
    )
    reconciliations = client.get("/api/v1/procurement/reconciliations").get("items", [])
    matched = [row for row in reconciliations if row.get("order_id") == workflow["order_id"]]
    shipment = client.get(f"/api/v1/logistics/shipments/{workflow['shipment_id']}")
    erp_records = erp_history.get("items") or erp_history.get("records") or []
    chain = {
        "order_status": order["status"],
        "purchase_request_linked": linked_request is not None,
        "approved_at": bool(order.get("approved_at")),
        "erp_synced_at": bool(order.get("erp_synced_at")),
        "confirmations": len(confirmations.get("items", [])),
        "erp_records": len(erp_records),
        "reconciliations": len(matched),
        "shipment_status": shipment["status"],
        "shipment_number": shipment.get("shipment_number"),
        "tracking_events": len(shipment.get("tracking_events") or []),
    }
    check(
        "workflow_chain",
        order["status"] == "confirmed"
        and chain["purchase_request_linked"]
        and chain["approved_at"]
        and chain["erp_synced_at"]
        and chain["confirmations"] >= 1
        and chain["reconciliations"] >= 1
        and chain["shipment_status"] == "delivered"
        and chain["tracking_events"] >= 1,
        chain,
    )
    return {"checks": checks, "ok": all(entry["ok"] for entry in checks.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="https://web:8443")
    parser.add_argument("--output", default="-")
    parser.add_argument("--skip-workflow", action="store_true")
    args = parser.parse_args()
    admin_password = os.environ.get("TRADEFLOW_REFERENCE_ADMIN_PASSWORD", "")
    demo_password = os.environ.get("TRADEFLOW_DEMO_USERS_PASSWORD", "")
    if not admin_password or not demo_password:
        raise SystemExit(
            "TRADEFLOW_REFERENCE_ADMIN_PASSWORD and TRADEFLOW_DEMO_USERS_PASSWORD are required"
        )
    client = Client(args.base, ORG_KEY)
    client.login(ADMIN_EMAIL, admin_password)
    supplier_scenario("ok")
    erp_scenario("ok")
    started = time.monotonic()
    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "organization": ORG_KEY,
        "marker": MARKER,
        "steps": {},
    }
    result["steps"]["currencies"] = ensure_currencies(client)
    result["steps"]["catalog"] = ensure_catalog(client)
    index = catalog_index(client)
    connections = ensure_connectors(client)
    result["steps"]["connectors"] = connections
    result["steps"]["approval_policies"] = ensure_approval_policies()
    result["steps"]["users"] = ensure_users(client, demo_password)
    result["steps"]["exchange_rates"] = ensure_exchange_rates(client)
    result["steps"]["requests"] = ensure_requests(client, index)
    result["steps"]["orders"] = ensure_orders(
        client, index, connections, approver_password=demo_password
    )
    result["steps"]["shipments"] = ensure_shipments(
        client, result["steps"]["orders"]["orders"], connections
    )
    result["steps"]["documents"] = ensure_documents(client, index)
    result["steps"]["notifications"] = ensure_notifications(client)
    result["steps"]["integration_failure"] = record_integration_failure(client)
    workflow = (
        {"order_id": "", "shipment_id": "", "steps": []}
        if args.skip_workflow
        else run_workflow(client, index, connections, approver_password=demo_password)
    )
    result["workflow"] = workflow
    result["verification"] = verify(client, workflow, connections)
    result["duration_seconds"] = round(time.monotonic() - started, 1)
    payload = json.dumps(result, indent=2, sort_keys=True, default=str) + "\n"
    if args.output == "-":
        print(payload)
    else:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(payload)
        print(
            json.dumps(
                {
                    "ok": result["verification"]["ok"],
                    "checks": {
                        name: entry["ok"]
                        for name, entry in result["verification"]["checks"].items()
                    },
                    "output": args.output,
                }
            )
        )
    return 0 if result["verification"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
