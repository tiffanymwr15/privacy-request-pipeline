"""Deadline and SLO clocks.

The amounts and citations live in config/jurisdictions.yaml and config/slo.yaml.
docs/SLO_POLICY.md records the counting choices. This module only applies them.

``verified_at`` is accepted and ignored. Callers may pass the time identity
was completed. It must not move a legal due date, an acknowledgment date,
or an SLO date.

Legal clocks skip ``holidays``. Internal SLO clocks and escalation also skip
``company_closures``. When a caller passes only ``holidays``, no closures apply.
"""

from __future__ import annotations

import calendar
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from dsr_pipeline.holidays import load_company_closures, load_holidays
from dsr_pipeline.jurisdictions import (
    RequestRule,
    Rulebook,
    SloPolicy,
    load_rulebook,
    load_slo,
)
from dsr_pipeline.timeutil import as_utc


@dataclass(frozen=True)
class ClockResult:
    jurisdiction: str
    request_type: str
    timezone: str
    received_at: datetime
    receipt_date: date
    legal_due_on: date
    legal_due_at: datetime
    statutory_ack_due_on: date | None
    statutory_ack_due_at: datetime | None
    extension_allowed: bool
    extension_applied: bool
    extension_notice_due_on: date | None
    extended_legal_due_on: date | None
    extended_due_at: datetime | None
    effective_legal_due_on: date
    slo_due_on: date
    slo_due_at: datetime
    slo_ack_due_on: date
    slo_ack_due_at: datetime
    deemed_refusal_on_miss: bool
    escalation_calendar_days: int
    opt_out_escalation_business_days: int
    basis: str
    note: str

    def days_remaining(self, as_of: date) -> int:
        return (self.effective_legal_due_on - as_of).days

    def internal_slo_missed(self, *, as_of: date, closed_on: date | None = None) -> bool:
        """True when the request is open past the SLO date, or closed after it.

        Closing on the SLO date still meets the buffer. The legal due date
        can be later. A miss here is a program miss, not a statutory one.
        """

        judged = closed_on if closed_on is not None else as_of
        return judged > self.slo_due_on


def compute_deadlines(
    received_at: datetime,
    jurisdiction: str,
    request_type: str,
    *,
    holidays: Collection[date] | None = None,
    company_closures: Collection[date] | None = None,
    extension_applied: bool = False,
    verified_at: datetime | None = None,
    timezone_name: str | None = None,
    adjust_to_next_working_day: bool | None = None,
    rules: Rulebook | None = None,
    slo: SloPolicy | None = None,
) -> ClockResult:
    del verified_at
    rulebook = rules or load_rulebook()
    policy = slo or load_slo()
    holiday_set, internal_days_off = _days_off(holidays, company_closures)
    jurisdiction_rule, request_rule = rulebook.rule_for(jurisdiction, request_type)
    if extension_applied and not request_rule.extension_allowed:
        raise ValueError(f"{jurisdiction} {request_type} does not allow an extension")

    zone_name = timezone_name or rulebook.display_timezone
    zone = ZoneInfo(zone_name)
    received_utc = as_utc(received_at)
    receipt = received_utc.astimezone(zone).date()
    adjust = (
        jurisdiction_rule.adjust_to_next_working_day
        if adjust_to_next_working_day is None
        else adjust_to_next_working_day
    )

    legal_due = _maybe_adjust(
        _due_on(receipt, request_rule.kind, request_rule.amount, holiday_set),
        adjust=adjust and request_rule.kind != "business_days",
        holidays=holiday_set,
    )
    notice_due, extended_due = _extension_dates(
        receipt, request_rule, holiday_set, adjust=adjust
    )
    effective = extended_due if extension_applied and extended_due is not None else legal_due
    statutory_ack = (
        None
        if request_rule.statutory_ack_business_days is None
        else add_business_days(receipt, request_rule.statutory_ack_business_days, holiday_set)
    )
    slo_due = _slo_due(receipt, request_type, effective, policy, internal_days_off)
    slo_ack = add_business_days(receipt, policy.acknowledge_within_business_days, internal_days_off)

    return ClockResult(
        jurisdiction=jurisdiction,
        request_type=request_type,
        timezone=zone_name,
        received_at=received_utc,
        receipt_date=receipt,
        legal_due_on=legal_due,
        legal_due_at=_end_of_day_utc(legal_due, zone),
        statutory_ack_due_on=statutory_ack,
        statutory_ack_due_at=(
            None if statutory_ack is None else _end_of_day_utc(statutory_ack, zone)
        ),
        extension_allowed=request_rule.extension_allowed,
        extension_applied=extension_applied,
        extension_notice_due_on=notice_due,
        extended_legal_due_on=extended_due,
        extended_due_at=None if extended_due is None else _end_of_day_utc(extended_due, zone),
        effective_legal_due_on=effective,
        slo_due_on=slo_due,
        slo_due_at=_end_of_day_utc(slo_due, zone),
        slo_ack_due_on=slo_ack,
        slo_ack_due_at=_end_of_day_utc(slo_ack, zone),
        deemed_refusal_on_miss=request_rule.deemed_refusal_on_miss,
        escalation_calendar_days=policy.escalate_when_calendar_days_remaining_at_most,
        opt_out_escalation_business_days=(
            policy.escalate_opt_out_when_business_days_remaining_at_most
        ),
        basis=request_rule.basis,
        note=request_rule.note,
    )


