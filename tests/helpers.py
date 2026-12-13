"""Shared test data. Every person here is synthetic."""

from datetime import datetime, timezone

from dsr_pipeline.intake import create_request
from dsr_pipeline.requests import list_events

NOW = datetime(2026, 3, 2, 15, 0, tzinfo=timezone.utc)
ALEX = "alex.rivera@fabledesk.example"
ALEX_ACCOUNT = "FD-10042"


def make_request(conn, **overrides) -> int:
    fields = {
        "request_type": "access",
        "jurisdiction": "ccpa_cpra",
        "email": ALEX,
        "name": "Alex Rivera (synthetic)",
        "owner": "pat",
        "actor": "sam",
        "now": NOW,
    }
    return create_request(conn, **(fields | overrides))


def events(conn, request_id):
    return list_events(conn, request_id)


def force_status(conn, request_id, status, identity_status=None) -> None:
    """Put a request in a state directly, to test what can happen from there."""

    conn.execute("UPDATE requests SET status = ? WHERE id = ?", (status, request_id))
    if identity_status:
        conn.execute(
            "UPDATE requests SET identity_status = ? WHERE id = ?", (identity_status, request_id)
        )
    conn.commit()


def add_letter(conn, request_id, letter_type, approval_status, *, sent) -> None:
    stamp = "2026-03-02T15:00:00Z"
    conn.execute(
        """
        INSERT INTO communications (
            request_id, type, template_or_model, body, approval_status, sent_at, created_at
        )
        VALUES (?, ?, 'test', 'Test letter.', ?, ?, ?)
        """,
        (request_id, letter_type, approval_status, stamp if sent else None, stamp),
    )
    conn.commit()
