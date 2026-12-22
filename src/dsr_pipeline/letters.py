"""Letters to the requester, and the approval gate in front of them.

A letter is drafted from a template and waits in ``pending_approval``. A second
person approves it, and only then is it written to the outbox and marked sent.
"Sent" means the outbox file and the audit event. There is no mail system.

An extension moves the legal due date only when its notice is approved on or
before the notice deadline. A request type with no extension cannot get one.
"""

import hashlib
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from dsr_pipeline.audit import append_event
from dsr_pipeline.db import transaction
from dsr_pipeline.deadlines import ClockResult, compute_deadlines, extension_notice_is_timely
from dsr_pipeline.display import day_text, display_zone, label, request_dates
from dsr_pipeline.exemptions import load_rules, rule_by_id
from dsr_pipeline.fulfillment import sale_or_share_recipients
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.lifecycle import IllegalTransition, transition
from dsr_pipeline.models import LETTER_TYPES
from dsr_pipeline.paths import repo_root
from dsr_pipeline.requests import get_request, list_discoveries
from dsr_pipeline.timeutil import as_utc, format_utc, parse_utc

REQUEST_PHRASES = {
    "access": "request to know what personal data we hold about you",
    "deletion": "request to delete your personal data",
    "opt_out": "request to opt out of the sale or sharing of your personal data",
}

# Where a letter type can be drafted and approved.
_LETTER_STATUSES = {
    "fulfillment": frozenset({"fulfilling"}),
    "denial": frozenset({"identity_failed", "pending_review"}),
}


class LetterNotFound(LookupError):
    """No letter has that id."""


def draft_letter(
    conn: sqlite3.Connection,
    request_id: int,
    letter_type: str,
    *,
    actor: str,
    at: datetime,
    reason: str | None = None,
) -> int:
    """Render a template into a letter waiting for approval. Returns the letter id."""

    drafter = _required("operator", actor)
    if letter_type not in LETTER_TYPES:
        raise ValueError(f"letter type must be one of {', '.join(LETTER_TYPES)}")
    reason = (reason or "").strip() or None
    if letter_type in ("extension", "denial") and reason is None:
        raise ValueError(f"the {letter_type} letter needs a reason")
    with transaction(conn):
        request = get_request(conn, request_id)
        _check_can_send(conn, request, letter_type, at)
        waiting = conn.execute(
            """
            SELECT id FROM communications
            WHERE request_id = ? AND type = ? AND approval_status = 'pending_approval'
            """,
            (request_id, letter_type),
        ).fetchone()
        if waiting:
            raise IllegalTransition(f"letter {waiting['id']} is already waiting for approval")

        template = f"{letter_type}.txt"
        body = _environment().get_template(template).render(
            _context(conn, request, letter_type, reason, at)
        )
        cursor = conn.execute(
            """
            INSERT INTO communications (
                request_id, type, template_or_model, body, reason, approval_status,
                drafted_by, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending_approval', ?, ?)
            """,
            (request_id, letter_type, f"template:{template}", body, reason, drafter, format_utc(at)),
        )
        letter_id = int(cursor.lastrowid)
        append_event(
            conn,
            request_id=request_id,
            at=at,
            actor=drafter,
            event_type="letter_drafted",
            summary=f"{label(letter_type)} letter {letter_id} drafted. It needs approval.",
            payload={"letter_id": letter_id, "type": letter_type, **_version(template, body)},
        )
        return letter_id


