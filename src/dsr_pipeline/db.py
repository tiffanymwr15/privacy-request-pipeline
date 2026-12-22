"""SQLite schema for the request pipeline.

``init_db`` is the schema. There is no separate migration history yet
because runtime databases are disposable: regenerate them from the seed
files, do not hand-edit a ``*.db`` file.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from dsr_pipeline.models import (
    APPROVAL_STATUSES,
    EXTENSION_STATUSES,
    FULFILLMENT_ACTIONS,
    IDENTITY_RESULTS,
    IDENTITY_STATUSES,
    JURISDICTIONS,
    LETTER_TYPES,
    OUTCOMES,
    REQUEST_TYPES,
    STATUSES,
    STORE_CHANGES,
)
from dsr_pipeline.paths import repo_root


# 2: requests.owner.
# 3: store_changes; communications.drafted_by and reason.
SCHEMA_VERSION = 3


def _quoted(values: tuple[str, ...]) -> str:
    rendered: list[str] = []
    for value in values:
        if not value.replace("_", "").isalnum():
            raise ValueError(f"unsafe SQL token {value!r}")
        rendered.append("'" + value + "'")
    return ", ".join(rendered)


SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL
);

INSERT INTO schema_meta (id, version)
SELECT 1, {SCHEMA_VERSION}
WHERE NOT EXISTS (SELECT 1 FROM schema_meta WHERE id = 1);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    external_ref TEXT NOT NULL UNIQUE,
    request_type TEXT NOT NULL CHECK (request_type IN ({_quoted(REQUEST_TYPES)})),
    jurisdiction TEXT NOT NULL CHECK (jurisdiction IN ({_quoted(JURISDICTIONS)})),
    requester_email TEXT NOT NULL,
    requester_name TEXT NOT NULL,
    region_hint TEXT,
    owner TEXT NOT NULL CHECK (trim(owner) <> ''),
    received_at TEXT NOT NULL,
    identity_status TEXT NOT NULL DEFAULT 'pending' CHECK (identity_status IN ({_quoted(IDENTITY_STATUSES)})),
    status TEXT NOT NULL CHECK (status IN ({_quoted(STATUSES)})),
    legal_due_at TEXT NOT NULL,
    extended_due_at TEXT,
    ack_due_at TEXT,
    slo_due_at TEXT NOT NULL,
    slo_ack_due_at TEXT NOT NULL,
    extension_status TEXT NOT NULL DEFAULT 'none' CHECK (extension_status IN ({_quoted(EXTENSION_STATUSES)})),
    extension_reason TEXT,
    escalated INTEGER NOT NULL DEFAULT 0 CHECK (escalated IN (0, 1)),
    closed_at TEXT,
    outcome TEXT CHECK (outcome IS NULL OR outcome IN ({_quoted(OUTCOMES)})),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    summary TEXT NOT NULL,
    payload_json TEXT,
    payload_sha256 TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

-- INSERT OR REPLACE removes the old row without firing the delete trigger,
-- so an insert that reuses an existing id has to be rejected here.
CREATE TRIGGER IF NOT EXISTS audit_events_no_replace
BEFORE INSERT ON audit_events
WHEN EXISTS (SELECT 1 FROM audit_events WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TABLE IF NOT EXISTS identity_checks (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    method TEXT NOT NULL,
    fields_used TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ({_quoted(IDENTITY_RESULTS)})),
    notes TEXT,
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS discoveries (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    store TEXT NOT NULL,
    record_key TEXT NOT NULL,
    category TEXT NOT NULL,
    excerpt TEXT,
    found_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fulfillment_actions (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    store TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ({_quoted(FULFILLMENT_ACTIONS)})),
    exemption_code TEXT,
    result TEXT NOT NULL,
    acted_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS communications (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    type TEXT NOT NULL CHECK (type IN ({_quoted(LETTER_TYPES)})),
    template_or_model TEXT NOT NULL,
    body TEXT NOT NULL,
    reason TEXT,
    approval_status TEXT NOT NULL CHECK (approval_status IN ({_quoted(APPROVAL_STATUSES)})),
    drafted_by TEXT,
    approved_by TEXT,
    approved_at TEXT,
    outbox_path TEXT,
    sent_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exemptions_applied (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    rule_id TEXT NOT NULL,
    store TEXT NOT NULL,
    rationale TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    decided_at TEXT NOT NULL
);

-- The synthetic files are committed fixtures. Deletion and opt-out are applied
-- here, and the connectors read the files through these rows.
CREATE TABLE IF NOT EXISTS store_changes (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    store TEXT NOT NULL,
    record_key TEXT NOT NULL,
    change TEXT NOT NULL CHECK (change IN ({_quoted(STORE_CHANGES)})),
    kept_fields TEXT,
    changed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);
CREATE INDEX IF NOT EXISTS idx_requests_jurisdiction ON requests(jurisdiction);
CREATE INDEX IF NOT EXISTS idx_audit_events_request ON audit_events(request_id);
"""


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def default_db_path() -> Path:
    return repo_root() / "dsr.db"


def open_db(path: str | Path) -> sqlite3.Connection:
    """Connect and make sure the schema is there."""

    conn = connect(path)
    try:
        init_db(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    found = conn.execute("SELECT version FROM schema_meta WHERE id = 1").fetchone()[0]
    if found != SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema is version {found}, this code needs {SCHEMA_VERSION}. "
            "Runtime databases are disposable: delete the file and create it again."
        )


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """All or nothing. A nested call joins the transaction already open.

    A request row, its status change, and its audit event are saved together
    or not at all.
    """

    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
