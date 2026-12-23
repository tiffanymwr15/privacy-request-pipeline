"""Export the append-only audit log so a reviewer can take it out of the app.

The export is a read. It does not update or delete events. Payloads stay as
stored: hashes and counts, not requester contact details.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from dsr_pipeline.timeutil import format_utc, utc_now


def export_audit(
    conn: sqlite3.Connection, *, exported_at: datetime | None = None
) -> dict:
    rows = conn.execute(
        """
        SELECT audit_events.*, requests.external_ref
        FROM audit_events
        JOIN requests ON requests.id = audit_events.request_id
        ORDER BY audit_events.id
        """
    ).fetchall()
    events = []
    for row in rows:
        payload = json.loads(row["payload_json"]) if row["payload_json"] else None
        events.append(
            {
                "id": row["id"],
                "request_ref": row["external_ref"],
                "at": row["at"],
                "actor": row["actor"],
                "event_type": row["event_type"],
                "from_status": row["from_status"],
                "to_status": row["to_status"],
                "summary": row["summary"],
                "payload": payload,
                "payload_sha256": row["payload_sha256"],
            }
        )
    return {
        "exported_at": format_utc(exported_at or utc_now()),
        "event_count": len(events),
        "events": events,
    }


def write_audit_export(
    conn: sqlite3.Connection, path: Path, *, exported_at: datetime | None = None
) -> dict:
    payload = export_audit(conn, exported_at=exported_at)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload
