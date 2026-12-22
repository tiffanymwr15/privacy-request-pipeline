"""Schema smoke test: tables exist, and the audit log rejects changes."""

import hashlib
import sqlite3
from datetime import datetime, timezone

import pytest

from dsr_pipeline.audit import append_event
from dsr_pipeline.db import SCHEMA_VERSION, connect, init_db


def test_init_db_is_repeatable_and_records_the_schema_version():
    conn = connect()
    init_db(conn)
    init_db(conn)
    version = conn.execute("SELECT version FROM schema_meta WHERE id = 1").fetchone()
    assert version["version"] == SCHEMA_VERSION
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "requests",
        "audit_events",
        "identity_checks",
        "discoveries",
        "fulfillment_actions",
        "communications",
        "exemptions_applied",
        "store_changes",
    } <= tables


def test_an_old_database_is_refused_with_a_clear_message():
    conn = connect()
    init_db(conn)
    conn.execute("UPDATE schema_meta SET version = ?", (SCHEMA_VERSION - 1,))
    conn.commit()
    with pytest.raises(RuntimeError, match="delete the file"):
        init_db(conn)


def test_illegal_status_is_rejected():
    conn = connect()
    init_db(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_request(conn, status="not-a-status")


def test_audit_events_are_insert_only():
    conn = connect()
    init_db(conn)
    request_id = _insert_request(conn)
    event_id = append_event(
        conn,
        request_id=request_id,
        at=datetime(2026, 3, 2, 15, 0, tzinfo=timezone.utc),
        actor="system",
        event_type="request_received",
        from_status=None,
        to_status="received",
        summary="Request received.",
        payload={"source": "test"},
    )
    row = conn.execute(
        "SELECT payload_json, payload_sha256, at FROM audit_events WHERE id = ?",
        (event_id,),
    ).fetchone()
    assert row["at"] == "2026-03-02T15:00:00Z"
    assert row["payload_json"] == '{"source":"test"}'
    assert row["payload_sha256"] == hashlib.sha256(b'{"source":"test"}').hexdigest()
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute(
            "UPDATE audit_events SET summary = 'changed' WHERE id = ?",
            (event_id,),
        )
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_events WHERE id = ?", (event_id,))
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute(
            """
            INSERT OR REPLACE INTO audit_events (
                id, request_id, at, actor, event_type, summary, payload_sha256
            )
            VALUES (?, ?, '2026-03-02T15:00:00Z', 'system', 'request_received', 'changed', '')
            """,
            (event_id, request_id),
        )
    conn.rollback()
    kept = conn.execute(
        "SELECT summary FROM audit_events WHERE id = ?", (event_id,)
    ).fetchone()
    assert kept["summary"] == "Request received."
    remaining = conn.execute("SELECT COUNT(*) AS n FROM audit_events").fetchone()
    assert remaining["n"] == 1


def _insert_request(conn: sqlite3.Connection, *, status: str = "received") -> int:
    cursor = conn.execute(
        """
        INSERT INTO requests (
            external_ref, request_type, jurisdiction, requester_email,
            requester_name, owner, received_at, status, legal_due_at, slo_due_at,
            slo_ack_due_at, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "FD-DSR-TEST-1",
            "access",
            "gdpr",
            "alex.rivera@fabledesk.example",
            "Alex Rivera (synthetic)",
            "privacy-ops",
            "2026-03-02T15:00:00Z",
            status,
            "2026-04-02T03:59:59Z",
            "2026-03-28T03:59:59Z",
            "2026-03-05T04:59:59Z",
            "2026-03-02T15:00:00Z",
            "2026-03-02T15:00:00Z",
        ),
    )
    return int(cursor.lastrowid)