def approve_letter(
    conn: sqlite3.Connection, letter_id: int, *, actor: str, at: datetime, outbox: Path
) -> Path:
    """Approve, write to the outbox, and mark sent. Returns the outbox file."""

    approver = _required("operator", actor)
    with transaction(conn):
        letter = get_letter(conn, letter_id)
        if letter["approval_status"] != "pending_approval":
            raise IllegalTransition(f"letter {letter_id} is {letter['approval_status']}")
        if approver.casefold() == (letter["drafted_by"] or "").casefold():
            raise IllegalTransition("the person who drafted a letter cannot approve it")
        request = get_request(conn, letter["request_id"])
        _check_can_send(conn, request, letter["type"], at)

        stamp = format_utc(at)
        path = outbox / "letters" / f"{request['external_ref']}-{letter_id:03d}-{letter['type']}.txt"
        conn.execute(
            """
            UPDATE communications
            SET approval_status = 'approved', approved_by = ?, approved_at = ?,
                outbox_path = ?, sent_at = ?
            WHERE id = ?
            """,
            (approver, stamp, path.name, stamp, letter_id),
        )
        append_event(
            conn,
            request_id=request["id"],
            at=at,
            actor=approver,
            event_type="letter_sent",
            summary=f"{label(letter['type'])} letter {letter_id} approved and written to the outbox.",
            payload={
                "letter_id": letter_id,
                "type": letter["type"],
                "drafted_by": letter["drafted_by"],
                "approved_by": approver,
                "outbox_file": path.name,
                **_version(letter["template_or_model"].removeprefix("template:"), letter["body"]),
            },
        )
        if letter["type"] == "extension":
            _apply_extension(conn, request, letter, at)
        if letter["type"] == "acknowledgment" and request["status"] == "received":
            transition(
                conn,
                request["id"],
                "acknowledged",
                actor=approver,
                at=at,
                summary="Acknowledgment sent.",
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(letter["body"], encoding="utf-8")
        return path


def reject_letter(
    conn: sqlite3.Connection, letter_id: int, *, actor: str, at: datetime, reason: str
) -> None:
    """Send a draft back. A new draft can follow."""

    reviewer = _required("operator", actor)
    why = _required("reason", reason)
    with transaction(conn):
        letter = get_letter(conn, letter_id)
        if letter["approval_status"] != "pending_approval":
            raise IllegalTransition(f"letter {letter_id} is {letter['approval_status']}")
        conn.execute(
            "UPDATE communications SET approval_status = 'rejected' WHERE id = ?", (letter_id,)
        )
        append_event(
            conn,
            request_id=letter["request_id"],
            at=at,
            actor=reviewer,
            event_type="letter_rejected",
            summary=f"{label(letter['type'])} letter {letter_id} rejected. {why.rstrip('.')}.",
            payload={"letter_id": letter_id, "type": letter["type"]},
        )


def get_letter(conn: sqlite3.Connection, letter_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM communications WHERE id = ?", (letter_id,)).fetchone()
    if row is None:
        raise LetterNotFound(f"no letter {letter_id}")
    return row


def list_letters(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM communications WHERE request_id = ? ORDER BY id", (request_id,)
    ).fetchall()


def clocks_for(request: sqlite3.Row, *, extended: bool = False) -> ClockResult:
    return compute_deadlines(
        parse_utc(request["received_at"]),
        request["jurisdiction"],
        request["request_type"],
        extension_applied=extended,
    )


def _check_can_send(
    conn: sqlite3.Connection, request: sqlite3.Row, letter_type: str, at: datetime
) -> None:
    """Checked when drafting and again when approving, since time and state move."""

    if request["status"] == "closed":
        raise IllegalTransition("the request is closed")
    allowed = _LETTER_STATUSES.get(letter_type)
    if allowed is not None and request["status"] not in allowed:
        raise IllegalTransition(f"a {letter_type} letter cannot go out while {request['status']}")
    if letter_type == "acknowledgment" and _sent(conn, request["id"], "acknowledgment"):
        raise IllegalTransition("an acknowledgment was already sent")
    if letter_type == "extension":
        clocks = clocks_for(request)
        if not clocks.extension_allowed:
            raise IllegalTransition(
                f"a {label(request['jurisdiction'])} {label(request['request_type']).lower()} "
                "request cannot be extended"
            )
        if request["extension_status"] != "none":
            raise IllegalTransition("this request was already extended")
        assert clocks.extension_notice_due_on is not None
        if not extension_notice_is_timely(_local_date(at), clocks.extension_notice_due_on):
            raise IllegalTransition(
                f"the extension notice was due by {clocks.extension_notice_due_on}. "
                f"The legal due date stays {clocks.legal_due_on}"
            )


def _apply_extension(
    conn: sqlite3.Connection, request: sqlite3.Row, letter: sqlite3.Row, at: datetime
) -> None:
    extended = clocks_for(request, extended=True)
    assert extended.extended_due_at is not None
    conn.execute(
        """
        UPDATE requests
        SET extended_due_at = ?, slo_due_at = ?, extension_status = 'notified',
            extension_reason = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            format_utc(extended.extended_due_at),
            format_utc(extended.slo_due_at),
            letter["reason"],
            format_utc(at),
            request["id"],
        ),
    )
    append_event(
        conn,
        request_id=request["id"],
        at=at,
        actor="system",
        event_type="extension_applied",
        summary=f"Legal due date extended to {extended.effective_legal_due_on}.",
        payload={
            "letter_id": letter["id"],
            "notice_sent_on": _local_date(at).isoformat(),
            "notice_due_on": str(extended.extension_notice_due_on),
            "legal_due_on": extended.legal_due_on.isoformat(),
            "extended_due_on": extended.effective_legal_due_on.isoformat(),
            "slo_due_on": extended.slo_due_on.isoformat(),
        },
    )


def _context(
    conn: sqlite3.Connection,
    request: sqlite3.Row,
    letter_type: str,
    reason: str | None,
    at: datetime,
) -> dict[str, Any]:
    dates = request_dates(request, now=at)
    context: dict[str, Any] = {
        "company": load_inventory().company_name,
        "ref": request["external_ref"],
        "name": request["requester_name"],
        "request_type": request["request_type"],
        "request_phrase": REQUEST_PHRASES[request["request_type"]],
        "jurisdiction": request["jurisdiction"],
        "received_on": day_text(dates.received_on),
        "legal_due_on": day_text(dates.legal_due_on),
        "needs_identity": request["identity_status"] != "not_required",
        "identity_verified": request["identity_status"] == "verified",
        "identity_failed": request["identity_status"] == "failed",
        "reason": reason,
    }
    if letter_type == "extension":
        context["extended_due_on"] = day_text(clocks_for(request, extended=True).effective_legal_due_on)
    if letter_type in ("fulfillment", "denial"):
        context |= _outcome_context(conn, request)
    return context


def _outcome_context(conn: sqlite3.Connection, request: sqlite3.Row) -> dict[str, Any]:
    inventory = load_inventory()
    rows = conn.execute(
        """
        SELECT store, action, exemption_code, COUNT(*) AS n FROM fulfillment_actions
        WHERE request_id = ? GROUP BY store, action, exemption_code ORDER BY MIN(id)
        """,
        (request["id"],),
    ).fetchall()

    def stores(action: str) -> list[dict[str, Any]]:
        return [
            {"name": inventory.store(row["store"]).name, "count": row["n"]}
            for row in rows
            if row["action"] == action
        ]

    rules = load_rules()
    retained: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["action"] != "retain_exempt":
            continue
        rule = rule_by_id(rules, row["exemption_code"])
        item = retained.setdefault(
            rule.id,
            {
                "rule_id": rule.id,
                "rule_name": rule.name,
                "rationale": rule.rationale,
                "basis": rule.basis[request["jurisdiction"]],
                "retain_until": rule.retain_until,
                "stores": [],
            },
        )
        item["stores"].append({"name": inventory.store(row["store"]).name, "count": row["n"]})
    found = sorted({hit["store"] for hit in list_discoveries(conn, request["id"])})
    notify = sale_or_share_recipients(inventory, found)
    return {
        "exported": stores("export"),
        "deleted": stores("delete"),
        "opted_out": stores("opt_out"),
        "retained": list(retained.values()),
        "would_notify": [inventory.processor(item).name for item in notify],
    }


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(repo_root() / "templates" / "letters"),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _version(template: str, body: str) -> dict[str, str]:
    # The log keeps the template and a hash of the exact text, not the text,
    # because the letter names the requester and this log can never be edited.
    return {"template": template, "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}


def _sent(conn: sqlite3.Connection, request_id: int, letter_type: str) -> bool:
    return (
        conn.execute(
            """
            SELECT 1 FROM communications
            WHERE request_id = ? AND type = ? AND approval_status = 'approved'
            """,
            (request_id, letter_type),
        ).fetchone()
        is not None
    )


def _local_date(at: datetime) -> date:
    return as_utc(at).astimezone(display_zone()).date()


def _required(field: str, value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value or "").strip()
    if not cleaned:
        raise ValueError(f"{field} is required")
    return cleaned
