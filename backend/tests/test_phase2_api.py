"""Behavioral authentication, RBAC, tenant, catalog, and audit tests."""

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import AuditEvent
from backend.app.security.auth import utc_now
from backend.tests.conftest import PASSWORD, login


def test_login_logout_and_session_revocation(client: TestClient, db: Session) -> None:
    assert client.get("/api/v1/auth/me").status_code == 401
    login(client, db)
    assert client.get("/api/v1/auth/me").json()["email"] == "admin1@example.invalid"
    assert "supplier.read" in client.get("/api/v1/auth/me").json()["permissions"]
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_bad_password_and_unknown_user_are_rejected(client: TestClient, db: Session) -> None:
    org = db.info["org1"].legal_id
    for email, password in (
        ("admin1@example.invalid", "incorrect"),
        ("nobody@example.invalid", PASSWORD),
    ):
        response = client.post(
            "/api/v1/auth/login",
            json={
                "organization": org,
                "email": email,
                "password": password,
            },
        )
        assert response.status_code == 401
    assert db.info["user1"].failed_logins == 1


def test_csrf_required_for_mutation(client: TestClient, db: Session) -> None:
    login(client, db)
    del client.headers["X-CSRF-Token"]
    assert (
        client.post(
            "/api/v1/products", json={"sku": "X", "description": "x", "unit": "pcs"}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/products").status_code == 200


def test_supplier_product_price_and_audit_are_transactional(
    client: TestClient, db: Session
) -> None:
    login(client, db)
    supplier = client.post(
        "/api/v1/suppliers",
        json={
            "name": "Fictional Vendor",
            "external_id": "V-001",
            "country": "HK",
            "currency_code": "HKD",
        },
    )
    assert supplier.status_code == 201, supplier.text
    product = client.post(
        "/api/v1/products",
        json={"sku": "P-001", "description": "Fictional item", "unit": "pcs", "hs_code": "123456"},
    )
    assert product.status_code == 201, product.text
    mapping = client.post(
        "/api/v1/supplier-products",
        json={
            "supplier_id": supplier.json()["id"],
            "product_id": product.json()["id"],
            "supplier_sku": "SUP-001",
        },
    )
    assert mapping.status_code == 201, mapping.text
    price = client.post(
        "/api/v1/prices",
        json={
            "supplier_product_id": mapping.json()["id"],
            "amount": "12.3456",
            "currency_code": "HKD",
            "minimum_order_quantity": "2.500",
            "lead_days": 14,
            "valid_from": "2026-01-01",
        },
    )
    assert price.status_code == 201, price.text
    assert price.json()["amount"] == "12.3456"
    actions = [
        x.action
        for x in db.scalars(
            select(AuditEvent).where(AuditEvent.organization_id == db.info["org1"].id)
        )
    ]
    assert {
        "supplier.created",
        "product.created",
        "supplier_product.created",
        "price.created",
    } <= set(actions)


def test_duplicate_supplier_rolls_back_audit(client: TestClient, db: Session) -> None:
    login(client, db)
    payload = {"name": "Vendor", "external_id": "DUP", "country": "CN", "currency_code": "CNY"}
    assert client.post("/api/v1/suppliers", json=payload).status_code == 201
    before = len(db.scalars(select(AuditEvent)).all())
    response = client.post("/api/v1/suppliers", json=payload)
    assert response.status_code == 409
    db.rollback()
    assert len(db.scalars(select(AuditEvent)).all()) == before


def test_catalog_search_and_sort_for_administration(client: TestClient, db: Session) -> None:
    login(client, db)
    for name, country, sku, description in (
        ("Zulu Supplier", "US", "Z-01", "Blue fastener"),
        ("Alpha Supplier", "CN", "A-01", "Amber fastener"),
    ):
        assert (
            client.post(
                "/api/v1/suppliers",
                json={"name": name, "external_id": sku, "country": country, "currency_code": "USD"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/products", json={"sku": sku, "description": description, "unit": "EA"}
            ).status_code
            == 201
        )
    suppliers = client.get("/api/v1/suppliers?sort=country").json()["items"]
    assert [item["country"] for item in suppliers] == ["CN", "US"]
    products = client.get("/api/v1/products?search=fastener&sort=description").json()["items"]
    assert [item["description"] for item in products] == ["Amber fastener", "Blue fastener"]
    assert client.get("/api/v1/products?sort=unsupported").status_code == 422


def test_cross_organization_reads_and_relationships_fail(client: TestClient, db: Session) -> None:
    login(client, db, 2)
    foreign_supplier = client.post(
        "/api/v1/suppliers",
        json={
            "name": "Other Vendor",
            "external_id": "OTHER",
            "country": "CN",
            "currency_code": "CNY",
        },
    ).json()["id"]
    foreign_product = client.post(
        "/api/v1/products", json={"sku": "OTHER-P", "description": "Other item", "unit": "pcs"}
    ).json()["id"]
    login(client, db, 1)
    assert client.get(f"/api/v1/suppliers/{foreign_supplier}").status_code == 404
    assert client.get(f"/api/v1/products/{foreign_product}").status_code == 404
    assert (
        client.put(
            f"/api/v1/suppliers/{foreign_supplier}",
            json={
                "name": "Changed",
                "external_id": "OTHER",
                "country": "CN",
                "currency_code": "CNY",
            },
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/suppliers/{foreign_supplier}").status_code == 404
    assert (
        client.post(
            "/api/v1/supplier-products",
            json={
                "supplier_id": foreign_supplier,
                "product_id": foreign_product,
                "supplier_sku": "CROSS",
            },
        ).status_code
        == 404
    )


def test_last_administrator_and_role_restrictions(client: TestClient, db: Session) -> None:
    login(client, db)
    admin_id = str(db.info["user1"].id)
    assert client.patch(f"/api/v1/users/{admin_id}", json={"active": False}).status_code == 409
    assert client.put(f"/api/v1/users/{admin_id}/roles", json={"role_ids": []}).status_code == 409
    roles = client.get("/api/v1/roles").json()
    assert len(roles) == 6
    administrator_role_id = next(r["id"] for r in roles if r["name"] == "Administrator")
    assert (
        client.put(
            f"/api/v1/roles/{administrator_role_id}/permissions",
            json={"permission_codes": []},
        ).status_code
        == 409
    )


def test_non_admin_has_default_deny(client: TestClient, db: Session) -> None:
    login(client, db)
    user = client.post(
        "/api/v1/users",
        json={"email": "viewer@example.invalid", "display_name": "Viewer", "password": PASSWORD},
    )
    assert user.status_code == 201, user.text
    roles = client.get("/api/v1/roles").json()
    viewer_id = next(r["id"] for r in roles if r["name"] == "Management Viewer")
    assert (
        client.put(
            f"/api/v1/users/{user.json()['id']}/roles", json={"role_ids": [viewer_id]}
        ).status_code
        == 200
    )
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "organization": db.info["org1"].legal_id,
                "email": "viewer@example.invalid",
                "password": PASSWORD,
            },
        ).status_code
        == 200
    )
    client.headers["X-CSRF-Token"] = client.cookies["tradeflow_csrf"]
    assert client.get("/api/v1/products").status_code == 200
    assert (
        client.post(
            "/api/v1/products", json={"sku": "x", "description": "x", "unit": "pcs"}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/audit-events").status_code == 403
    assert client.get("/api/v1/users").status_code == 403


def test_password_change_revokes_session(client: TestClient, db: Session) -> None:
    login(client, db)
    response = client.post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "EvenStronger!Password456"},
    )
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "organization": db.info["org1"].legal_id,
                "email": "admin1@example.invalid",
                "password": "EvenStronger!Password456",
            },
        ).status_code
        == 200
    )