def extension_notice_is_timely(notice_on: date, notice_due_on: date) -> bool:
    """A notice on the due date is on time. The next day is late."""

    return notice_on <= notice_due_on


def is_deemed_refusal(result: ClockResult, as_of: date) -> bool:
    """PIPEDA s. 8(5) for access only, after the effective limit.

    The due date itself is still inside the limit. The following day is a
    deemed refusal when this request type carries that flag.
    """

    if not result.deemed_refusal_on_miss:
        return False
    return as_of > result.effective_legal_due_on


def needs_escalation(
    result: ClockResult,
    as_of: date,
    holidays: Collection[date] | None = None,
    company_closures: Collection[date] | None = None,
) -> bool:
    if result.request_type == "opt_out":
        _, internal_days_off = _days_off(holidays, company_closures)
        remaining = business_days_remaining(
            as_of, result.effective_legal_due_on, internal_days_off
        )
        return remaining <= result.opt_out_escalation_business_days
    return result.days_remaining(as_of) <= result.escalation_calendar_days


def add_calendar_months(start: date, months: int) -> date:
    """Corresponding calendar date, or the last day of the month if needed."""

    if months < 0:
        raise ValueError("months must be >= 0")
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_business_days(start: date, count: int, holidays: Collection[date]) -> date:
    """Count ``count`` business days after ``start``. ``start`` is not day 1."""

    if count < 0:
        raise ValueError("count must be >= 0")
    holiday_set = set(holidays)
    current = start
    left = count
    while left:
        current += timedelta(days=1)
        if is_business_day(current, holiday_set):
            left -= 1
    return current


def business_days_remaining(as_of: date, due_on: date, holidays: Collection[date]) -> int:
    """Business days after ``as_of`` through ``due_on``.

    Zero when ``as_of`` is the due date. Negative when ``as_of`` is later.
    """

    holiday_set = set(holidays)
    if as_of == due_on:
        return 0
    if as_of < due_on:
        return _count_business_days_after(as_of, due_on, holiday_set)
    return -_count_business_days_after(due_on, as_of, holiday_set)


def is_business_day(day: date, holidays: Collection[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def _days_off(
    holidays: Collection[date] | None,
    company_closures: Collection[date] | None,
) -> tuple[set[date], set[date]]:
    """Days off for legal clocks, then days off for internal clocks."""

    if company_closures is None:
        company_closures = load_company_closures() if holidays is None else ()
    legal = set(load_holidays() if holidays is None else holidays)
    return legal, legal | set(company_closures)


def _due_on(receipt: date, kind: str, amount: int, holidays: set[date]) -> date:
    if kind == "calendar_month":
        return add_calendar_months(receipt, amount)
    if kind == "calendar_days":
        return receipt + timedelta(days=amount)
    if kind == "business_days":
        return add_business_days(receipt, amount, holidays)
    raise ValueError(f"unknown clock kind {kind}")


def _extension_dates(
    receipt: date,
    rule: RequestRule,
    holidays: set[date],
    *,
    adjust: bool,
) -> tuple[date | None, date | None]:
    if rule.extension_amount is None or rule.notice_within is None:
        return None, None
    # Both dates are measured from the receipt date. For a month clock,
    # "two further months" means three months from the start, not two months
    # added to an already-shortened intermediate date.
    if rule.kind == "business_days":
        notice = add_business_days(receipt, rule.notice_within, holidays)
        extended = add_business_days(receipt, rule.amount + rule.extension_amount, holidays)
        return notice, extended
    notice = _maybe_adjust(
        _due_on(receipt, rule.kind, rule.notice_within, holidays),
        adjust=adjust,
        holidays=holidays,
    )
    extended = _maybe_adjust(
        _due_on(receipt, rule.kind, rule.amount + rule.extension_amount, holidays),
        adjust=adjust,
        holidays=holidays,
    )
    return notice, extended


def _maybe_adjust(day: date, *, adjust: bool, holidays: set[date]) -> date:
    if not adjust:
        return day
    current = day
    while not is_business_day(current, holidays):
        current += timedelta(days=1)
    return current


def _slo_due(
    receipt: date,
    request_type: str,
    effective_legal_due: date,
    policy: SloPolicy,
    holidays: set[date],
) -> date:
    if request_type == "opt_out":
        slo_due = add_business_days(receipt, policy.opt_out_within_business_days, holidays)
    else:
        slo_due = effective_legal_due - timedelta(days=policy.complete_calendar_days_before_legal_due)
    if slo_due > effective_legal_due:
        return effective_legal_due
    return slo_due


def _end_of_day_utc(day: date, zone: ZoneInfo) -> datetime:
    """23:59:59 in the display zone, stored as UTC."""

    local = datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=zone)
    return as_utc(local).replace(microsecond=0)


def _count_business_days_after(start: date, end: date, holidays: set[date]) -> int:
    count = 0
    current = start
    while current < end:
        current += timedelta(days=1)
        if is_business_day(current, holidays):
            count += 1
    return count
