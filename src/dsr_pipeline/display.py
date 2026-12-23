"""Dates and labels shared by the CLI and the web pages."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from dsr_pipeline.jurisdictions import load_rulebook
from dsr_pipeline.timeutil import as_utc, parse_utc

LABELS = {
    "gdpr": "GDPR",
    "ccpa_cpra": "CCPA/CPRA",
    "pipeda": "PIPEDA",
    "opt_out": "Opt-out of sale/sharing",
}


@dataclass(frozen=True)
class RequestDates:
    received_on: date
    legal_due_on: date
    ack_due_on: date | None
    slo_due_on: date
    slo_ack_due_on: date
    days_left: int


def label(value: str) -> str:
    return LABELS.get(value, value.replace("_", " ").capitalize())


def display_zone() -> ZoneInfo:
    return ZoneInfo(load_rulebook().display_timezone)


def request_dates(request: sqlite3.Row, *, now: datetime) -> RequestDates:
    zone = display_zone()

    def local(value: str) -> date:
        return parse_utc(value).astimezone(zone).date()

    legal_due = local(request["extended_due_at"] or request["legal_due_at"])
    return RequestDates(
        received_on=local(request["received_at"]),
        legal_due_on=legal_due,
        ack_due_on=local(request["ack_due_at"]) if request["ack_due_at"] else None,
        slo_due_on=local(request["slo_due_at"]),
        slo_ack_due_on=local(request["slo_ack_due_at"]),
        days_left=(legal_due - as_utc(now).astimezone(zone).date()).days,
    )


def days_left_text(days: int) -> str:
    if days < 0:
        return f"{-days} overdue"
    return "due today" if days == 0 else str(days)


def days_left_phrase(days: int) -> str:
    """The same count as a sentence fragment for the top of a request."""

    if days == 0:
        return "Due today"
    unit = "day" if abs(days) == 1 else "days"
    return f"{-days} {unit} overdue" if days < 0 else f"{days} {unit} left"


def day_text(value: date | str) -> str:
    if isinstance(value, str):
        value = date.fromisoformat(value)
    return f"{value:%b} {value.day}, {value.year}"


def moment_text(stored: str) -> str:
    """A stored UTC time, shown in the display zone."""

    local = parse_utc(stored).astimezone(display_zone())
    return f"{day_text(local.date())} at {local.hour % 12 or 12}:{local:%M %p %Z}"
