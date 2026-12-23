"""Aging, SLO, and dashboard figures for the request queue.

Legal due, internal due, and days remaining stay separate. A request can miss
an internal target and still be inside the legal deadline. Templates and the
CLI only display what this module returns.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from dsr_pipeline.deadlines import (
    compute_deadlines,
    is_deemed_refusal,
    needs_escalation,
)
from dsr_pipeline.display import display_zone, request_dates
from dsr_pipeline.jurisdictions import load_slo
from dsr_pipeline.requests import list_requests
from dsr_pipeline.timeutil import as_utc, parse_utc

# The first seed request is the hand-check case: CCPA/CPRA access received
# 21 days before the as-of date. Receipt plus 45 calendar days is 24 days left.
HAND_CHECK_REF_INDEX = 1
HAND_CHECK_RECEIVED_DAYS_BEFORE = 21
HAND_CHECK_DAYS_LEFT = 24


@dataclass(frozen=True)
class RequestMetric:
    ref: str
    request_type: str
    jurisdiction: str
    status: str
    owner: str
    requester_name: str
    received_on: date
    legal_due_on: date
    slo_due_on: date
    slo_ack_due_on: date
    days_left: int
    closed: bool
    outcome: str | None
    ack_slo_breached: bool
    completion_slo_breached: bool
    slo_missed_inside_legal: bool
    privacy_lead_escalated: bool
    deadline_escalated: bool
    deemed_refusal: bool
    extended: bool


def as_of_moment(value: date | datetime | None = None) -> datetime:
    """Noon UTC on the as-of date, or the given instant, or now."""

    if value is None:
        from dsr_pipeline.timeutil import utc_now

        return utc_now()
    if isinstance(value, datetime):
        return as_utc(value)
    return datetime(value.year, value.month, value.day, 12, 0, tzinfo=timezone.utc)


def parse_as_of(text: str | None) -> datetime | None:
    if not text:
        return None
    cleaned = text.strip()
    if len(cleaned) == 10:
        day = date.fromisoformat(cleaned)
        return as_of_moment(day)
    return as_of_moment(parse_utc(cleaned) if cleaned.endswith("Z") else datetime.fromisoformat(cleaned))


def request_metrics(
    conn: sqlite3.Connection, *, as_of: datetime | None = None
) -> list[RequestMetric]:
    moment = as_of_moment(as_of)
    return [_metric(conn, row, moment) for row in list_requests(conn)]


def dashboard_payload(
    conn: sqlite3.Connection, *, as_of: datetime | None = None
) -> dict:
    moment = as_of_moment(as_of)
    rows = request_metrics(conn, as_of=moment)
    as_of_on = moment.astimezone(display_zone()).date()
    ack_breaches = [row for row in rows if row.ack_slo_breached]
    completion_breaches = [row for row in rows if row.completion_slo_breached]
    privacy_lead = [row for row in rows if row.privacy_lead_escalated]
    deadline_escalated = [row for row in rows if row.deadline_escalated and not row.closed]
    return {
        "as_of": as_of_on.isoformat(),
        "request_count": len(rows),
        "open_count": sum(1 for row in rows if not row.closed),
        "closed_count": sum(1 for row in rows if row.closed),
        "ack_slo_breaches": [_public(row) for row in ack_breaches],
        "completion_slo_breaches": [_public(row) for row in completion_breaches],
        "privacy_lead_escalations": [_public(row) for row in privacy_lead],
        "deadline_escalations": [_public(row) for row in deadline_escalated],
        "deemed_refusals": [_public(row) for row in rows if row.deemed_refusal],
        "slo_missed_inside_legal": [
            _public(row) for row in rows if row.slo_missed_inside_legal
        ],
        "by_status": dict(Counter(row.status for row in rows)),
        "by_type": dict(Counter(row.request_type for row in rows)),
        "by_jurisdiction": dict(Counter(row.jurisdiction for row in rows)),
        "aging": _aging(rows),
        "on_time": _on_time(rows),
        "hand_check": _hand_check(rows, as_of_on),
        "requests": [_public(row) for row in rows],
    }


def format_report(payload: dict) -> str:
    """Plain-text aging and metrics report."""

    lines = [
        "Fabledesk privacy request report",
        f"As of {payload['as_of']} (America/New_York).",
        "Synthetic data only.",
        "",
        f"Requests: {payload['request_count']}  open: {payload['open_count']}  closed: {payload['closed_count']}",
        "",
        "By status",
    ]
    for key, count in sorted(payload["by_status"].items()):
        lines.append(f"  {key:<20} {count}")
    lines += ["", "By type"]
    for key, count in sorted(payload["by_type"].items()):
        lines.append(f"  {key:<20} {count}")
    lines += ["", "By law"]
    for key, count in sorted(payload["by_jurisdiction"].items()):
        lines.append(f"  {key:<20} {count}")
    lines += ["", "Aging of open requests (days left on the legal due date)"]
    for bucket, count in payload["aging"].items():
        lines.append(f"  {bucket:<20} {count}")
    on_time = payload["on_time"]
    lines += [
        "",
        "Internal completion SLO (access and deletion)",
        f"  closed inside the buffer: {on_time['met']} of {on_time['closed']}",
        f"  rate: {on_time['percent']}%  target: {on_time['target']}%",
        "",
        f"Acknowledgment SLO breaches: {len(payload['ack_slo_breaches'])}",
    ]
    for row in payload["ack_slo_breaches"]:
        lines.append(f"  {row['ref']}  {row['status']}  ack due {row['slo_ack_due_on']}")
    lines += ["", f"Completion SLO breaches: {len(payload['completion_slo_breaches'])}"]
    for row in payload["completion_slo_breaches"]:
        inside = "  still inside the legal deadline" if row["slo_missed_inside_legal"] else ""
        lines.append(
            f"  {row['ref']}  internal due {row['slo_due_on']}  legal due {row['legal_due_on']}{inside}"
        )
    lines += ["", f"Privacy-lead escalations: {len(payload['privacy_lead_escalations'])}"]
    for row in payload["privacy_lead_escalations"]:
        lines.append(f"  {row['ref']}  {row['request_type']}  {row['status']}")
    lines += ["", f"Deadline escalations still open: {len(payload['deadline_escalations'])}"]
    for row in payload["deadline_escalations"]:
        lines.append(f"  {row['ref']}  {row['days_left']} days left")
    if payload["deemed_refusals"]:
        lines += ["", f"PIPEDA deemed refusals: {len(payload['deemed_refusals'])}"]
        for row in payload["deemed_refusals"]:
            lines.append(f"  {row['ref']}  legal due {row['legal_due_on']}")
    hand = payload["hand_check"]
    if hand:
        lines += [
            "",
            "Hand check",
            f"  {hand['ref']} received {hand['received_on']}, legal due {hand['legal_due_on']}, "
            f"{hand['days_left']} days left.",
            f"  {hand['note']}",
        ]
    lines += ["", "Queue"]
    layout = "{:<14} {:<10} {:<11} {:<18} {:<12} {:<12} {}"
    lines.append(
        layout.format("Reference", "Type", "Law", "Status", "Legal due", "Internal", "Days left")
    )
    for row in payload["requests"]:
        left = "closed" if row["closed"] else str(row["days_left"])
        lines.append(
            layout.format(
                row["ref"],
                row["request_type"],
                row["jurisdiction"],
                row["status"],
                row["legal_due_on"],
                row["slo_due_on"],
                left,
            )
        )
    return "\n".join(lines) + "\n"


def _metric(conn: sqlite3.Connection, row: sqlite3.Row, as_of: datetime) -> RequestMetric:
    dates = request_dates(row, now=as_of)
    as_of_on = as_of.astimezone(display_zone()).date()
    closed = row["status"] == "closed"
    closed_on = (
        parse_utc(row["closed_at"]).astimezone(display_zone()).date()
        if row["closed_at"]
        else None
    )
    clocks = compute_deadlines(
        parse_utc(row["received_at"]),
        row["jurisdiction"],
        row["request_type"],
        extension_applied=bool(row["extended_due_at"]),
    )
    ack_sent_on = _ack_sent_on(conn, row["id"])
    ack_breached = _ack_slo_breached(dates.slo_ack_due_on, ack_sent_on, as_of_on, closed_on)
    completion_breached = clocks.internal_slo_missed(as_of=as_of_on, closed_on=closed_on)
    still_legal = (not closed) and dates.days_left >= 0
    return RequestMetric(
        ref=row["external_ref"],
        request_type=row["request_type"],
        jurisdiction=row["jurisdiction"],
        status=row["status"],
        owner=row["owner"],
        requester_name=row["requester_name"],
        received_on=dates.received_on,
        legal_due_on=dates.legal_due_on,
        slo_due_on=dates.slo_due_on,
        slo_ack_due_on=dates.slo_ack_due_on,
        days_left=dates.days_left,
        closed=closed,
        outcome=row["outcome"],
        ack_slo_breached=ack_breached,
        completion_slo_breached=completion_breached,
        slo_missed_inside_legal=completion_breached and still_legal,
        privacy_lead_escalated=bool(row["escalated"]) and not closed,
        deadline_escalated=(not closed) and needs_escalation(clocks, as_of_on),
        deemed_refusal=(not closed) and is_deemed_refusal(clocks, as_of_on),
        extended=bool(row["extended_due_at"]),
    )


def _ack_sent_on(conn: sqlite3.Connection, request_id: int) -> date | None:
    row = conn.execute(
        """
        SELECT sent_at FROM communications
        WHERE request_id = ? AND type = 'acknowledgment'
          AND approval_status = 'approved' AND sent_at IS NOT NULL
        ORDER BY id LIMIT 1
        """,
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    return parse_utc(row["sent_at"]).astimezone(display_zone()).date()


def _ack_slo_breached(
    slo_ack_due_on: date, sent_on: date | None, as_of_on: date, closed_on: date | None
) -> bool:
    if sent_on is not None:
        return sent_on > slo_ack_due_on
    judged = closed_on if closed_on is not None else as_of_on
    return judged > slo_ack_due_on


def _aging(rows: list[RequestMetric]) -> dict[str, int]:
    buckets = {
        "overdue": 0,
        "0-7 days": 0,
        "8-14 days": 0,
        "15-30 days": 0,
        "31+ days": 0,
    }
    for row in rows:
        if row.closed:
            continue
        if row.days_left < 0:
            buckets["overdue"] += 1
        elif row.days_left <= 7:
            buckets["0-7 days"] += 1
        elif row.days_left <= 14:
            buckets["8-14 days"] += 1
        elif row.days_left <= 30:
            buckets["15-30 days"] += 1
        else:
            buckets["31+ days"] += 1
    return buckets


def _on_time(rows: list[RequestMetric]) -> dict[str, int | float]:
    closed = [
        row
        for row in rows
        if row.closed and row.request_type in ("access", "deletion")
    ]
    met = sum(1 for row in closed if not row.completion_slo_breached)
    percent = round(100 * met / len(closed), 1) if closed else 0.0
    return {
        "closed": len(closed),
        "met": met,
        "percent": percent,
        "target": load_slo().on_time_target_percent,
    }


def _hand_check(rows: list[RequestMetric], as_of_on: date) -> dict | None:
    if not rows:
        return None
    first = next((row for row in rows if row.ref.endswith(f"-{HAND_CHECK_REF_INDEX:04d}")), rows[0])
    expected_received = as_of_on - timedelta(days=HAND_CHECK_RECEIVED_DAYS_BEFORE)
    note = (
        "CCPA/CPRA access: receipt date is day 0, legal due is 45 calendar days later. "
        f"Received {HAND_CHECK_RECEIVED_DAYS_BEFORE} days before the as-of date leaves "
        f"{HAND_CHECK_DAYS_LEFT} days."
    )
    return {
        "ref": first.ref,
        "received_on": first.received_on.isoformat(),
        "legal_due_on": first.legal_due_on.isoformat(),
        "days_left": first.days_left,
        "expected_days_left": HAND_CHECK_DAYS_LEFT,
        "matches": (
            first.request_type == "access"
            and first.jurisdiction == "ccpa_cpra"
            and first.received_on == expected_received
            and first.days_left == HAND_CHECK_DAYS_LEFT
        ),
        "note": note,
    }


def _public(row: RequestMetric) -> dict:
    return {
        "ref": row.ref,
        "request_type": row.request_type,
        "jurisdiction": row.jurisdiction,
        "status": row.status,
        "owner": row.owner,
        "requester_name": row.requester_name,
        "received_on": row.received_on.isoformat(),
        "legal_due_on": row.legal_due_on.isoformat(),
        "slo_due_on": row.slo_due_on.isoformat(),
        "slo_ack_due_on": row.slo_ack_due_on.isoformat(),
        "days_left": row.days_left,
        "closed": row.closed,
        "outcome": row.outcome,
        "ack_slo_breached": row.ack_slo_breached,
        "completion_slo_breached": row.completion_slo_breached,
        "slo_missed_inside_legal": row.slo_missed_inside_legal,
        "privacy_lead_escalated": row.privacy_lead_escalated,
        "deadline_escalated": row.deadline_escalated,
        "deemed_refusal": row.deemed_refusal,
        "extended": row.extended,
    }
