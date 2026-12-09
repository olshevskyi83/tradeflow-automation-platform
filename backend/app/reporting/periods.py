"""Reporting period resolution, comparison windows and completeness flags (UTC)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

PRESETS: dict[str, int] = {
    "last_7_days": 7,
    "last_30_days": 30,
    "last_90_days": 90,
    "last_12_months": 365,
}
DEFAULT_PRESET = "last_30_days"
MAX_SPAN_DAYS = 731


class PeriodError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    label: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def as_dict(self) -> dict[str, object]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "days": self.days,
            "label": self.label,
            "timezone": "UTC",
        }

    def bounds(self) -> tuple[datetime, datetime]:
        """Inclusive UTC start boundary and exclusive UTC end boundary."""
        start_at = datetime.combine(self.start, datetime.min.time(), tzinfo=UTC)
        end_at = datetime.combine(self.end + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        return start_at, end_at


def resolve_period(
    *, start: date | None, end: date | None, preset: str | None, today: date | None = None
) -> Period:
    """Resolve a period from explicit dates or a named preset, defaulting to the last 30 days."""
    current = today or datetime.now(UTC).date()
    if start is not None or end is not None:
        resolved_end = end or current
        resolved_start = start or (resolved_end - timedelta(days=29))
        if resolved_end < resolved_start:
            raise PeriodError("invalid_period", "period end must not precede the start")
        if (resolved_end - resolved_start).days + 1 > MAX_SPAN_DAYS:
            raise PeriodError("period_too_long", "reporting periods are limited to two years")
        return Period(resolved_start, resolved_end, f"{resolved_start} to {resolved_end}")
    key = preset or DEFAULT_PRESET
    if key not in PRESETS:
        raise PeriodError("unknown_preset", f"preset must be one of {', '.join(PRESETS)}")
    days = PRESETS[key]
    resolved_end = current
    resolved_start = resolved_end - timedelta(days=days - 1)
    return Period(resolved_start, resolved_end, key)


def previous_period(period: Period) -> Period:
    """Return the immediately preceding window of identical length."""
    prior_end = period.start - timedelta(days=1)
    prior_start = prior_end - timedelta(days=period.days - 1)
    return Period(prior_start, prior_end, f"{prior_start} to {prior_end}")


def completeness(period: Period, today: date | None = None) -> dict[str, object]:
    """Describe whether the window is finished, still running or entirely in the future."""
    current = today or datetime.now(UTC).date()
    if period.end < current:
        state = "complete"
    elif period.start > current:
        state = "future"
    else:
        state = "in_progress"
    return {
        "state": state,
        "is_complete": state == "complete",
        "days": period.days,
        "days_elapsed": max(0, min(period.days, (current - period.start).days + 1)),
        "evaluated_at_utc": datetime.now(UTC).isoformat(),
    }


def change(current: float | int | None, previous: float | int | None) -> dict[str, object]:
    """Absolute and percentage change with explicit zero-denominator handling."""
    if current is None or previous is None:
        return {"absolute": None, "percent": None, "reason": "value_missing"}
    absolute = float(current) - float(previous)
    if float(previous) == 0:
        return {
            "absolute": round(absolute, 4),
            "percent": None,
            "reason": "zero_denominator" if absolute else "no_change",
        }
    return {"absolute": round(absolute, 4), "percent": round(absolute / float(previous) * 100, 2)}
