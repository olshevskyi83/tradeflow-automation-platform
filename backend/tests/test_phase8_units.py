"""Phase 8 unit tests: period math, metric aggregation and export safety."""

from datetime import date

import pytest

from backend.app.reporting import exports
from backend.app.reporting.periods import (
    Period,
    PeriodError,
    change,
    completeness,
    previous_period,
    resolve_period,
)


def test_period_resolution_and_comparison_windows() -> None:
    today = date(2026, 6, 30)
    preset = resolve_period(start=None, end=None, preset="last_7_days", today=today)
    assert preset.start == date(2026, 6, 24)
    assert preset.end == today
    explicit = resolve_period(start=date(2026, 1, 1), end=date(2026, 1, 31), preset=None)
    assert explicit.days == 31
    prior = previous_period(explicit)
    assert prior.end == date(2025, 12, 31)
    assert prior.start == date(2025, 12, 1)
    assert prior.days == explicit.days
    with pytest.raises(PeriodError):
        resolve_period(start=date(2026, 2, 1), end=date(2026, 1, 1), preset=None)
    with pytest.raises(PeriodError):
        resolve_period(start=date(2020, 1, 1), end=date(2026, 1, 1), preset=None)
    with pytest.raises(PeriodError):
        resolve_period(start=None, end=None, preset="last_decade")


def test_completeness_and_change_semantics() -> None:
    finished = Period(date(2026, 1, 1), date(2026, 1, 31), "january")
    assert completeness(finished, today=date(2026, 2, 1))["state"] == "complete"
    running = Period(date(2026, 1, 1), date(2026, 1, 31), "january")
    assert completeness(running, today=date(2026, 1, 15))["state"] == "in_progress"
    future = Period(date(2026, 3, 1), date(2026, 3, 31), "march")
    assert completeness(future, today=date(2026, 1, 15))["state"] == "future"
    assert change(10, 5) == {"absolute": 5.0, "percent": 100.0}
    assert change(0, 0)["reason"] == "no_change"
    assert change(3, 0)["percent"] is None
    assert change(3, 0)["reason"] == "zero_denominator"
    assert change(None, 4)["reason"] == "value_missing"


def test_export_sanitises_formula_injection() -> None:
    assert exports.sanitize_cell("=1+1") == "'=1+1"
    assert exports.sanitize_cell("+SUM(A1)") == "'+SUM(A1)"
    assert exports.sanitize_cell("-2") == "'-2"
    assert exports.sanitize_cell("@cmd") == "'@cmd"
    assert exports.sanitize_cell("\tvalue") == "'\tvalue"
    assert exports.sanitize_cell(42) == 42
    assert exports.sanitize_cell(None) is None
    payload = {
        "report": {
            "kind": "dashboard_summary",
            "organization_id": "org",
            "period": {"start": "2026-01-01", "end": "2026-01-31"},
            "previous_period": {"start": "2025-12-02", "end": "2025-12-31"},
            "reporting_currency": "USD",
            "generated_at_utc": "2026-02-01T00:00:00+00:00",
            "filters": {},
        },
        "sections": [
            {
                "name": "Procurement",
                "metrics": [
                    {
                        "metric": "procurement.orders",
                        "label": "=Orders",
                        "definition": "Orders created",
                        "value": 3,
                        "previous_value": 1,
                        "change": {"absolute": 2.0, "percent": 200.0},
                    }
                ],
            }
        ],
        "definitions": {"procurement.orders": {"label": "Orders", "definition": "x"}},
    }
    csv_content, filename, media = exports.render("csv", payload, slug="dashboard_summary")
    text = csv_content.decode()
    assert "'=Orders" in text
    assert filename.endswith(".csv")
    assert media.startswith("text/csv")
    for export_format in ("json", "xlsx", "pdf"):
        content, name, _ = exports.render(export_format, payload, slug="dashboard_summary")
        assert content
        assert name.endswith(export_format)
