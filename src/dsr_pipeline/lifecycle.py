"""Request states and the only function that changes them.

The ``acknowledged`` state is optional. Identity is checked during intake, so a
request can be past that point before an acknowledgment letter is approved.
Whether the acknowledgment went out on time is judged from the letter itself,
not from this state.

Extension, escalation, SLO breach, and deemed refusal are flags, not states.
"""

import sqlite3
from datetime import datetime
from typing import Any

from dsr_pipeline.audit import append_event
from dsr_pipeline.db import transaction
from dsr_pipeline.models import CLOSING_LETTER_TYPES, OUTCOMES, STATUSES
from dsr_pipeline.requests import get_request
from dsr_pipeline.timeutil import format_utc

TRANSITIONS: dict[str, frozenset[str]] = {
    # received -> discovery is the opt-out path, which has no identity check.
    "received": frozenset({"acknowledged", "identity_pending", "discovery", "closed"}),
    "acknowledged": frozenset({"identity_pending", "discovery", "closed"}),
    "identity_pending": frozenset({"identity_verified", "identity_failed", "closed"}),
    # A failed check can be retried, or the request can be denied and closed.
    "identity_failed": frozenset({"identity_pending", "closed"}),
    "identity_verified": frozenset({"discovery", "closed"}),
    "discovery": frozenset({"pending_review", "closed"}),
    "pending_review": frozenset({"fulfilling", "closed"}),
    "fulfilling": frozenset({"closed"}),
    "closed": frozenset(),
}

# A requester can withdraw at any point. Other outcomes depend on the state.
_OUTCOMES_FROM: dict[str, frozenset[str]] = {
    "identity_failed": frozenset({"denied"}),
    "pending_review": frozenset({"denied"}),
    "fulfilling": frozenset({"fulfilled", "partially_fulfilled"}),
}


class IllegalTransition(ValueError):
    """The requested state change is not allowed."""


def transition(
    conn: sqlite3.Connection,
    request_id: int,
    to_status: str,
    *,
    actor: str,
    at: datetime,
    summary: str,
    event_type: str = "status_changed",
    payload: dict[str, Any] | None = None,
    outcome: str | None = None,
    no_letter_reason: str | None = None,
) -> None:
    """Move a request to ``to_status`` and write the matching audit event."""

    if to_status not in STATUSES:
        raise IllegalTransition(f"unknown status {to_status!r}")
    with transaction(conn):
        request = get_request(conn, request_id)
        from_status = request["status"]
        if to_status not in TRANSITIONS[from_status]:
            raise IllegalTransition(f"{from_status} cannot move to {to_status}")
        if to_status == "identity_verified" and request["identity_status"] != "verified":
            raise IllegalTransition("identity has not been verified")
        if to_status == "discovery" and request["identity_status"] not in (
            "verified",
            "not_required",
        ):
            raise IllegalTransition("discovery needs a verified identity")

        details = dict(payload or {})
        if to_status == "closed":
            reason = (no_letter_reason or "").strip()
            _check_closing(conn, request, outcome, reason)
            details["outcome"] = outcome
            if reason:
                details["no_letter_reason"] = reason
        elif outcome is not None or no_letter_reason is not None:
            raise ValueError("outcome and no_letter_reason apply only when closing")

        stamp = format_utc(at)
        conn.execute(
            """
            UPDATE requests
            SET status = ?, updated_at = ?, outcome = ?, closed_at = ?
            WHERE id = ?
            """,
            (to_status, stamp, outcome, stamp if to_status == "closed" else None, request_id),
        )
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=actor,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            summary=summary,
            payload=details or None,
        )


def _check_closing(
    conn: sqlite3.Connection, request: sqlite3.Row, outcome: str | None, reason: str
) -> None:
    if outcome not in OUTCOMES:
        raise IllegalTransition(f"closing needs an outcome from {OUTCOMES}")
    allowed = _OUTCOMES_FROM.get(request["status"], frozenset()) | {"withdrawn"}
    if outcome not in allowed:
        raise IllegalTransition(f"{request['status']} cannot close as {outcome}")
    if _closing_letter_sent(conn, request["id"]):
        return
    if outcome == "denied":
        raise IllegalTransition("a denial needs an approved letter with the reasons")
    if not reason:
        raise IllegalTransition("closing needs a sent letter or a reason no letter is needed")


def _closing_letter_sent(conn: sqlite3.Connection, request_id: int) -> bool:
    marks = ", ".join("?" for _ in CLOSING_LETTER_TYPES)
    row = conn.execute(
        f"""
        SELECT 1 FROM communications
        WHERE request_id = ? AND type IN ({marks})
          AND approval_status = 'approved' AND sent_at IS NOT NULL
        """,
        (request_id, *CLOSING_LETTER_TYPES),
    ).fetchone()
    return row is not None
