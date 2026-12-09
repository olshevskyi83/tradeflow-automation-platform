"""Phase 10 tests: server-side lookups for scalable entity pickers."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.models import Product, Supplier, SupplierProduct
from backend.tests.conftest import login


def _seed_mappings(db: Session, organization_id: uuid.UUID, count: int) -> list[SupplierProduct]:
    supplier = Supplier(
        organization_id=organization_id,
        name="Picker Supplier",
        external_id=f"PICK-{uuid.uuid4().hex[:6]}",
        country="SG",
        currency_code="USD",
        active=True,
    )
    db.add(supplier)
    db.flush()
    mappings = []
    for index in range(count):
        product = Product(
            organization_id=organization_id,
            sku=f"P10-{index:04d}",
            description=f"Picker product {index:04d}",
            unit="EA",
            active=True,
        )
        db.add(product)
        db.flush()
        mapping = SupplierProduct(
            organization_id=organization_id,
            supplier_id=supplier.id,
            product_id=product.id,
            supplier_sku=f"{supplier.external_id}-SKU-{index:04d}",
            active=True,
        )
        db.add(mapping)
        mappings.append(mapping)
    db.commit()
    return mappings


def test_supplier_product_lookup_paginates_beyond_one_page(client: TestClient, db: Session) -> None:
    login(client, db)
    org = db.info["org1"].id
    mappings = _seed_mappings(db, org, 30)
    first = client.get("/api/v1/procurement/lookups/supplier-products?limit=25&offset=0").json()
    assert first["total"] >= 30
    assert len(first["items"]) == 25
    second = client.get("/api/v1/procurement/lookups/supplier-products?limit=25&offset=25").json()
    assert second["items"], "records beyond the first page must remain reachable"
    first_ids = {item["id"] for item in first["items"]}
    second_ids = {item["id"] for item in second["items"]}
    assert not first_ids & second_ids
    assert {str(mapping.id) for mapping in mappings} & (first_ids | second_ids)


def test_supplier_product_lookup_searches_server_side(client: TestClient, db: Session) -> None:
    login(client, db)
    org = db.info["org1"].id
    _seed_mappings(db, org, 5)
    response = client.get(
        "/api/v1/procurement/lookups/supplier-products?limit=25&search=P10-0003"
    ).json()
    assert response["total"] == 1
    item = response["items"][0]
    assert item["product_sku"] == "P10-0003"
    assert item["supplier_sku"].endswith("SKU-0003")
    assert item["supplier_name"] == "Picker Supplier"


def test_lookup_requires_authentication(client: TestClient, db: Session) -> None:
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    assert client.get("/api/v1/procurement/lookups/supplier-products").status_code == 401


def test_supplier_product_lookup_is_tenant_scoped(client: TestClient, db: Session) -> None:
    org1 = db.info["org1"].id
    _seed_mappings(db, org1, 3)
    login(client, db, no=2)
    response = client.get("/api/v1/procurement/lookups/supplier-products?limit=25").json()
    assert response["total"] == 0
    assert response["items"] == []
