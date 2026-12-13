"""Deadline cases from the build plan, plus the SLO helpers."""

from datetime import date, datetime, timedelta, timezone

import pytest

from dsr_pipeline.deadlines import (
    compute_deadlines,
    extension_notice_is_timely,
    is_deemed_refusal,
    needs_escalation,
)
from dsr_pipeline.holidays import load_company_closures, load_holiday_file, load_holidays
from dsr_pipeline.jurisdictions import load_rulebook

NONE: frozenset[date] = frozenset()


def at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_rulebook_keeps_the_cited_clocks():
    rules = load_rulebook()
    gdpr = rules.jurisdictions["gdpr"]
    ccpa = rules.jurisdictions["ccpa_cpra"]
    pipeda = rules.jurisdictions["pipeda"]

    assert rules.display_timezone == "America/New_York"
    assert gdpr.adjust_to_next_working_day is False
    assert "not EU law" in gdpr.guidance
    assert "ico.org.uk" in gdpr.guidance_url
    assert gdpr.verification_pauses_clock is False
    assert ccpa.verification_pauses_clock is False
    assert pipeda.verification_pauses_clock is False

    assert ccpa.requests["access"].amount == 45
    assert ccpa.requests["access"].statutory_ack_business_days == 10
    assert ccpa.requests["access"].extension_amount == 45
    assert ccpa.requests["opt_out"].kind == "business_days"
    assert ccpa.requests["opt_out"].amount == 15
    assert ccpa.requests["opt_out"].extension_allowed is False
    assert "7021" in ccpa.requests["deletion"].basis
    assert "7026" in ccpa.requests["opt_out"].basis

    assert pipeda.requests["access"].amount == 30
    assert pipeda.requests["access"].deemed_refusal_on_miss is True
    assert pipeda.requests["deletion"].deemed_refusal_on_miss is False
    assert pipeda.requests["opt_out"].deemed_refusal_on_miss is False
    assert "s. 8" in pipeda.citation


def test_gdpr_corresponding_calendar_dates():
    assert _legal(at("2026-01-01T15:00:00Z"), "gdpr", "access") == date(2026, 2, 1)
    assert _legal(at("2026-01-31T15:00:00Z"), "gdpr", "deletion") == date(2026, 2, 28)
    assert _legal(at("2024-01-31T15:00:00Z"), "gdpr", "access") == date(2024, 2, 29)
    assert _legal(at("2026-03-31T15:00:00Z"), "gdpr", "access") == date(2026, 4, 30)


def test_gdpr_extension_is_three_months_from_the_receipt_date():
    august = compute_deadlines(at("2026-08-07T15:00:00Z"), "gdpr", "access", holidays=NONE)
    assert august.extension_notice_due_on == date(2026, 9, 7)
    assert august.extended_legal_due_on == date(2026, 11, 7)

    # 31 January shortens February. Two further months must still be counted
    # from 31 January, which lands on 30 April, not on 28 February plus two months.
    january = compute_deadlines(at("2026-01-31T15:00:00Z"), "gdpr", "deletion", holidays=NONE)
    assert january.legal_due_on == date(2026, 2, 28)
    assert january.extended_legal_due_on == date(2026, 4, 30)


def test_gdpr_weekend_and_holiday_adjustment_is_opt_in():
    new_year = compute_deadlines(at("2026-01-01T15:00:00Z"), "gdpr", "access", holidays=NONE)
    assert new_year.legal_due_on == date(2026, 2, 1)  # Sunday, left in place
    moved = compute_deadlines(
        at("2026-01-01T15:00:00Z"),
        "gdpr",
        "access",
        holidays=NONE,
        adjust_to_next_working_day=True,
    )
    assert moved.legal_due_on == date(2026, 2, 2)

    short_february = compute_deadlines(
        at("2026-01-31T15:00:00Z"),
        "gdpr",
        "access",
        holidays=NONE,
        adjust_to_next_working_day=True,
    )
    assert short_february.legal_due_on == date(2026, 3, 2)

    holidays = load_holidays()
    mlk = compute_deadlines(at("2025-12-19T15:00:00Z"), "gdpr", "access", holidays=holidays)
    assert mlk.legal_due_on == date(2026, 1, 19)
    mlk_shifted = compute_deadlines(
        at("2025-12-19T15:00:00Z"),
        "gdpr",
        "access",
        holidays=holidays,
        adjust_to_next_working_day=True,
    )
    assert mlk_shifted.legal_due_on == date(2026, 1, 20)


