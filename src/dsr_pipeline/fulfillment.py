"""Fulfill a reviewed request, then close it.

Access builds a package in the outbox. Deletion applies the written exemption
rules. Opt-out sets the sale and share flags and logs which recipients would
be told. Each one moves the request from ``pending_review`` to ``fulfilling``,
except a deletion where every record is kept, which waits for a denial letter.

Nothing here writes to data/synthetic/. Changes go to ``store_changes``.
"""

import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from dsr_pipeline.audit import append_event
from dsr_pipeline.connectors import ALL_CONNECTORS, Connector
from dsr_pipeline.db import transaction
from dsr_pipeline.display import label, request_dates
from dsr_pipeline.exemptions import PersonRecords, Proposal, load_rules, propose
from dsr_pipeline.inventory import Inventory, load_inventory
from dsr_pipeline.lifecycle import IllegalTransition, transition
from dsr_pipeline.requests import get_request, list_discoveries
from dsr_pipeline.store_changes import load_changes, record_change
from dsr_pipeline.timeutil import format_utc

RULINGS = ("delete", "retain")


@dataclass(frozen=True)
class DeletionResult:
    """``status`` is needs_decision, fulfilled, partially_fulfilled, or denied."""

    status: str
    deleted: int
    retained: int
    waiting: tuple[Proposal, ...] = ()


def fulfill_access(
    conn: sqlite3.Connection, request_id: int, *, actor: str, at: datetime, outbox: Path
) -> Path:
    """Write the access package and return its folder."""

    with transaction(conn):
        request = _ready(conn, request_id, "access")
        inventory = load_inventory()
        person = person_records(conn, request_id, inventory)
        package = _access_package(request, inventory, person, at)
        folder = outbox / "packages" / request["external_ref"]
        folder.mkdir(parents=True, exist_ok=True)
        package_json = json.dumps(package, indent=2, ensure_ascii=False) + "\n"
        (folder / "access-package.json").write_text(package_json, encoding="utf-8")
        (folder / "summary.md").write_text(_summary(package), encoding="utf-8")

        counts = {store: len(records) for store, records in person.items() if records}
        for store, count in counts.items():
            for _ in range(count):
                _action(conn, request_id, store, "export", "added to the package", at)
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=actor,
            event_type="access_package_built",
            summary=f"Access package built with {sum(counts.values())} records.",
            payload={
                "records_by_store": counts,
                "package_sha256": hashlib.sha256(package_json.encode("utf-8")).hexdigest(),
            },
        )
        transition(
            conn, request_id, "fulfilling", actor=actor, at=at, summary="Access package ready."
        )
        return folder


