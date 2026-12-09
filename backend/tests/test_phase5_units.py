"""Phase 5 unit tests for parsing, normalization, validation and reconciliation helpers."""

import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from backend.app.integrations.catalog_profiles import get_profile
from backend.app.integrations.discrepancies import CandidateDiscrepancy, detect_for_record
from backend.app.integrations.normalization import normalize_record, parse_date, parse_decimal
from backend.app.integrations.parsers import parse_catalog, parse_csv, parse_xlsx
from backend.app.integrations.reconciliation import CatalogState, ReconciledRecord, reconcile
from backend.app.integrations.security import validate_remote_path
from backend.app.integrations.types import IntegrationError, NormalizedCatalogRecord

PROFILE = get_profile("supplier_catalog_v1")
EU_PROFILE = get_profile("supplier_catalog_eu")
US_PROFILE = get_profile("supplier_catalog_us")
CURRENCIES = {"USD", "HKD", "CNY"}


def _xlsx(rows: list[list[object]], title: str = "Catalog") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_decimal_parsing_handles_regional_formats() -> None:
    assert parse_decimal("1,234.56") == Decimal("1234.56")
    assert parse_decimal("1.234,56", style="eu") == Decimal("1234.56")
    assert parse_decimal("1.234,56") == Decimal("1234.56")
    assert parse_decimal("12,5", style="eu") == Decimal("12.5")
    assert parse_decimal("1 234.50") == Decimal("1234.50")
    assert parse_decimal("abc") is None
    assert parse_decimal("(12.00)") is None
    assert parse_decimal("$99.99") == Decimal("99.99")


def test_date_parsing_honours_profile_order() -> None:
    assert parse_date("2026-09-01", PROFILE) == date(2026, 9, 1)
    assert parse_date("03/04/2026", EU_PROFILE) == date(2026, 4, 3)
    assert parse_date("03/04/2026", US_PROFILE) == date(2026, 3, 4)
    assert parse_date("not-a-date", PROFILE) is None


def test_csv_detects_semicolon_delimiter_and_alias_headers() -> None:
    payload = (
        "Supplier SKU;Description;Unit;Unit Price;Currency;Lead Time;Valid From\n"
        "SKU-1;Müller Gewinde;PCS;10,50;USD;12;2026-09-01\n"
    ).encode("cp1252")
    parsed = parse_csv(payload, EU_PROFILE)
    assert parsed.delimiter == ";"
    assert parsed.encoding == "cp1252"
    assert len(parsed.records) == 1
    assert parsed.records[0].supplier_sku == "SKU-1"
    assert parsed.records[0].description == "Müller Gewinde"
    assert parsed.records[0].unit_price == "10,50"


def test_csv_skips_empty_rows_and_repeated_headers() -> None:
    payload = (
        b"supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        b"SKU-1,Widget,PCS,10.00,USD,12,2026-09-01\n"
        b",,,,,\n"
        b"supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        b"SKU-2,Second,PCS,11.00,USD,12,2026-09-01\n"
    )
    parsed = parse_csv(payload, PROFILE)
    assert [record.supplier_sku for record in parsed.records] == ["SKU-1", "SKU-2"]
    assert any("repeated header" in warning for warning in parsed.warnings)