def test_ccpa_45_calendar_days_include_weekends_and_cap_at_90():
    result = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "deletion", holidays=NONE
    )
    assert (result.legal_due_on - result.receipt_date).days == 45
    assert result.legal_due_on == date(2026, 4, 16)
    assert result.statutory_ack_due_on == date(2026, 3, 16)
    assert result.extended_legal_due_on == date(2026, 5, 31)
    assert (result.extended_legal_due_on - result.receipt_date).days == 90
    # 16 April 2026 is a Thursday. The span still covers weekends because
    # the count is calendar days, and the due date is not moved.
    assert result.legal_due_on.weekday() == 3


def test_ccpa_ack_skips_a_holiday_listed_by_the_caller():
    received = at("2026-01-05T15:00:00Z")
    plain = compute_deadlines(received, "ccpa_cpra", "access", holidays=NONE)
    skipping = compute_deadlines(
        received,
        "ccpa_cpra",
        "access",
        holidays=frozenset({date(2026, 1, 9)}),
    )
    assert plain.statutory_ack_due_on == date(2026, 1, 19)
    assert skipping.statutory_ack_due_on == date(2026, 1, 20)


def test_ccpa_extension_notice_on_day_45_is_in_and_day_46_is_out():
    result = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "access", holidays=NONE
    )
    notice_due = result.extension_notice_due_on
    assert notice_due == date(2026, 4, 16)
    assert extension_notice_is_timely(date(2026, 4, 16), notice_due) is True
    assert extension_notice_is_timely(date(2026, 4, 17), notice_due) is False


def test_verification_delay_does_not_move_the_ccpa_or_gdpr_clock():
    received = at("2026-03-02T15:00:00Z")
    late = received + timedelta(days=30)
    untouched = compute_deadlines(received, "ccpa_cpra", "deletion", holidays=NONE)
    delayed = compute_deadlines(
        received, "ccpa_cpra", "deletion", holidays=NONE, verified_at=late
    )
    assert untouched.legal_due_on == delayed.legal_due_on == date(2026, 4, 16)
    assert untouched.statutory_ack_due_on == delayed.statutory_ack_due_on
    assert untouched.slo_due_on == delayed.slo_due_on

    gdpr_plain = compute_deadlines(received, "gdpr", "access", holidays=NONE)
    gdpr_late = compute_deadlines(
        received, "gdpr", "access", holidays=NONE, verified_at=late
    )
    assert gdpr_plain.legal_due_on == gdpr_late.legal_due_on


def test_opt_out_is_15_business_days_and_cannot_be_extended():
    result = compute_deadlines(
        at("2026-01-05T15:00:00Z"), "ccpa_cpra", "opt_out", holidays=NONE
    )
    assert result.legal_due_on == date(2026, 1, 26)
    assert result.receipt_date + timedelta(days=15) == date(2026, 1, 20)
    assert result.legal_due_on != result.receipt_date + timedelta(days=15)
    assert result.statutory_ack_due_on is None
    assert result.extension_allowed is False
    with pytest.raises(ValueError, match="does not allow an extension"):
        compute_deadlines(
            at("2026-01-05T15:00:00Z"),
            "ccpa_cpra",
            "opt_out",
            holidays=NONE,
            extension_applied=True,
        )


