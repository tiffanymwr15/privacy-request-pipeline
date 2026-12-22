"""Shared test data. Every person here is synthetic."""

from datetime import datetime, timezone

from dsr_pipeline.discovery import run_discovery
from dsr_pipeline.intake import create_request
from dsr_pipeline.requests import list_events

NOW = datetime(2026, 3, 2, 15, 0, tzinfo=timezone.utc)
ALEX = "alex.rivera@fabledesk.example"
ALEX_ACCOUNT = "FD-10042"

# Synthetic people used by the fulfillment tests: (email, account number).
MORGAN = ("morgan.ellis@fabledesk.example", "FD-10046")  # open ticket
AVERY = ("avery.shah@fabledesk.example", "FD-10047")  # fraud signal
CASEY = ("casey.moreno@fabledesk.example", "FD-10049")  # only an account and an open ticket
LANE = "lane.prospect@fabledesk.example"  # marketing list only, no account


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


def reviewed(conn, request_type="access", person=(ALEX, ALEX_ACCOUNT), **overrides) -> int:
    """A request that passed identity, was searched, and is waiting for review."""

    email, number = person
    fields = {"request_type": request_type, "email": email, "name": "Test Person (synthetic)"}
    if request_type != "opt_out":
        fields["account_number"] = number
    request_id = make_request(conn, **(fields | overrides))
    run_discovery(conn, request_id, actor="sam", at=NOW)
    return request_id


def events(conn, request_id):
    return list_events(conn, request_id)


def event_types(conn, request_id) -> list[str]:
    return [row["event_type"] for row in list_events(conn, request_id)]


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
