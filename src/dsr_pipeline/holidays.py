"""Business-day exclusions loaded from config/holidays.yaml."""

from datetime import date, datetime
from pathlib import Path

from dsr_pipeline.paths import read_yaml, repo_root


def holidays_path() -> Path:
    return repo_root() / "config" / "holidays.yaml"


def load_holiday_file(path: Path | None = None) -> dict:
    return read_yaml(path or holidays_path())


def load_holidays(path: Path | None = None) -> frozenset[date]:
    """Holidays that legal business-day counts skip. Excludes company closures."""

    return _load(path)[0]


def load_company_closures(path: Path | None = None) -> frozenset[date]:
    """Extra days off that only the internal SLO clocks and escalation skip."""

    return _load(path)[1]


def _load(path: Path | None) -> tuple[frozenset[date], frozenset[date]]:
    holidays: set[date] = set()
    closures: set[date] = set()
    for item in load_holiday_file(path)["holidays"]:
        day = _as_date(item["date"])
        if day in holidays or day in closures:
            raise ValueError(f"duplicate holiday date {day.isoformat()}")
        is_closure = item.get("company_closure", False)
        if not isinstance(is_closure, bool):
            raise ValueError(f"company_closure must be true or false for {day.isoformat()}")
        (closures if is_closure else holidays).add(day)
    return frozenset(holidays), frozenset(closures)


def _as_date(value: object) -> date:
    # PyYAML reads an unquoted YYYY-MM-DD as a date or datetime, not a string.
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError(f"holiday date must be a date, got {value!r}")