def test_pipeda_day_30_day_60_and_deemed_refusal():
    result = compute_deadlines(at("2026-06-01T15:00:00Z"), "pipeda", "access", holidays=NONE)
    assert (result.legal_due_on - result.receipt_date).days == 30
    assert result.legal_due_on == date(2026, 7, 1)
    assert result.extension_notice_due_on == date(2026, 7, 1)
    assert result.extended_legal_due_on == date(2026, 7, 31)
    assert (result.extended_legal_due_on - result.receipt_date).days == 60

    assert is_deemed_refusal(result, date(2026, 7, 1)) is False
    assert is_deemed_refusal(result, date(2026, 7, 2)) is True

    extended = compute_deadlines(
        at("2026-06-01T15:00:00Z"),
        "pipeda",
        "access",
        holidays=NONE,
        extension_applied=True,
    )
    assert is_deemed_refusal(extended, date(2026, 7, 2)) is False
    assert is_deemed_refusal(extended, date(2026, 7, 31)) is False
    assert is_deemed_refusal(extended, date(2026, 8, 1)) is True

    deletion = compute_deadlines(
        at("2026-06-01T15:00:00Z"),
        "pipeda",
        "deletion",
        holidays=NONE,
        extension_applied=True,
    )
    assert is_deemed_refusal(deletion, date(2026, 8, 1)) is False
    gdpr = compute_deadlines(at("2026-06-01T15:00:00Z"), "gdpr", "access", holidays=NONE)
    assert is_deemed_refusal(gdpr, date(2026, 12, 1)) is False


def test_utc_evening_does_not_shift_the_new_york_date():
    evening = compute_deadlines(at("2026-12-01T23:00:00Z"), "gdpr", "access", holidays=NONE)
    assert evening.receipt_date == date(2026, 12, 1)
    assert evening.legal_due_on == date(2027, 1, 1)

    # 04:00 UTC on 2 December is 23:00 the previous evening in New York.
    # Using the UTC date would start the clock on 2 December.
    previous_evening = compute_deadlines(
        at("2026-12-02T04:00:00Z"), "gdpr", "access", holidays=NONE
    )
    assert previous_evening.receipt_date == date(2026, 12, 1)
    assert previous_evening.legal_due_on == date(2027, 1, 1)


def test_due_timestamp_is_the_end_of_the_new_york_day():
    winter = compute_deadlines(at("2026-01-01T15:00:00Z"), "gdpr", "access", holidays=NONE)
    assert winter.legal_due_at == datetime(2026, 2, 2, 4, 59, 59, tzinfo=timezone.utc)

    summer = compute_deadlines(at("2026-06-01T15:00:00Z"), "pipeda", "access", holidays=NONE)
    assert summer.legal_due_at == datetime(2026, 7, 2, 3, 59, 59, tzinfo=timezone.utc)


def test_naive_received_at_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        compute_deadlines(datetime(2026, 1, 1, 15, 0), "gdpr", "access", holidays=NONE)


def test_internal_slo_is_tighter_than_the_legal_clock_and_moves_with_an_extension():
    deletion = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "deletion", holidays=NONE
    )
    assert deletion.slo_due_on == date(2026, 4, 11)
    assert deletion.slo_due_on < deletion.legal_due_on
    assert deletion.slo_ack_due_on == date(2026, 3, 5)
    assert deletion.statutory_ack_due_on is not None
    assert deletion.slo_ack_due_on < deletion.statutory_ack_due_on

    opt_out = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "opt_out", holidays=NONE
    )
    assert opt_out.slo_due_on == date(2026, 3, 9)
    assert opt_out.slo_due_on < opt_out.legal_due_on

    original = compute_deadlines(at("2026-01-01T15:00:00Z"), "gdpr", "access", holidays=NONE)
    extended = compute_deadlines(
        at("2026-01-01T15:00:00Z"),
        "gdpr",
        "access",
        holidays=NONE,
        extension_applied=True,
    )
    assert original.slo_due_on == date(2026, 1, 27)
    assert extended.effective_legal_due_on == date(2026, 4, 1)
    assert extended.slo_due_on == date(2026, 3, 27)
    assert original.internal_slo_missed(as_of=date(2026, 1, 27)) is False
    assert original.internal_slo_missed(as_of=date(2026, 1, 28)) is True
    assert original.internal_slo_missed(as_of=date(2026, 2, 1), closed_on=date(2026, 1, 27)) is False
    assert original.internal_slo_missed(as_of=date(2026, 2, 1), closed_on=date(2026, 1, 28)) is True


def test_escalation_thresholds():
    deletion = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "deletion", holidays=NONE
    )
    assert needs_escalation(deletion, date(2026, 4, 9), NONE) is True
    assert needs_escalation(deletion, date(2026, 4, 8), NONE) is False
    assert needs_escalation(deletion, date(2026, 4, 17), NONE) is True

    opt_out = compute_deadlines(
        at("2026-03-02T15:00:00Z"), "ccpa_cpra", "opt_out", holidays=NONE
    )
    assert needs_escalation(opt_out, date(2026, 3, 18), NONE) is True
    assert needs_escalation(opt_out, date(2026, 3, 17), NONE) is False


