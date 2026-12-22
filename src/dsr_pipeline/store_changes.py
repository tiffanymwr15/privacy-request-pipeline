"""Recorded changes to the synthetic stores.

Deletion and opt-out write rows here instead of editing data/synthetic/.
Every connector read applies them, so a later search sees the result.
"""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from dsr_pipeline.connectors.base import StoreChange
from dsr_pipeline.models import STORE_CHANGES
from dsr_pipeline.timeutil import format_utc


def load_changes(conn: sqlite3.Connection) -> list[StoreChange]:
    return [
        StoreChange(
            store=row["store"],
            record_key=row["record_key"],
            change=row["change"],
            kept_fields=tuple(filter(None, (row["kept_fields"] or "").split(","))),
        )
        for row in conn.execute("SELECT * FROM store_changes ORDER BY id")
    ]


def record_change(
    conn: sqlite3.Connection,
    *,
    request_id: int,
    store: str,
    record_key: str,
    change: str,
    at: datetime,
    kept_fields: Sequence[str] = (),
) -> None:
    if change not in STORE_CHANGES:
        raise ValueError(f"unknown store change {change!r}")
    conn.execute(
        """
        INSERT INTO store_changes (
            request_id, store, record_key, change, kept_fields, changed_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            request_id,
            store,
            record_key,
            change,
            ",".join(kept_fields) or None,
            format_utc(at),
        ),
    )
