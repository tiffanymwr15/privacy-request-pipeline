"""Create a request. The CLI and the web form both call create_request."""

import re
import sqlite3
from datetime import date, datetime

from dsr_pipeline.audit import append_event
from dsr_pipeline.connectors.base import normalize_email
from dsr_pipeline.db import transaction
from dsr_pipeline.deadlines import compute_deadlines
from dsr_pipeline.lifecycle import transition
from dsr_pipeline.models import JURISDICTIONS, MVP_REQUEST_TYPES
from dsr_pipeline.timeutil import as_utc, format_utc, utc_now
from dsr_pipeline.verification import check_identity

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def create_request(
    conn: sqlite3.Connection,
    *,
    request_type: str,
    jurisdiction: str,
    email: str,
    name: str,
    owner: str,
    actor: str,
    account_number: str | None = None,
    region_hint: str | None = None,
    received_at: datetime | None = None,
    now: datetime | None = None,
) -> int:
    """Save the request, its deadlines, and its first audit event. Returns the id.

    Access and deletion go on to the identity check. A missing account number
    does not block intake, because the legal clock is already running. The
    request waits in ``identity_pending`` until the number arrives.

    An opt-out skips the identity check. Any account number sent with one is
    ignored and not recorded.
    """

    if request_type not in MVP_REQUEST_TYPES:
        raise ValueError(f"request type must be one of {', '.join(MVP_REQUEST_TYPES)}")
    if jurisdiction not in JURISDICTIONS:
        raise ValueError(f"jurisdiction must be one of {', '.join(JURISDICTIONS)}")
    clean_email = normalize_email(email)
    if not _EMAIL.fullmatch(clean_email):
        raise ValueError("a valid email is required")
    clean_name = _required("name", name)
    clean_owner = _required("owner", owner)
    clean_actor = _required("operator", actor)
    region = (region_hint or "").strip().upper() or None
    created = as_utc(now or utc_now())
    received = as_utc(received_at or created)
    if received > created:
        raise ValueError("the received time cannot be in the future")

    clocks = compute_deadlines(received, jurisdiction, request_type)
    needs_identity = request_type != "opt_out"

    with transaction(conn):
        next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM requests").fetchone()[0]
        external_ref = f"DSR-{clocks.receipt_date.year}-{next_id:04d}"
        conn.execute(
            """
            INSERT INTO requests (
                id, external_ref, request_type, jurisdiction, requester_email,
                requester_name, region_hint, owner, received_at, identity_status,
                status, legal_due_at, ack_due_at, slo_due_at, slo_ack_due_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'received', ?, ?, ?, ?, ?, ?)
            """,
            (
                next_id,
                external_ref,
                request_type,
                jurisdiction,
                clean_email,
                clean_name,
                region,
                clean_owner,
                format_utc(received),
                "pending" if needs_identity else "not_required",
                format_utc(clocks.legal_due_at),
                _stamp(clocks.statutory_ack_due_at),
                format_utc(clocks.slo_due_at),
                format_utc(clocks.slo_ack_due_at),
                format_utc(created),
                format_utc(created),
            ),
        )
        # No requester name or email here. This log can never be edited.
        append_event(
            conn,
            request_id=next_id,
            at=created,
            actor=clean_actor,
            event_type="request_received",
            to_status="received",
            summary=f"Request {external_ref} received.",
            payload={
                "request_type": request_type,
                "jurisdiction": jurisdiction,
                "owner": clean_owner,
                "received_at": format_utc(received),
                "legal_due_on": clocks.legal_due_on.isoformat(),
                "statutory_ack_due_on": _iso(clocks.statutory_ack_due_on),
                "extension_notice_due_on": _iso(clocks.extension_notice_due_on),
                "slo_due_on": clocks.slo_due_on.isoformat(),
                "slo_ack_due_on": clocks.slo_ack_due_on.isoformat(),
                "basis": clocks.basis,
            },
        )
        if needs_identity:
            transition(
                conn,
                next_id,
                "identity_pending",
                actor="system",
                at=created,
                summary="Waiting for the identity check.",
            )
            if account_number and account_number.strip():
                check_identity(conn, next_id, account_number, actor=clean_actor, at=created)
    return next_id


def _required(label: str, value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"{label} is required")
    return cleaned


def _stamp(value: datetime | None) -> str | None:
    return None if value is None else format_utc(value)


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()