def test_xlsx_parser_selects_first_recognizable_sheet() -> None:
    workbook = Workbook()
    first = workbook.active
    first.title = "Notes"
    first.append(["This sheet has no catalog data"])
    second = workbook.create_sheet("Catalog")
    second.append(
        [
            "supplier_sku",
            "description",
            "unit",
            "unit_price",
            "currency",
            "lead_days",
            "effective_date",
        ]
    )
    second.append(["SKU-9", "Widget nine", "PCS", "9.9900", "USD", "5", "2026-09-01"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    parsed = parse_xlsx(buffer.getvalue(), PROFILE)
    assert parsed.sheet_name == "Catalog"
    assert len(parsed.records) == 1


def test_formulas_are_not_evaluated() -> None:
    payload = _xlsx(
        [
            ["supplier_sku", "description", "unit", "unit_price", "currency", "lead_days"],
            ["SKU-1", "Widget", "PCS", "=SUM(1,1)", "USD", "5"],
        ]
    )
    parsed = parse_catalog(payload, PROFILE, filename="formula.xlsx")
    assert parsed.records[0].unit_price is None


def test_unsupported_encoding_is_rejected() -> None:
    with pytest.raises(IntegrationError):
        parse_csv(b"\xff\xfe\x00\x00bad", PROFILE)


def test_normalization_reports_field_level_issues() -> None:
    payload = (
        b"supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        b"SKU-1,,PCS,-5.00,XYZ,-2,2026-09-01\n"
    )
    parsed = parse_csv(payload, PROFILE)
    outcome = normalize_record(
        parsed.records[0], profile=PROFILE, allowed_currencies=CURRENCIES, default_currency=None
    )
    assert outcome.ok is False
    rules = {issue[0] for issue in outcome.issues}
    assert {
        "missing_description",
        "invalid_price",
        "unsupported_currency",
        "invalid_lead_time",
    } <= rules


def test_missing_currency_is_reported_without_a_default() -> None:
    payload = (
        b"supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        b"SKU-1,Widget,PCS,10.0000,,12,2026-09-01\n"
    )
    parsed = parse_csv(payload, PROFILE)
    outcome = normalize_record(
        parsed.records[0], profile=PROFILE, allowed_currencies=CURRENCIES, default_currency=None
    )
    assert {issue[0] for issue in outcome.issues} == {"missing_currency"}


def test_normalization_accepts_valid_record_with_defaults() -> None:
    payload = (
        b"supplier_sku,description,unit,unit_price,currency,lead_days,effective_date\n"
        b"SKU-1,Widget,PCS,10.0000,USD,12,2026-09-01\n"
    )
    parsed = parse_csv(payload, PROFILE)
    outcome = normalize_record(
        parsed.records[0], profile=PROFILE, allowed_currencies=CURRENCIES, default_currency=None
    )
    assert outcome.ok is True
    assert outcome.record is not None
    assert outcome.record.minimum_order_quantity == Decimal("1")
    assert outcome.record.available is True
    assert outcome.record.status == "active"


def _record(
    sku: str, price: str = "10.0000", lead: int = 10, **overrides: object
) -> NormalizedCatalogRecord:
    values: dict[str, object] = {
        "supplier_sku": sku,
        "description": "Widget",
        "unit": "PCS",
        "unit_price": Decimal(price),
        "currency": "USD",
        "lead_days": lead,
        "effective_date": date(2026, 11, 1),
        "minimum_order_quantity": Decimal("1"),
        "available": True,
        "row_number": 2,
    }
    values.update(overrides)
    return NormalizedCatalogRecord(**values)  # type: ignore[arg-type]


def _state(sku: str, price: str = "10.0000", lead: int = 10) -> CatalogState:
    return CatalogState(
        supplier_product_id=uuid.uuid4(),
        product_id=uuid.uuid4(),
        supplier_sku=sku,
        internal_sku=sku,
        description="Widget",
        unit="PCS",
        amount=Decimal(price),
        currency="USD",
        minimum_order_quantity=Decimal("1"),
        lead_days=lead,
        effective_date=date(2026, 10, 1),
        mapping_active=True,
        product_active=True,
    )


def test_reconciliation_classifies_new_update_conflict_and_duplicate() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, summary, duplicates = reconcile(
        [_record("SKU-1"), _record("SKU-2"), _record("SKU-1", price="12.0000")],
        state=state,
        internal_skus={"SKU-2": uuid.uuid4()},
        mode="incremental",
    )
    outcomes = [result.outcome for result in results]
    assert "unchanged" in outcomes
    assert "conflict" in outcomes
    assert summary["duplicate"] == 1
    assert len(duplicates) == 1


def test_reconciliation_detects_price_and_lead_time_changes() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, summary, _duplicates = reconcile(
        [_record("SKU-1", price="20.0000", lead=40)],
        state=state,
        internal_skus={},
        mode="incremental",
    )
    assert summary["update"] == 1
    fields = {change["field"] for change in results[0].changes}
    assert {"unit_price", "lead_days"} <= fields


def test_discrepancy_thresholds_use_decimals() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, _summary, _duplicates = reconcile(
        [_record("SKU-1", price="20.0000", lead=40)],
        state=state,
        internal_skus={},
        mode="incremental",
    )
    candidates = detect_for_record(
        results[0], price_threshold_percent=Decimal("15"), lead_time_threshold_days=14
    )
    assert {candidate.category for candidate in candidates} == {
        "unexpected_price_increase",
        "unexpected_lead_time_increase",
    }


def test_small_price_change_stays_under_threshold() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, _summary, _duplicates = reconcile(
        [_record("SKU-1", price="10.5000")],
        state=state,
        internal_skus={},
        mode="incremental",
    )
    candidates = detect_for_record(
        results[0], price_threshold_percent=Decimal("15"), lead_time_threshold_days=14
    )
    assert candidates == []


def test_currency_change_creates_high_severity_discrepancy() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, _summary, _duplicates = reconcile(
        [_record("SKU-1", currency="HKD")],
        state=state,
        internal_skus={},
        mode="incremental",
    )
    candidates = detect_for_record(
        results[0], price_threshold_percent=Decimal("15"), lead_time_threshold_days=14
    )
    categories = {candidate.category: candidate.severity for candidate in candidates}
    assert categories["currency_change"] == "high"


def test_discrepancy_dedupe_key_is_stable_and_bounded() -> None:
    candidate = CandidateDiscrepancy(
        category="invalid_price",
        severity="high",
        supplier_sku="SKU-1",
        product_id=None,
        original_value={},
        proposed_value={"field": "unit_price"},
    )
    supplier_id = uuid.uuid4()
    key_one = candidate.dedupe_key(supplier_id)
    key_two = candidate.dedupe_key(supplier_id)
    assert key_one == key_two
    assert len(key_one) <= 250
    assert key_one.startswith("invalid_price:SKU-1:")


def test_remote_path_validation_blocks_traversal() -> None:
    assert validate_remote_path("/catalog", "file.csv") == "file.csv"
    for name in ("..", "../escape.csv", "sub/file.csv", ""):
        with pytest.raises(IntegrationError):
            validate_remote_path("/catalog", name)
    with pytest.raises(IntegrationError):
        validate_remote_path("/catalog/../..", "file.csv")


def test_discontinued_supplier_status_is_classified_and_flagged() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, summary, _duplicates = reconcile(
        [_record("SKU-1", status="discontinued", available=False)],
        state=state,
        internal_skus={},
        mode="incremental",
    )
    assert results[0].outcome == "discontinued"
    assert summary["discontinued"] == 1
    candidates = detect_for_record(
        results[0], price_threshold_percent=Decimal("15"), lead_time_threshold_days=14
    )
    assert "invalid_product_status" in {candidate.category for candidate in candidates}


def test_missing_records_counted_only_for_full_snapshots() -> None:
    state = {"SKU-1": _state("SKU-1"), "SKU-2": _state("SKU-2")}
    _results, incremental_summary, _ = reconcile(
        [_record("SKU-1")], state=state, internal_skus={}, mode="incremental"
    )
    _results, full_summary, _ = reconcile(
        [_record("SKU-1")], state=state, internal_skus={}, mode="full"
    )
    assert incremental_summary["missing_in_full_snapshot"] == 0
    assert full_summary["missing_in_full_snapshot"] == 1


def test_reconciled_record_carries_previous_state_for_audit() -> None:
    state = {"SKU-1": _state("SKU-1")}
    results, _summary, _duplicates = reconcile(
        [_record("SKU-1", price="12.0000")], state=state, internal_skus={}, mode="incremental"
    )
    assert isinstance(results[0], ReconciledRecord)
    assert results[0].previous["amount"] == "10.0000"