def test_validation_and_sql_injection_resistance(client: TestClient, db: Session) -> None:
    login(client, db)
    assert (
        client.post(
            "/api/v1/products",
            json={"sku": "x", "description": "x", "unit": "pcs", "hs_code": "invalid"},
        ).status_code
        == 422
    )
    assert client.get("/api/v1/suppliers", params={"search": "' OR 1=1 --"}).json()["items"] == []
    assert client.get(f"/api/v1/products/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/v1/products", params={"limit": 1000}).status_code == 422


def test_failed_login_lockout_and_disabled_account(client: TestClient, db: Session) -> None:
    payload = {
        "organization": db.info["org1"].legal_id,
        "email": "admin1@example.invalid",
        "password": "wrong",
    }
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json=payload).status_code == 401
    payload["password"] = PASSWORD
    assert client.post("/api/v1/auth/login", json=payload).status_code == 401
    assert db.info["user1"].locked_until is not None
    db.info["user1"].locked_until = utc_now() - timedelta(seconds=1)
    db.commit()
    assert client.post("/api/v1/auth/login", json=payload).status_code == 200
    db.info["user1"].active = False
    db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/login", json=payload).status_code == 401


def test_expired_session_and_origin_restriction(client: TestClient, db: Session) -> None:
    from backend.app.models import AuthenticationSession

    login(client, db)
    session = db.scalars(
        select(AuthenticationSession).where(AuthenticationSession.user_id == db.info["user1"].id)
    ).first()
    assert session is not None
    session.expires_at = utc_now() - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "https://evil.invalid"},
        json={
            "organization": db.info["org1"].legal_id,
            "email": "admin1@example.invalid",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 403


def test_user_admin_password_reset_and_org_scope(client: TestClient, db: Session) -> None:
    login(client, db)
    created = client.post(
        "/api/v1/users",
        json={"email": "staff@example.invalid", "display_name": "Staff", "password": PASSWORD},
    )
    assert created.status_code == 201
    user_id = created.json()["id"]
    assert "password_hash" not in created.text
    assert "tradeflow_session" not in created.text
    assert client.get(f"/api/v1/users/{user_id}").status_code == 200
    assert len(client.get("/api/v1/users", params={"search": "staff"}).json()["items"]) == 1
    updated = client.patch(f"/api/v1/users/{user_id}", json={"display_name": "Updated"})
    assert updated.json()["display_name"] == "Updated"
    assert (
        client.post(
            f"/api/v1/users/{user_id}/password-reset",
            json={"password": "Another!Password456"},
        ).status_code
        == 200
    )
    disabled = client.patch(f"/api/v1/users/{user_id}", json={"active": False})
    assert disabled.json()["active"] is False
    assert client.get(f"/api/v1/users/{db.info['user2'].id}").status_code == 404


def test_currency_rate_and_audit_filters(client: TestClient, db: Session) -> None:
    login(client, db)
    assert {row["code"] for row in client.get("/api/v1/currencies").json()} == {"USD", "HKD", "CNY"}
    assert (
        client.put(
            "/api/v1/currencies/USD",
            json={"code": "USD", "name": "US Dollar", "minor_units": 2, "active": True},
        ).status_code
        == 200
    )
    payload = {
        "base_code": "USD",
        "quote_code": "HKD",
        "rate": "7.8000000000",
        "effective_date": "2026-01-01",
        "source": "SYNTHETIC_TEST",
    }
    assert client.post("/api/v1/exchange-rates", json=payload).status_code == 201
    assert client.post("/api/v1/exchange-rates", json=payload).status_code == 409
    db.rollback()
    rates = client.get("/api/v1/exchange-rates", params={"base_code": "USD"}).json()["items"]
    assert rates[0]["rate"] == "7.8000000000"
    events_response = client.get("/api/v1/audit-events", params={"action": "exchange_rate.created"})
    events = events_response.json()["items"]
    assert len(events) == 1


def test_catalog_update_and_deactivation_paths(client: TestClient, db: Session) -> None:
    login(client, db)
    supplier_data = {
        "name": "Synthetic Vendor",
        "external_id": "CRUD-1",
        "country": "HK",
        "currency_code": "HKD",
    }
    supplier = client.post("/api/v1/suppliers", json=supplier_data)
    assert supplier.status_code == 201
    supplier_id = supplier.json()["id"]
    contact = client.post(
        f"/api/v1/suppliers/{supplier_id}/contacts",
        json={"name": "Test Contact", "email": "contact@example.invalid"},
    )
    assert contact.status_code == 201
    contact_id = contact.json()["id"]
    assert len(client.get(f"/api/v1/suppliers/{supplier_id}/contacts").json()["items"]) == 1
    assert (
        client.put(
            f"/api/v1/contacts/{contact_id}",
            json={"name": "Updated Contact", "email": "contact@example.invalid"},
        ).json()["name"]
        == "Updated Contact"
    )
    product = client.post(
        "/api/v1/products", json={"sku": "CRUD-P", "description": "First", "unit": "pcs"}
    )
    assert product.status_code == 201
    product_id = product.json()["id"]
    assert (
        client.put(
            f"/api/v1/products/{product_id}",
            json={"sku": "CRUD-P", "description": "Second", "unit": "pcs"},
        ).json()["description"]
        == "Second"
    )
    mapping = client.post(
        "/api/v1/supplier-products",
        json={"supplier_id": supplier_id, "product_id": product_id, "supplier_sku": "CRUD-SP"},
    )
    assert mapping.status_code == 201
    mapping_id = mapping.json()["id"]
    assert (
        client.put(
            f"/api/v1/supplier-products/{mapping_id}",
            json={
                "supplier_id": supplier_id,
                "product_id": product_id,
                "supplier_sku": "CRUD-SP-2",
            },
        ).json()["supplier_sku"]
        == "CRUD-SP-2"
    )
    price = client.post(
        "/api/v1/prices",
        json={
            "supplier_product_id": mapping_id,
            "amount": "10.2500",
            "currency_code": "HKD",
            "minimum_order_quantity": "1.000",
            "lead_days": 10,
            "valid_from": "2026-01-01",
        },
    )
    assert price.status_code == 201
    price_id = price.json()["id"]
    assert (
        client.put(
            f"/api/v1/prices/{price_id}",
            json={
                "supplier_product_id": mapping_id,
                "amount": "11.2500",
                "currency_code": "HKD",
                "minimum_order_quantity": "1.000",
                "lead_days": 10,
                "valid_from": "2026-01-01",
            },
        ).json()["amount"]
        == "11.2500"
    )
    assert client.delete(f"/api/v1/contacts/{contact_id}").status_code == 200
    assert client.delete(f"/api/v1/supplier-products/{mapping_id}").status_code == 200
    assert client.delete(f"/api/v1/products/{product_id}").status_code == 200
    assert client.delete(f"/api/v1/suppliers/{supplier_id}").status_code == 200
    assert client.get(f"/api/v1/products/{product_id}").json()["active"] is False
