"""Phase 6 unit tests: financial arithmetic, state machine and FX providers."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.procurement import fx
from backend.app.procurement.financial import (
    FinancialRuleError,
    compute_totals,
    convert_amount,
    line_amount,
    percentage_change,
    quantize_money,
    to_decimal,
)
from backend.app.procurement.state import (
    ALLOWED,
    TRANSITIONS,
    TransitionError,
    can_transition,
    require_editable,
    require_transition,
)

ECB_XML = (
    b'<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
    b'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
    b'<Cube><Cube time="2026-12-07">'
    b'<Cube currency="USD" rate="1.0800"/>'
    b'<Cube currency="HKD" rate="8.4200"/>'
    b'<Cube currency="CNY" rate="7.7600"/>'
    b"</Cube></Cube></gesmes:Envelope>"
)


def test_line_amount_applies_discount_and_currency_rounding() -> None:
    gross, discount, net = line_amount(Decimal("3"), Decimal("19.99"), Decimal("10"))
    assert gross == Decimal("59.9700")
    assert discount == Decimal("5.9970")
    assert net == Decimal("53.9730")


def test_compute_totals_sums_lines_and_charges() -> None:
    totals = compute_totals(
        [
            {"quantity": "2", "unit_price": "10.005"},
            {"quantity": "1", "unit_price": "5", "discount_percent": "50"},
        ],
        charges=Decimal("12.5"),
    )
    assert totals["subtotal"] == Decimal("25.0100")
    assert totals["discount_total"] == Decimal("2.5000")
    assert totals["total_amount"] == Decimal("35.0100")


def test_invalid_financial_inputs_are_rejected() -> None:
    with pytest.raises(FinancialRuleError, match="float_not_permitted"):
        to_decimal(1.5, field="unit_price")
    with pytest.raises(FinancialRuleError, match="invalid_quantity"):
        line_amount(Decimal("0"), Decimal("1"))
    with pytest.raises(FinancialRuleError, match="invalid_price"):
        line_amount(Decimal("1"), Decimal("-1"))
    with pytest.raises(FinancialRuleError, match="empty_order"):
        compute_totals([])


def test_large_amounts_and_accumulated_rounding_stay_exact() -> None:
    lines = [{"quantity": "1", "unit_price": "0.005"} for _ in range(1000)]
    assert compute_totals(lines)["subtotal"] == Decimal("5.0000")
    assert quantize_money(Decimal("123456789.125"), currency="USD") == Decimal("123456789.1300")
    assert convert_amount(Decimal("100.00"), Decimal("7.7962962963"), currency="HKD") == Decimal(
        "779.6300"
    )


def test_percentage_change_reports_signed_delta() -> None:
    assert percentage_change(Decimal("100"), Decimal("105.5")) == Decimal("5.50")
    assert percentage_change(Decimal("100"), Decimal("94.5")) == Decimal("-5.50")
    assert percentage_change(Decimal("0"), Decimal("10")) == Decimal("0.00")


def test_state_machine_rejects_illegal_transitions() -> None:
    assert can_transition("draft", "pending_approval")
    assert not can_transition("draft", "approved")
    assert not can_transition("cancelled", "draft")
    with pytest.raises(TransitionError, match="invalid_transition"):
        require_transition("draft", "confirmed")
    with pytest.raises(TransitionError, match="no_state_change"):
        require_transition("approved", "approved")
    with pytest.raises(TransitionError, match="order_locked"):
        require_editable("approved")
    assert require_editable("draft") is None


def test_every_allowed_transition_has_a_definition() -> None:
    for source, targets in ALLOWED.items():
        for target in targets:
            assert (source, target) in TRANSITIONS, (source, target)


def test_reference_provider_derives_cross_rates() -> None:
    result = fx.ReferenceRateProvider().fetch(date(2026, 12, 1), ["USD", "HKD", "CNY", "EUR"])
    assert result.rates[("USD", "HKD")] == Decimal("7.7962962963")
    assert result.rates[("HKD", "USD")] == Decimal("0.1282660333")
    assert result.metadata["kind"] == "synthetic_reference"


def test_ecb_parser_computes_cross_rates_through_eur() -> None:
    result = fx.EcbRateProvider().parse(ECB_XML, ["USD", "HKD", "CNY"])
    assert result.effective_date == date(2026, 12, 7)
    assert result.rates[("USD", "HKD")] == Decimal("7.7962962963")
    assert result.rates[("CNY", "USD")] == Decimal("0.1391752577")


def test_ecb_parser_rejects_malformed_payloads() -> None:
    provider = fx.EcbRateProvider()
    with pytest.raises(fx.FxError, match="invalid_provider_payload"):
        provider.parse(b"<not-xml", ["USD"])
    with pytest.raises(fx.FxError, match="invalid_provider_payload"):
        provider.parse(
            b'<Cube xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"/>', ["USD"]
        )


def test_provider_catalog_marks_source_kinds() -> None:
    by_name = {entry["name"]: entry for entry in fx.provider_catalog()}
    assert by_name["reference"]["kind"] == "synthetic_reference"
    assert by_name["reference"]["production_use"] is False
