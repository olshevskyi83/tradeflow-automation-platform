"""Deterministic SFTP catalogue files served by the reference SFTP simulator."""

import csv
import io
import os

from simulators.supplier_api.data import build_catalog

SUPPLIER = "SUP-BETA-TEXT"
HEADERS = (
    "supplier_sku",
    "description",
    "unit",
    "unit_price",
    "currency",
    "lead_days",
    "effective_date",
    "minimum_order_quantity",
    "available",
)


def _rows(products: list) -> list[list[str]]:
    return [
        [
            product.supplier_sku,
            product.description,
            product.unit,
            f"{product.unit_price:.4f}",
            product.currency,
            str(product.lead_days),
            product.effective_date.isoformat(),
            f"{product.minimum_order_quantity:.3f}",
            "true" if product.available else "false",
        ]
        for product in products
    ]


def _csv(rows: list[list[str]], headers: tuple[str, ...] = HEADERS) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return buffer.getvalue().encode()


def catalog_csv() -> bytes:
    return _csv(_rows(build_catalog(SUPPLIER)))


def prices_csv() -> bytes:
    products = build_catalog(SUPPLIER)
    rows = []
    for product in products:
        price = (product.unit_price * 105 / 100).quantize(product.unit_price)
        rows.append(
            [
                product.supplier_sku,
                product.description,
                product.unit,
                f"{price:.4f}",
                product.currency,
                str(product.lead_days),
                product.effective_date.isoformat(),
                f"{product.minimum_order_quantity:.3f}",
                "true" if product.available else "false",
            ]
        )
    return _csv(rows)


def lead_times_csv() -> bytes:
    products = build_catalog(SUPPLIER)
    rows = []
    for product in products:
        rows.append(
            [
                product.supplier_sku,
                product.description,
                product.unit,
                f"{product.unit_price:.4f}",
                product.currency,
                str(product.lead_days + 21),
                product.effective_date.isoformat(),
                f"{product.minimum_order_quantity:.3f}",
                "true" if product.available else "false",
            ]
        )
    return _csv(rows)


def new_products_csv() -> bytes:
    rows = [
        [
            f"BT-NEW-{index:03d}",
            f"New textile product {index}",
            "MTR",
            f"{100 + index * 5}.0000",
            "CNY",
            "18",
            "2026-09-01",
            "50.000",
            "true",
        ]
        for index in range(1, 6)
    ]
    return _csv(rows)


def discontinued_csv() -> bytes:
    rows = _rows(build_catalog(SUPPLIER)[:4])
    for row in rows:
        row[-1] = "false"
    return _csv(rows)


def invalid_csv() -> bytes:
    rows = [
        [
            "BT-00001",
            "Woven Fabric item 0001",
            "MTR",
            "12,50",
            "CNY",
            "10",
            "2026-09-01",
            "5",
            "true",
        ],
        [
            "BT-00002",
            "Woven Fabric item 0002",
            "MTR",
            "9.9000",
            "",
            "10",
            "2026-09-01",
            "5",
            "true",
        ],
        [
            "BT-00003",
            "Woven Fabric item 0003",
            "MTR",
            "-4.0000",
            "CNY",
            "-3",
            "2026-09-01",
            "0",
            "true",
        ],
        ["", "", "", "", "", "", "", "", ""],
    ]
    return _csv(rows)


def missing_columns_csv() -> bytes:
    return _csv(
        [["BT-00004", "Woven Fabric item 0004"]],
        headers=("supplier_sku", "description"),
    )


def bad_currency_csv() -> bytes:
    rows = _rows(build_catalog(SUPPLIER)[:5])
    for row in rows:
        row[4] = "XYZ"
    return _csv(rows)


def invalid_price_csv() -> bytes:
    rows = _rows(build_catalog(SUPPLIER)[:5])
    for row in rows:
        row[3] = "abc"
    return _csv(rows)


def catalog_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(list(HEADERS))
    for row in _rows(build_catalog(SUPPLIER)[:40]):
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def formula_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["supplier_sku", "description", "unit", "unit_price", "currency", "lead_days"])
    sheet.append(["BT-FORM-001", "Formula probe", "MTR", "=SUM(1,1)", "CNY", "9"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def corrupt_xlsx() -> bytes:
    return b"PK\x03\x04not-a-real-workbook"


def write_files(root: str) -> list[str]:
    """Materialise the deterministic reference file set and return the file names."""
    os.makedirs(root, exist_ok=True)
    contents = {
        "catalog.csv": catalog_csv(),
        "catalog-duplicate.csv": catalog_csv(),
        "prices-2026-09.csv": prices_csv(),
        "lead-times-2026-09.csv": lead_times_csv(),
        "new-products.csv": new_products_csv(),
        "discontinued.csv": discontinued_csv(),
        "invalid.csv": invalid_csv(),
        "missing-columns.csv": missing_columns_csv(),
        "bad-currency.csv": bad_currency_csv(),
        "invalid-price.csv": invalid_price_csv(),
        "catalog.xlsx": catalog_xlsx(),
        "formula-probe.xlsx": formula_xlsx(),
    }
    written: list[str] = []
    for name, payload in contents.items():
        path = os.path.join(root, name)
        if not os.path.exists(path):
            with open(path, "wb") as handle:
                handle.write(payload)
        written.append(name)
    corrupt = os.path.join(root, "corrupt.xlsx")
    if not os.path.exists(corrupt):
        with open(corrupt, "wb") as handle:
            handle.write(corrupt_xlsx())
    written.append("corrupt.xlsx")
    return sorted(written)
