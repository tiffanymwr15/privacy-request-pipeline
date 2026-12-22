"""Search every store for one requester and save what was found."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from dsr_pipeline.connectors import ALL_CONNECTORS, Identity, RecordHit, StoreChange
from dsr_pipeline.db import transaction
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.lifecycle import transition
from dsr_pipeline.requests import get_request
from dsr_pipeline.store_changes import load_changes
from dsr_pipeline.timeutil import format_utc
from dsr_pipeline.verification import account_number_for


class DiscoveryError(RuntimeError):
    """A store could not be searched, so the search is not complete."""


def find_records(
    identity: Identity, changes: Sequence[StoreChange] = ()
) -> dict[str, list[RecordHit]]:
    """Hits by store. Every store is listed, including stores with no hits."""

    inventory = load_inventory()
    found: dict[str, list[RecordHit]] = {}
    for connector_type in ALL_CONNECTORS:
        try:
            found[connector_type.store_id] = connector_type(inventory, changes).discover(identity)
        except Exception as exc:
            raise DiscoveryError(f"could not search the {connector_type.store_id} store") from exc
    return found


def run_discovery(
    conn: sqlite3.Connection, request_id: int, *, actor: str, at: datetime
) -> dict[str, int]:
    """Search all four stores, save the hits, and move to review.

    If any store fails, nothing is saved and the request stays where it was.
    A partial search must not look like a finished one. Finding nothing is a
    finished search, and the requester still gets a response.
    """

    with transaction(conn):
        transition(conn, request_id, "discovery", actor=actor, at=at, summary="Discovery started.")
        request = get_request(conn, request_id)
        email = request["requester_email"]
        verified = request["identity_status"] == "verified"
        changes = load_changes(conn)
        number = account_number_for(email, changes) if verified else None
        found = find_records(Identity(email, number), changes)
        for hits in found.values():
            for hit in hits:
                conn.execute(
                    """
                    INSERT INTO discoveries (
                        request_id, store, record_key, category, excerpt, found_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        hit.store,
                        hit.record_key,
                        ",".join(hit.categories),
                        hit.excerpt,
                        format_utc(at),
                    ),
                )
        counts = {store: len(hits) for store, hits in found.items()}
        inventory = load_inventory()
        phi_stores = [store for store in inventory.phi_store_ids() if counts.get(store)]
        summary = f"Searched {len(counts)} stores. Records found: {sum(counts.values())}."
        if phi_stores:
            names = ", ".join(inventory.store(store).name for store in phi_stores)
            summary += f" May contain PHI: {names}."
        transition(
            conn,
            request_id,
            "pending_review",
            actor="system",
            at=at,
            event_type="discovery_completed",
            summary=summary,
            payload={"records_by_store": counts, "phi_possible": phi_stores},
        )
        return counts