def test_sample_receipts_are_not_shifted_by_the_production_holiday_list():
    holidays = load_holidays()
    samples = (
        (at("2026-01-01T15:00:00Z"), "gdpr", "access"),
        (at("2026-03-02T15:00:00Z"), "ccpa_cpra", "deletion"),
        (at("2026-03-02T15:00:00Z"), "ccpa_cpra", "opt_out"),
        (at("2026-06-01T15:00:00Z"), "pipeda", "access"),
    )
    for received, jurisdiction, request_type in samples:
        plain = compute_deadlines(received, jurisdiction, request_type, holidays=NONE)
        with_calendar = compute_deadlines(received, jurisdiction, request_type, holidays=holidays)
        assert plain.legal_due_on == with_calendar.legal_due_on
        assert plain.statutory_ack_due_on == with_calendar.statutory_ack_due_on
        assert plain.slo_due_on == with_calendar.slo_due_on
        assert plain.slo_ack_due_on == with_calendar.slo_ack_due_on


def test_company_closure_moves_internal_clocks_but_not_legal_ones():
    closure = date(2026, 11, 27)
    assert closure in load_company_closures()
    assert closure not in load_holidays()

    # Default calendar. Thanksgiving is skipped by both kinds of clock,
    # the Friday after it only by the internal ones.
    opt_out = compute_deadlines(at("2026-11-20T15:00:00Z"), "ccpa_cpra", "opt_out")
    assert opt_out.legal_due_on == date(2026, 12, 14)
    assert opt_out.slo_due_on == date(2026, 12, 1)
    access = compute_deadlines(at("2026-11-20T15:00:00Z"), "ccpa_cpra", "access")
    assert access.statutory_ack_due_on == date(2026, 12, 7)

    late = compute_deadlines(at("2026-11-24T15:00:00Z"), "ccpa_cpra", "access")
    assert late.slo_ack_due_on == date(2026, 12, 1)

    # Received 5 November: legal due 30 November. From 24 November the closure
    # leaves two working days (25 and 30 November), and from 23 November three.
    november = compute_deadlines(at("2026-11-05T15:00:00Z"), "ccpa_cpra", "opt_out")
    assert november.legal_due_on == date(2026, 11, 30)
    assert needs_escalation(november, date(2026, 11, 23)) is True
    assert needs_escalation(november, date(2026, 11, 23), load_holidays()) is False


def test_weekend_holidays_follow_gov_code_6701():
    holidays = load_holidays()
    closures = load_company_closures()
    assert date(2027, 7, 5) in holidays  # Sunday 4 July moves to Monday, § 6701(a)
    assert date(2028, 11, 10) in holidays  # Saturday 11 November moves to Friday, § 6701(b)

    # Every other Friday taken for a Saturday holiday is a company closure.
    for item in load_holiday_file()["holidays"]:
        if item["statutory_date"].weekday() == 5 and item["name"] != "Veterans Day":
            assert item["date"] in closures
            assert item["date"] not in holidays

    # 3 July 2026 moves the internal target but not the legal due date.
    opt_out = compute_deadlines(at("2026-06-26T15:00:00Z"), "ccpa_cpra", "opt_out")
    assert opt_out.legal_due_on == date(2026, 7, 17)
    assert opt_out.slo_due_on == date(2026, 7, 6)


def test_holiday_file_documents_known_dates_and_the_lunar_gap():
    holidays = load_holidays()
    assert date(2026, 1, 19) in holidays  # MLK Day
    assert date(2026, 7, 3) not in holidays  # Saturday holiday, company closure only
    assert date(2026, 7, 4) not in holidays
    assert date(2026, 9, 25) in holidays  # Native American Day
    assert date(2026, 10, 12) in holidays  # Columbus Day
    payload = load_holiday_file()
    names = {item["name"] for item in payload["not_scheduled"]}
    assert {"Lunar New Year", "Diwali", "Good Friday half-day"} <= names


def _legal(received: datetime, jurisdiction: str, request_type: str) -> date:
    return compute_deadlines(received, jurisdiction, request_type, holidays=NONE).legal_due_on
