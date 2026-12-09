"""Explicit administration commands. No default administrator credentials."""

import argparse
import getpass
import secrets
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_engine
from backend.app.models import (
    Currency,
    ExchangeRate,
    Organization,
    Product,
    ProductPrice,
    Role,
    Supplier,
    SupplierProduct,
    User,
)
from backend.app.security.auth import hash_password
from backend.app.security.permissions import ROLE_POLICY, ensure_catalog
from backend.app.services.audit import record

NAMESPACE = uuid.UUID("3f5b27ea-7909-4bf8-ac38-e1c93d098b8b")


def stable(name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, name)


def bootstrap(org_key: str, org_name: str, email: str) -> None:
    import os

    encoded_password = os.environ.get("TRADEFLOW_BOOTSTRAP_PASSWORD")
    if encoded_password:
        if get_settings().environment == "production" and (
            os.environ.get("TRADEFLOW_BOOTSTRAP_ALLOW_PRODUCTION") != "true"
        ):
            raise RuntimeError(
                "production bootstrap requires TRADEFLOW_BOOTSTRAP_ALLOW_PRODUCTION=true"
            )
        if len(encoded_password) < 16:
            raise RuntimeError("TRADEFLOW_BOOTSTRAP_PASSWORD must be at least 16 characters")
        password = encoded_password
    else:
        password = getpass.getpass("Initial administrator password: ")
    encoded = hash_password(password)
    with Session(get_engine()) as db, db.begin():
        org = db.scalar(select(Organization).where(Organization.legal_id == org_key))
        if org is None:
            org = Organization(name=org_name, legal_id=org_key)
            db.add(org)
            db.flush()
        elif org.name != org_name:
            raise RuntimeError("organization key already exists with another name")
        ensure_catalog(db, org.id)
        existing = db.scalar(
            select(User).where(User.organization_id == org.id, User.email == email.lower())
        )
        if existing:
            raise RuntimeError("administrator already exists; no password was changed")
        role = db.scalar(
            select(Role).where(Role.organization_id == org.id, Role.name == "Administrator")
        )
        assert role is not None
        user = User(
            organization_id=org.id,
            email=email.lower(),
            display_name="Initial Administrator",
            password_hash=encoded,
            active=True,
        )
        user.roles = [role]
        db.add(user)
        db.flush()
        record(
            db,
            organization_id=org.id,
            actor_id=None,
            action="admin.bootstrap",
            entity_type="user",
            entity_id=user.id,
            correlation_id="management-bootstrap",
        )
    print(f"Provisioned administrator {email.lower()} in {org_key}")


def seed() -> None:
    settings = get_settings()
    if settings.environment == "production" or not settings.seed_enabled:
        raise RuntimeError("synthetic seed requires non-production and TRADEFLOW_SEED_ENABLED=true")
    with Session(get_engine()) as db, db.begin():
        for code, name, digits in (
            ("USD", "US Dollar", 2),
            ("HKD", "Hong Kong Dollar", 2),
            ("CNY", "Chinese Yuan", 2),
        ):
            if not db.get(Currency, code):
                db.add(Currency(code=code, name=name, minor_units=digits))
        db.flush()
        for org_no in (1, 2):
            key = f"SYNTHETIC-{org_no:02d}"
            if db.scalar(select(Organization).where(Organization.legal_id == key)):
                raise RuntimeError(
                    f"synthetic organization {key} already exists; seed never overwrites"
                )
            org = Organization(
                id=stable(key), name=f"Fictional Example Organization {org_no}", legal_id=key
            )
            db.add(org)
            db.flush()
            ensure_catalog(db, org.id)
            roles = {
                r.name: r for r in db.scalars(select(Role).where(Role.organization_id == org.id))
            }
            for n in range(6):
                role_name = list(ROLE_POLICY)[n]
                user = User(
                    id=stable(f"{key}-user-{n}"),
                    organization_id=org.id,
                    email=f"example{n}@synthetic-{org_no}.invalid",
                    display_name=f"Synthetic Person {org_no}-{n}",
                    password_hash=hash_password("Aa1!" + secrets.token_urlsafe(32)),
                )
                user.roles = [roles[role_name]]
                db.add(user)
            suppliers = []
            for n in range(12):
                supplier = Supplier(
                    id=stable(f"{key}-supplier-{n}"),
                    organization_id=org.id,
                    name=f"Fictional Supplier {org_no}-{n:02d}",
                    external_id=f"DEMO-{org_no}-{n:02d}",
                    country="HK" if n % 2 else "CN",
                    currency_code="HKD" if n % 2 else "CNY",
                )
                db.add(supplier)
                suppliers.append(supplier)
            products = []
            for n in range(90):
                product = Product(
                    id=stable(f"{key}-product-{n}"),
                    organization_id=org.id,
                    sku=f"DEMO-{org_no}-{n:04d}",
                    description=f"Fictional component {n:04d}",
                    unit="pcs",
                )
                db.add(product)
                products.append(product)
            db.flush()
            for n in range(150):
                supplier = suppliers[n % 12]
                product = products[n % 90]
                mapping = SupplierProduct(
                    id=stable(f"{key}-mapping-{n}"),
                    organization_id=org.id,
                    supplier_id=supplier.id,
                    product_id=product.id,
                    supplier_sku=f"FIC-{org_no}-{n:04d}",
                )
                db.add(mapping)
                db.flush()
                db.add(
                    ProductPrice(
                        organization_id=org.id,
                        supplier_product_id=mapping.id,
                        amount=Decimal("10.0000") + Decimal(n) / 10,
                        currency_code=supplier.currency_code,
                        minimum_order_quantity=Decimal("1.000"),
                        lead_days=7 + n % 15,
                        valid_from=date(2026, 1, 1),
                    )
                )
        for base, quote, rate in (("USD", "HKD", "7.8000000000"), ("USD", "CNY", "7.1000000000")):
            db.add(
                ExchangeRate(
                    base_code=base,
                    quote_code=quote,
                    rate=Decimal(rate),
                    effective_date=date(2026, 1, 1),
                    source="SYNTHETIC_FIXTURE",
                )
            )
    print(
        "Seeded 2 synthetic organizations, 12 users, 24 suppliers, 180 products, "
        "300 mappings, 300 prices, 3 currencies, 2 synthetic rates"
    )
    print(
        "Seed users have random unrecoverable passwords; "
        "bootstrap separate test administrators explicitly"
    )


def sync_rbac() -> None:
    """Add newly introduced permissions to existing organization roles without removal."""
    with Session(get_engine()) as db, db.begin():
        organizations = db.scalars(select(Organization)).all()
        for organization in organizations:
            ensure_catalog(db, organization.id)
    print(f"Synchronized RBAC catalog for {len(organizations)} organizations")


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    boot = commands.add_parser("bootstrap")
    boot.add_argument("--organization-key", required=True)
    boot.add_argument("--organization-name", required=True)
    boot.add_argument("--email", required=True)
    commands.add_parser("seed")
    commands.add_parser("sync-rbac")
    args = parser.parse_args()
    if args.command == "bootstrap":
        bootstrap(args.organization_key, args.organization_name, args.email)
    elif args.command == "sync-rbac":
        sync_rbac()
    else:
        seed()


if __name__ == "__main__":
    main()
