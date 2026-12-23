"""Look up requests, and change who owns one."""

import sqlite3
from datetime import datetime

from dsr_pipeline.audit import append_event
from dsr_pipeline.db import transaction
from dsr_pipeline.timeutil import format_utc


class RequestNotFound(LookupError):
    """No request has that id or reference."""


def get_request(conn: sqlite3.Connection, request_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
    if row is None:
        raise RequestNotFound(f"no request with id {request_id}")
    return row


def find_by_ref(conn: sqlite3.Connection, external_ref: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM requests WHERE external_ref = ?", (external_ref.strip().upper(),)
    ).fetchone()
    if row is None:
        raise RequestNotFound(f"no request {external_ref!r}")
    return row


def list_requests(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM requests ORDER BY legal_due_at, id").fetchall()


def list_events(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM audit_events WHERE request_id = ? ORDER BY id", (request_id,)
    ).fetchall()


def list_all_events(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM audit_events ORDER BY id").fetchall()


def list_discoveries(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM discoveries WHERE request_id = ? ORDER BY id", (request_id,)
    ).fetchall()


def change_owner(
    conn: sqlite3.Connection, request_id: int, new_owner: str, *, actor: str, at: datetime
) -> None:
    owner = new_owner.strip()
    if not owner:
        raise ValueError("owner is required")
    with transaction(conn):
        request = get_request(conn, request_id)
        if request["status"] == "closed":
            raise ValueError("a closed request keeps its owner")
        if request["owner"] == owner:
            return
        conn.execute(
            "UPDATE requests SET owner = ?, updated_at = ? WHERE id = ?",
            (owner, format_utc(at), request_id),
        )
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=actor,
            event_type="owner_changed",
            summary=f"Owner changed from {request['owner']} to {owner}.",
            payload={"from_owner": request["owner"], "to_owner": owner},
        )
