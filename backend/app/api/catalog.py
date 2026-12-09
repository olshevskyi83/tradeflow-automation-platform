"""Organization-scoped supplier and product administration."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.api.common import Page, scoped
from backend.app.core.database import get_db
from backend.app.models import (
    Currency,
    Product,
    ProductPrice,
    Supplier,
    SupplierContact,
    SupplierProduct,
    User,
)
from backend.app.security.auth import require
from backend.app.services.audit import record

router = APIRouter(prefix="/api/v1", tags=["catalog"])


class SupplierData(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    external_id: str = Field(min_length=1, max_length=100)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    active: bool = True


class ContactData(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)
    active: bool = True


class ProductData(BaseModel):
    sku: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=500)
    unit: str = Field(min_length=1, max_length=20)
    hs_code: str | None = Field(default=None, pattern=r"^\d{6}(\d{2})?(\d{2})?$", max_length=10)
    active: bool = True


class MappingData(BaseModel):
    supplier_id: uuid.UUID
    product_id: uuid.UUID
    supplier_sku: str = Field(min_length=1, max_length=100)
    active: bool = True


class PriceData(BaseModel):
    supplier_product_id: uuid.UUID
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    minimum_order_quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=3)
    lead_days: int = Field(ge=0, le=3650)
    valid_from: date
    valid_to: date | None = None

    @model_validator(mode="after")
    def valid_interval(self) -> "PriceData":
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to precedes valid_from")
        return self


def as_dict(obj: object, fields: tuple[str, ...]) -> dict:
    return {field: getattr(obj, field) for field in fields}


SUPPLIER_FIELDS = (
    "id",
    "organization_id",
    "name",
    "external_id",
    "country",
    "currency_code",
    "active",
)
CONTACT_FIELDS = ("id", "organization_id", "supplier_id", "name", "email", "active")
PRODUCT_FIELDS = ("id", "organization_id", "sku", "description", "unit", "hs_code", "active")
MAPPING_FIELDS = ("id", "organization_id", "supplier_id", "product_id", "supplier_sku", "active")
PRICE_FIELDS = (
    "id",
    "organization_id",
    "supplier_product_id",
    "amount",
    "currency_code",
    "minimum_order_quantity",
    "lead_days",
    "valid_from",
    "valid_to",
)


def currency_exists(db: Session, code: str) -> None:
    if not db.get(Currency, code):
        raise HTTPException(status_code=422, detail="unsupported currency")


def audit_change(db: Session, request: Request, actor: User, action: str, obj: object) -> None:
    record(
        db,
        organization_id=actor.organization_id,
        actor_id=actor.id,
        action=action,
        entity_type=type(obj).__name__.lower(),
        entity_id=obj.id,
        correlation_id=request.state.correlation_id,
    )


@router.get("/suppliers")
def suppliers(
    actor: Annotated[User, Depends(require("supplier.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    search: str = "",
    active: bool | None = None,
    sort: Literal["name", "country", "external_id"] = "name",
) -> dict:
    stmt = select(Supplier).where(Supplier.organization_id == actor.organization_id)
    if search:
        stmt = stmt.where(Supplier.name.ilike(f"%{search[:100]}%"))
    if active is not None:
        stmt = stmt.where(Supplier.active == active)
    sort_column = {
        "name": Supplier.name,
        "country": Supplier.country,
        "external_id": Supplier.external_id,
    }[sort]
    rows = db.scalars(stmt.order_by(sort_column, Supplier.id).offset(page.offset).limit(page.limit))
    return {
        "items": [as_dict(x, SUPPLIER_FIELDS) for x in rows],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/suppliers", status_code=201)
def create_supplier(
    data: SupplierData,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    currency_exists(db, data.currency_code)
    obj = Supplier(organization_id=actor.organization_id, **data.model_dump())
    db.add(obj)
    db.flush()
    audit_change(db, request, actor, "supplier.created", obj)
    db.commit()
    return as_dict(obj, SUPPLIER_FIELDS)


@router.get("/suppliers/{item_id}")
def get_supplier(
    item_id: uuid.UUID,
    actor: Annotated[User, Depends(require("supplier.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    return as_dict(scoped(db, Supplier, actor.organization_id, item_id), SUPPLIER_FIELDS)


@router.put("/suppliers/{item_id}")
def update_supplier(
    item_id: uuid.UUID,
    data: SupplierData,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = scoped(db, Supplier, actor.organization_id, item_id)
    currency_exists(db, data.currency_code)
    for key, value in data.model_dump().items():
        setattr(obj, key, value)
    audit_change(db, request, actor, "supplier.modified", obj)
    db.commit()
    return as_dict(obj, SUPPLIER_FIELDS)


@router.delete("/suppliers/{item_id}")
def deactivate_supplier(
    item_id: uuid.UUID,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    obj = scoped(db, Supplier, actor.organization_id, item_id)
    obj.active = False
    audit_change(db, request, actor, "supplier.deactivated", obj)
    db.commit()
    return {"status": "inactive"}


@router.get("/suppliers/{supplier_id}/contacts")
def contacts(
    supplier_id: uuid.UUID,
    actor: Annotated[User, Depends(require("supplier.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
) -> dict:
    scoped(db, Supplier, actor.organization_id, supplier_id)
    rows = db.scalars(
        select(SupplierContact)
        .where(
            SupplierContact.organization_id == actor.organization_id,
            SupplierContact.supplier_id == supplier_id,
        )
        .order_by(SupplierContact.name, SupplierContact.id)
        .offset(page.offset)
        .limit(page.limit)
    )
    return {
        "items": [as_dict(x, CONTACT_FIELDS) for x in rows],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/suppliers/{supplier_id}/contacts", status_code=201)
def create_contact(
    supplier_id: uuid.UUID,
    data: ContactData,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    scoped(db, Supplier, actor.organization_id, supplier_id)
    obj = SupplierContact(
        organization_id=actor.organization_id, supplier_id=supplier_id, **data.model_dump()
    )
    db.add(obj)
    db.flush()
    audit_change(db, request, actor, "supplier_contact.created", obj)
    db.commit()
    return as_dict(obj, CONTACT_FIELDS)


@router.put("/contacts/{item_id}")
def update_contact(
    item_id: uuid.UUID,
    data: ContactData,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = scoped(db, SupplierContact, actor.organization_id, item_id)
    for key, value in data.model_dump().items():
        setattr(obj, key, value)
    audit_change(db, request, actor, "supplier_contact.modified", obj)
    db.commit()
    return as_dict(obj, CONTACT_FIELDS)


@router.delete("/contacts/{item_id}")
def delete_contact(
    item_id: uuid.UUID,
    request: Request,
    actor: Annotated[User, Depends(require("supplier.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    obj = scoped(db, SupplierContact, actor.organization_id, item_id)
    obj.active = False
    audit_change(db, request, actor, "supplier_contact.deactivated", obj)
    db.commit()
    return {"status": "inactive"}


@router.get("/products")
def products(
    actor: Annotated[User, Depends(require("product.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    search: str = "",
    active: bool | None = None,
    sort: Literal["sku", "description"] = "sku",
) -> dict:
    stmt = select(Product).where(Product.organization_id == actor.organization_id)
    if search:
        term = f"%{search[:100]}%"
        stmt = stmt.where(or_(Product.sku.ilike(term), Product.description.ilike(term)))
    if active is not None:
        stmt = stmt.where(Product.active == active)
    sort_column = {"sku": Product.sku, "description": Product.description}[sort]
    rows = db.scalars(stmt.order_by(sort_column, Product.id).offset(page.offset).limit(page.limit))
    return {
        "items": [as_dict(x, PRODUCT_FIELDS) for x in rows],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/products", status_code=201)
def create_product(
    data: ProductData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = Product(organization_id=actor.organization_id, **data.model_dump())
    db.add(obj)
    db.flush()
    audit_change(db, request, actor, "product.created", obj)
    db.commit()
    return as_dict(obj, PRODUCT_FIELDS)


@router.get("/products/{item_id}")
def get_product(
    item_id: uuid.UUID,
    actor: Annotated[User, Depends(require("product.read"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    return as_dict(scoped(db, Product, actor.organization_id, item_id), PRODUCT_FIELDS)


@router.put("/products/{item_id}")
def update_product(
    item_id: uuid.UUID,
    data: ProductData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = scoped(db, Product, actor.organization_id, item_id)
    for key, value in data.model_dump().items():
        setattr(obj, key, value)
    audit_change(db, request, actor, "product.modified", obj)
    db.commit()
    return as_dict(obj, PRODUCT_FIELDS)


@router.delete("/products/{item_id}")
def deactivate_product(
    item_id: uuid.UUID,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    obj = scoped(db, Product, actor.organization_id, item_id)
    obj.active = False
    audit_change(db, request, actor, "product.deactivated", obj)
    db.commit()
    return {"status": "inactive"}


@router.get("/supplier-products")
def mappings(
    actor: Annotated[User, Depends(require("product.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    supplier_id: uuid.UUID | None = None,
) -> dict:
    stmt = select(SupplierProduct).where(SupplierProduct.organization_id == actor.organization_id)
    if supplier_id:
        stmt = stmt.where(SupplierProduct.supplier_id == supplier_id)
    rows = db.scalars(
        stmt.order_by(SupplierProduct.supplier_sku, SupplierProduct.id)
        .offset(page.offset)
        .limit(page.limit)
    )
    return {
        "items": [as_dict(x, MAPPING_FIELDS) for x in rows],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/supplier-products", status_code=201)
def create_mapping(
    data: MappingData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    scoped(db, Supplier, actor.organization_id, data.supplier_id)
    scoped(db, Product, actor.organization_id, data.product_id)
    obj = SupplierProduct(organization_id=actor.organization_id, **data.model_dump())
    db.add(obj)
    db.flush()
    audit_change(db, request, actor, "supplier_product.created", obj)
    db.commit()
    return as_dict(obj, MAPPING_FIELDS)


@router.put("/supplier-products/{item_id}")
def update_mapping(
    item_id: uuid.UUID,
    data: MappingData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = scoped(db, SupplierProduct, actor.organization_id, item_id)
    scoped(db, Supplier, actor.organization_id, data.supplier_id)
    scoped(db, Product, actor.organization_id, data.product_id)
    for key, value in data.model_dump().items():
        setattr(obj, key, value)
    audit_change(db, request, actor, "supplier_product.modified", obj)
    db.commit()
    return as_dict(obj, MAPPING_FIELDS)


@router.delete("/supplier-products/{item_id}")
def deactivate_mapping(
    item_id: uuid.UUID,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    obj = scoped(db, SupplierProduct, actor.organization_id, item_id)
    obj.active = False
    audit_change(db, request, actor, "supplier_product.deactivated", obj)
    db.commit()
    return {"status": "inactive"}


@router.get("/prices")
def prices(
    actor: Annotated[User, Depends(require("product.read"))],
    db: Annotated[Session, Depends(get_db)],
    page: Annotated[Page, Depends()],
    supplier_product_id: uuid.UUID | None = None,
) -> dict:
    stmt = select(ProductPrice).where(ProductPrice.organization_id == actor.organization_id)
    if supplier_product_id:
        stmt = stmt.where(ProductPrice.supplier_product_id == supplier_product_id)
    rows = db.scalars(
        stmt.order_by(ProductPrice.valid_from.desc(), ProductPrice.id)
        .offset(page.offset)
        .limit(page.limit)
    )
    return {
        "items": [as_dict(x, PRICE_FIELDS) for x in rows],
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/prices", status_code=201)
def create_price(
    data: PriceData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    scoped(db, SupplierProduct, actor.organization_id, data.supplier_product_id)
    currency_exists(db, data.currency_code)
    obj = ProductPrice(organization_id=actor.organization_id, **data.model_dump())
    db.add(obj)
    db.flush()
    audit_change(db, request, actor, "price.created", obj)
    db.commit()
    return as_dict(obj, PRICE_FIELDS)


@router.put("/prices/{item_id}")
def update_price(
    item_id: uuid.UUID,
    data: PriceData,
    request: Request,
    actor: Annotated[User, Depends(require("product.write"))],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    obj = scoped(db, ProductPrice, actor.organization_id, item_id)
    scoped(db, SupplierProduct, actor.organization_id, data.supplier_product_id)
    currency_exists(db, data.currency_code)
    for key, value in data.model_dump().items():
        setattr(obj, key, value)
    audit_change(db, request, actor, "price.modified", obj)
    db.commit()
    return as_dict(obj, PRICE_FIELDS)
