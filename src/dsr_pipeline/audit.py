"""Append-only audit events.

Insert is the only write. Do not add an update or a delete function.
The database also rejects both with triggers, and rejects an insert that
would replace an existing event.
"""

import hashlib
import json
import sqlite3
from datetime import datetime
from typing import Any

from dsr_pipeline.timeutil import format_utc


def append_event(
    conn: sqlite3.Connection,
    *,
    request_id: int,
    at: datetime,
    actor: str,
    event_type: str,
    summary: str,
    from_status: str | None = None,
    to_status: str | None = None,
    payload: dict[str, Any] | None = None,
) -> int:
    if not actor.strip():
        raise ValueError("actor is required")
    if not event_type.strip():
        raise ValueError("event_type is required")
    if not summary.strip():
        raise ValueError("summary is required")
    payload_json = None
    if payload is not None:
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256((payload_json or "").encode("utf-8")).hexdigest()
    cursor = conn.execute(
        """
        INSERT INTO audit_events (
            request_id, at, actor, event_type, from_status, to_status,
            summary, payload_json, payload_sha256
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request_id,
            format_utc(at),
            actor,
            event_type,
            from_status,
            to_status,
            summary,
            payload_json,
            digest,
        ),
    )
    return int(cursor.lastrowid)