def fulfill_deletion(
    conn: sqlite3.Connection,
    request_id: int,
    *,
    actor: str,
    at: datetime,
    rulings: Mapping[tuple[str, str], str] | None = None,
) -> DeletionResult:
    """Apply the exemption rules. ``rulings`` maps (store, record key) to delete or retain.

    A rule that needs a privacy lead keeps nothing on its own. Until every such
    record has a ruling, the request is flagged as escalated and nothing is deleted.
    """

    rulings = dict(rulings or {})
    if set(rulings.values()) - set(RULINGS):
        raise ValueError(f"a ruling must be one of {', '.join(RULINGS)}")
    with transaction(conn):
        request = _ready(conn, request_id, "deletion")
        rules = load_rules()
        inventory = load_inventory()
        proposals = propose(person_records(conn, request_id, inventory), rules)
        decidable = {(p.store, p.record_key) for p in proposals if p.needs_decision}
        if set(rulings) - decidable:
            raise ValueError("only a record waiting for a privacy-lead decision takes a ruling")

        if decidable and not request["escalated"]:
            _escalate(conn, request_id, proposals, actor=actor, at=at)
        waiting = tuple(
            p for p in proposals if p.needs_decision and (p.store, p.record_key) not in rulings
        )
        if waiting:
            return DeletionResult("needs_decision", 0, 0, waiting)

        deleted: Counter[str] = Counter()
        retained: Counter[str] = Counter()
        for proposal in proposals:
            rule = proposal.rule
            ruling = rulings.get((proposal.store, proposal.record_key))
            if rule is None or ruling == "delete":
                record_change(
                    conn,
                    request_id=request_id,
                    store=proposal.store,
                    record_key=proposal.record_key,
                    change="deleted",
                    at=at,
                )
                _action(conn, request_id, proposal.store, "delete", "deleted", at)
                deleted[proposal.store] += 1
                continue
            if rule.keep is not None:
                record_change(
                    conn,
                    request_id=request_id,
                    store=proposal.store,
                    record_key=proposal.record_key,
                    change="minimized",
                    at=at,
                    kept_fields=rule.keep,
                )
            kept = "whole record" if rule.keep is None else ", ".join(rule.keep)
            _action(
                conn, request_id, proposal.store, "retain_exempt", f"kept: {kept}", at, rule.id
            )
            conn.execute(
                """
                INSERT INTO exemptions_applied (
                    request_id, rule_id, store, rationale, decided_by, decided_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    rule.id,
                    proposal.store,
                    f"{rule.rationale} Basis: {rule.basis[request['jurisdiction']]}",
                    actor if rule.needs_privacy_lead else "system",
                    format_utc(at),
                ),
            )
            retained[rule.id] += 1

        total_deleted, total_retained = sum(deleted.values()), sum(retained.values())
        if total_retained and not total_deleted:
            status = "denied"
        elif total_retained:
            status = "partially_fulfilled"
        else:
            status = "fulfilled"
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=actor,
            event_type="deletion_decided",
            summary=f"Deleted {total_deleted} records. Kept {total_retained} under exemptions.",
            payload={
                "deleted_by_store": dict(deleted),
                "retained_by_rule": dict(retained),
                "privacy_lead_rulings": [
                    {"store": p.store, "rule_id": p.rule.id, "ruling": rulings[(p.store, p.record_key)]}
                    for p in proposals
                    if p.needs_decision and p.rule is not None
                ],
            },
        )
        if status != "denied":
            transition(
                conn, request_id, "fulfilling", actor=actor, at=at, summary="Deletion applied."
            )
        return DeletionResult(status, total_deleted, total_retained)


def fulfill_opt_out(
    conn: sqlite3.Connection, request_id: int, *, actor: str, at: datetime
) -> list[str]:
    """Set the sale and share flags. Returns the recipients that would be told."""

    with transaction(conn):
        _ready(conn, request_id, "opt_out")
        inventory = load_inventory()
        person = person_records(conn, request_id, inventory)
        changed: dict[str, int] = {}
        for store, records in person.items():
            values = _connector_type(store).opt_out_values
            if not values or not records:
                continue
            for key, _row in records:
                record_change(
                    conn,
                    request_id=request_id,
                    store=store,
                    record_key=key,
                    change="opted_out",
                    at=at,
                )
                flags = ", ".join(f"{field}={value}" for field, value in values.items())
                _action(conn, request_id, store, "opt_out", f"set {flags}", at)
            changed[store] = len(records)
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=actor,
            event_type="opt_out_applied",
            summary=f"Sale and share flags set on {sum(changed.values())} records.",
            payload={"records_by_store": changed},
        )

        notify = sale_or_share_recipients(inventory, [s for s, r in person.items() if r])
        names = [inventory.processor(item).name for item in notify]
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor="system",
            event_type="processor_notice_stub",
            summary=(
                f"Would tell {', '.join(names)} to stop selling or sharing. Nothing was sent."
                if names
                else "No sale or share recipient holds this person's records."
            ),
            payload={"would_notify": notify, "sent": False},
        )
        transition(
            conn, request_id, "fulfilling", actor=actor, at=at, summary="Opt-out applied."
        )
        return names


def complete_request(
    conn: sqlite3.Connection, request_id: int, *, actor: str, at: datetime
) -> str:
    """Close a fulfilled request after its fulfillment letter is sent. Returns the outcome."""

    with transaction(conn):
        request = get_request(conn, request_id)
        if request["status"] != "fulfilling":
            raise IllegalTransition(f"{request['status']} is not ready to close as fulfilled")
        _require_sent(conn, request_id, "fulfillment")
        kept = conn.execute(
            """
            SELECT COUNT(*) FROM fulfillment_actions
            WHERE request_id = ? AND action = 'retain_exempt'
            """,
            (request_id,),
        ).fetchone()[0]
        outcome = "partially_fulfilled" if kept else "fulfilled"
        transition(
            conn,
            request_id,
            "closed",
            actor=actor,
            at=at,
            summary=f"Closed as {label(outcome).lower()}.",
            outcome=outcome,
        )
        return outcome


def deny_request(conn: sqlite3.Connection, request_id: int, *, actor: str, at: datetime) -> None:
    """Close as denied. The denial letter, with its reasons, must already be sent."""

    with transaction(conn):
        _require_sent(conn, request_id, "denial")
        transition(
            conn,
            request_id,
            "closed",
            actor=actor,
            at=at,
            summary="Closed as denied.",
            outcome="denied",
        )


def person_records(
    conn: sqlite3.Connection, request_id: int, inventory: Inventory | None = None
) -> PersonRecords:
    """The discovered records as they are now, by store, in inventory order."""

    inventory = inventory or load_inventory()
    changes = load_changes(conn)
    keys: dict[str, list[str]] = {}
    for hit in list_discoveries(conn, request_id):
        keys.setdefault(hit["store"], []).append(hit["record_key"])
    return {
        connector_type.store_id: connector_type(inventory, changes).records(
            keys.get(connector_type.store_id, [])
        )
        for connector_type in ALL_CONNECTORS
    }


def sale_or_share_recipients(inventory: Inventory, stores: Sequence[str]) -> list[str]:
    """Recipient ids marked sale_or_share for any of these stores."""

    found = {
        recipient
        for store in stores
        for recipient in inventory.store(store).recipients
        if inventory.processor(recipient).role == "sale_or_share"
    }
    return sorted(found)


def _ready(conn: sqlite3.Connection, request_id: int, request_type: str) -> sqlite3.Row:
    request = get_request(conn, request_id)
    if request["request_type"] != request_type:
        raise IllegalTransition(f"this is a {label(request['request_type']).lower()} request")
    if request["status"] != "pending_review":
        raise IllegalTransition(f"{request['status']} is not waiting for review")
    done = conn.execute(
        "SELECT 1 FROM fulfillment_actions WHERE request_id = ?", (request_id,)
    ).fetchone()
    if done:
        raise IllegalTransition("this request has already been decided")
    return request


def _escalate(
    conn: sqlite3.Connection,
    request_id: int,
    proposals: Sequence[Proposal],
    *,
    actor: str,
    at: datetime,
) -> None:
    rules = sorted({p.rule.id for p in proposals if p.needs_decision and p.rule is not None})
    conn.execute(
        "UPDATE requests SET escalated = 1, updated_at = ? WHERE id = ?",
        (format_utc(at), request_id),
    )
    append_event(
        conn,
        request_id=request_id,
        at=at,
        actor=actor,
        event_type="escalated",
        summary=f"Escalated to a privacy lead. Rule {', '.join(rules)} needs a decision.",
        payload={"rules": rules},
    )


def _require_sent(conn: sqlite3.Connection, request_id: int, letter_type: str) -> None:
    row = conn.execute(
        """
        SELECT 1 FROM communications
        WHERE request_id = ? AND type = ? AND approval_status = 'approved'
          AND sent_at IS NOT NULL
        """,
        (request_id, letter_type),
    ).fetchone()
    if row is None:
        raise IllegalTransition(f"send an approved {letter_type} letter first")


def _action(
    conn: sqlite3.Connection,
    request_id: int,
    store: str,
    action: str,
    result: str,
    at: datetime,
    exemption_code: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO fulfillment_actions (
            request_id, store, action, exemption_code, result, acted_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (request_id, store, action, exemption_code, result, format_utc(at)),
    )


def _connector_type(store_id: str) -> type[Connector]:
    for connector_type in ALL_CONNECTORS:
        if connector_type.store_id == store_id:
            return connector_type
    raise KeyError(store_id)


def _access_package(
    request: sqlite3.Row, inventory: Inventory, person: PersonRecords, at: datetime
) -> dict[str, Any]:
    dates = request_dates(request, now=at)
    stores = []
    for store_id, records in person.items():
        if not records:
            continue
        store = inventory.store(store_id)
        stores.append(
            {
                "store": store.id,
                "name": store.name,
                "categories": [
                    {"id": category, "examples": examples}
                    for category, examples in store.category_examples
                ],
                "purposes": list(store.purposes),
                "sources": list(store.sources),
                "recipients": [
                    {
                        "name": inventory.processor(item).name,
                        "role": inventory.processor(item).role,
                        "purpose": inventory.processor(item).purpose,
                    }
                    for item in store.recipients
                ],
                "retention": store.retention,
                "may_contain_phi": store.may_contain_phi,
                "records": [row for _key, row in records],
            }
        )
    return {
        "company": inventory.company_name,
        "reference": request["external_ref"],
        "request_type": request["request_type"],
        "jurisdiction": request["jurisdiction"],
        "received_on": dates.received_on.isoformat(),
        "generated_at": format_utc(at),
        "stores_searched": [connector_type.store_id for connector_type in ALL_CONNECTORS],
        "stores": stores,
    }


def _summary(package: dict[str, Any]) -> str:
    lines = [
        f"# Access package {package['reference']}",
        "",
        f"{package['company']} searched {len(package['stores_searched'])} systems. "
        f"Records were found in {len(package['stores'])}.",
        "The same content is in access-package.json, in a machine-readable form.",
    ]
    for store in package["stores"]:
        lines += ["", f"## {store['name']}", ""]
        lines.append(
            "What it holds: "
            + "; ".join(f"{c['id'].replace('_', ' ')} ({c['examples']})" for c in store["categories"])
            + "."
        )
        lines.append("Why: " + " ".join(store["purposes"]))
        lines.append("Where it came from: " + " ".join(store["sources"]))
        lines.append(
            "Who else receives it: "
            + "; ".join(
                f"{r['name']}, to {r['purpose'][:1].lower()}{r['purpose'][1:].rstrip('.')}"
                for r in store["recipients"]
            )
            + "."
        )
        lines.append(f"How long it is kept: {store['retention']}")
        if store["may_contain_phi"]:
            lines.append(
                "Health information: these records can include patient details a customer "
                "quoted, such as a patient id or a reason for visit."
            )
        for number, record in enumerate(store["records"], start=1):
            lines += ["", f"Record {number}:"]
            lines += [f"- {field}: {value}" for field, value in record.items() if value != ""]
    return "\n".join(lines) + "\n"
