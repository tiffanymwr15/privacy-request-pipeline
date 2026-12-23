"""Build 30 synthetic requests that exercise the dashboard.

The mix covers GDPR, CCPA/CPRA, and PIPEDA; access, deletion, and opt-out;
open and closed work; both internal SLO breaches; one deletion waiting on a
privacy lead; and one CCPA access request whose days remaining can be counted
by hand. Every person is synthetic. The committed store files are not edited.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from dsr_pipeline.discovery import run_discovery
from dsr_pipeline.fulfillment import (
    complete_request,
    deny_request,
    fulfill_access,
    fulfill_deletion,
    fulfill_opt_out,
)
from dsr_pipeline.intake import create_request
from dsr_pipeline.letters import approve_letter, draft_letter
from dsr_pipeline.metrics import HAND_CHECK_RECEIVED_DAYS_BEFORE, as_of_moment
from dsr_pipeline.requests import get_request, list_requests
from dsr_pipeline.verification import check_identity

# Known synthetic people already in data/synthetic/.
ALEX = ("alex.rivera@fabledesk.example", "Alex Rivera (synthetic)", "FD-10042", "US-CA")
JORDAN = ("jordan.blake@fabledesk.example", "Jordan Blake (synthetic)", "FD-10043", "DE")
SAM = ("sam.okonkwo@fabledesk.example", "Sam Okonkwo (synthetic)", "FD-10044", "CA-ON")
RILEY = ("riley.chen@fabledesk.example", "Riley Chen (synthetic)", "FD-10045", "US-NY")
MORGAN = ("morgan.ellis@fabledesk.example", "Morgan Ellis (synthetic)", "FD-10046", "US-CA")
AVERY = ("avery.shah@fabledesk.example", "Avery Shah (synthetic)", "FD-10047", "US-CA")
QUINN = ("quinn.adler@fabledesk.example", "Quinn Adler (synthetic)", "FD-10048", "IE")
CASEY = ("casey.moreno@fabledesk.example", "Casey Moreno (synthetic)", "FD-10049", "US-CA")
LANE = ("lane.prospect@fabledesk.example", "Lane Prospect (synthetic)", None, None)

# Extra synthetic requesters. They are not in the store files.
NO_ACCOUNT = (
    "taylor.nguyen@fabledesk.example",
    "Taylor Nguyen (synthetic)",
    None,
    "US-CA",
)
OTHER = (
    "jamie.patel@fabledesk.example",
    "Jamie Patel (synthetic)",
    None,
    "DE",
)

OPERATOR = "sam"
REVIEWER = "lee"
LEAD = "privacy-lead"
OWNER = "privacy-ops"


def seed_requests(
    conn: sqlite3.Connection,
    *,
    as_of: datetime | None = None,
    outbox: Path,
) -> list[str]:
    """Create the 30-request seed set. Refuses to run on a database that already has requests."""

    if list_requests(conn):
        raise ValueError("this database already has requests. Delete it and seed again.")
    moment = as_of_moment(as_of)
    refs: list[str] = []
    for scenario in _scenarios():
        refs.append(_run(conn, scenario, moment, outbox))
    if len(refs) != 30:
        raise RuntimeError(f"seed produced {len(refs)} requests, not 30")
    return refs


def _scenarios() -> list[dict]:
    """Offsets are days before the as-of date. Request 1 is the hand-check case."""

    return [
        # 1. Hand check: CCPA access, 21 days ago, 24 days left.
        _s(ALEX, "access", "ccpa_cpra", HAND_CHECK_RECEIVED_DAYS_BEFORE, "review", ack=True),
        # 2. Acknowledgment SLO breach: still waiting on identity, no ack.
        _s(JORDAN, "access", "gdpr", 10, "pending_id", ack=False),
        # 3. Completion SLO breach, still inside the legal deadline.
        _s(RILEY, "access", "ccpa_cpra", 43, "review", ack=True),
        # 4. Escalated deletion waiting on a privacy lead.
        _s(AVERY, "deletion", "ccpa_cpra", 3, "escalated", ack=True),
        # 5. PIPEDA access still open.
        _s(SAM, "access", "pipeda", 5, "review", ack=True),
        # 6. GDPR access close to the deadline.
        _s(QUINN, "access", "gdpr", 26, "review", ack=True),
        # 7. CCPA deletion waiting for review (open ticket stays).
        _s(MORGAN, "deletion", "ccpa_cpra", 4, "review", ack=True),
        # 8. Opt-out ready for review.
        _s(LANE, "opt_out", "ccpa_cpra", 2, "review", ack=True),
        # 9. Identity check failed.
        _s(CASEY, "access", "ccpa_cpra", 6, "failed_id", ack=False),
        # 10. No account on file, still waiting.
        _s(NO_ACCOUNT, "access", "ccpa_cpra", 1, "pending_id", ack=False),
        # 11. PIPEDA deletion in review.
        _s(SAM, "deletion", "pipeda", 8, "review", ack=True),
        # 12. GDPR opt-out in review.
        _s(JORDAN, "opt_out", "gdpr", 3, "review", ack=True),
        # 13. PIPEDA opt-out in review.
        _s(SAM, "opt_out", "pipeda", 2, "review", ack=True),
        # 14. Access package built, letter not yet sent.
        _s(ALEX, "access", "gdpr", 7, "fulfilling", ack=True),
        # 15. PIPEDA access past day 30: deemed refusal if still open.
        _s(SAM, "access", "pipeda", 35, "review", ack=True),
        # 16. GDPR deletion with an on-time extension.
        _s(QUINN, "deletion", "gdpr", 12, "extended", ack=True),
        # 17. Closed CCPA access, fulfilled on time.
        _s(ALEX, "access", "ccpa_cpra", 20, "closed", ack=True),
        # 18. Closed GDPR access.
        _s(JORDAN, "access", "gdpr", 18, "closed", ack=True),
        # 19. Closed PIPEDA access.
        _s(SAM, "access", "pipeda", 16, "closed", ack=True),
        # 20. Closed partial deletion (open ticket kept).
        _s(MORGAN, "deletion", "gdpr", 14, "closed", ack=True),
        # 21. Closed denied deletion (every record kept).
        _s(CASEY, "deletion", "ccpa_cpra", 15, "denied", ack=True),
        # 22. Closed opt-out.
        _s(LANE, "opt_out", "ccpa_cpra", 9, "closed", ack=True),
        # 23. Closed GDPR opt-out.
        _s(QUINN, "opt_out", "gdpr", 11, "closed", ack=True),
        # 24. Closed PIPEDA deletion of Riley (account only).
        _s(RILEY, "deletion", "pipeda", 13, "closed", ack=True),
        # 25. Closed CCPA access for Quinn.
        _s(QUINN, "access", "ccpa_cpra", 19, "closed", ack=True),
        # 26. Riley CCPA opt-out closed. Riley has no marketing row; flags still apply if found.
        _s(RILEY, "opt_out", "ccpa_cpra", 6, "closed", ack=True),
        # 27. Unknown GDPR requester, identity failed.
        _s(OTHER, "deletion", "gdpr", 4, "failed_id", ack=True),
        # 28. PIPEDA access waiting on identity.
        _s(NO_ACCOUNT, "access", "pipeda", 2, "pending_id", ack=False),
        # 29. GDPR access just received.
        _s(JORDAN, "access", "gdpr", 0, "pending_id", ack=False),
        # 30. Closed PIPEDA opt-out.
        _s(SAM, "opt_out", "pipeda", 8, "closed", ack=True),
    ]


def _s(person, request_type, jurisdiction, days_before, stage, *, ack) -> dict:
    email, name, account, region = person
    return {
        "email": email,
        "name": name,
        "account": account,
        "region": region,
        "request_type": request_type,
        "jurisdiction": jurisdiction,
        "days_before": days_before,
        "stage": stage,
        "ack": ack,
    }


def _run(conn: sqlite3.Connection, scenario: dict, as_of: datetime, outbox: Path) -> str:
    received = as_of - timedelta(days=scenario["days_before"])
    request_id = create_request(
        conn,
        request_type=scenario["request_type"],
        jurisdiction=scenario["jurisdiction"],
        email=scenario["email"],
        name=scenario["name"],
        owner=OWNER,
        actor=OPERATOR,
        account_number=None,
        region_hint=scenario["region"],
        received_at=received,
        now=received,
    )
    ref = get_request(conn, request_id)["external_ref"]
    step = received + timedelta(hours=1)
    if scenario["ack"]:
        _send_letter(conn, request_id, "acknowledgment", step, outbox)
        step += timedelta(hours=1)

    stage = scenario["stage"]
    if stage == "pending_id":
        return ref
    if stage == "failed_id":
        check_identity(conn, request_id, "FD-00000", actor=OPERATOR, at=step)
        return ref

    if scenario["request_type"] != "opt_out":
        if not scenario["account"]:
            raise RuntimeError(f"{ref} needs an account number to leave identity_pending")
        check_identity(conn, request_id, scenario["account"], actor=OPERATOR, at=step)
        step += timedelta(hours=1)
    run_discovery(conn, request_id, actor=OPERATOR, at=step)
    step += timedelta(hours=1)

    if stage == "review":
        return ref
    if stage == "extended":
        _send_letter(
            conn,
            request_id,
            "extension",
            step,
            outbox,
            reason="The search covered more systems than usual.",
        )
        return ref
    if stage == "escalated":
        fulfill_deletion(conn, request_id, actor=OPERATOR, at=step)
        return ref

    kind = scenario["request_type"]
    if kind == "access":
        fulfill_access(conn, request_id, actor=OPERATOR, at=step, outbox=outbox)
    elif kind == "opt_out":
        fulfill_opt_out(conn, request_id, actor=OPERATOR, at=step)
    else:
        result = fulfill_deletion(conn, request_id, actor=OPERATOR, at=step)
        if result.status == "needs_decision":
            raise RuntimeError(f"{ref} escalated during seed; only Avery should escalate")
    step += timedelta(hours=1)

    if stage == "fulfilling":
        return ref
    if stage == "denied":
        _send_letter(
            conn,
            request_id,
            "denial",
            step,
            outbox,
            reason="The support ticket is still open, so these records stay until it closes.",
        )
        deny_request(conn, request_id, actor=OPERATOR, at=step + timedelta(hours=1))
        return ref

    _send_letter(conn, request_id, "fulfillment", step, outbox)
    complete_request(conn, request_id, actor=OPERATOR, at=step + timedelta(hours=1))
    return ref


def _send_letter(
    conn: sqlite3.Connection,
    request_id: int,
    letter_type: str,
    at: datetime,
    outbox: Path,
    reason: str | None = None,
) -> None:
    letter_id = draft_letter(
        conn, request_id, letter_type, actor=OPERATOR, at=at, reason=reason
    )
    approve_letter(
        conn, letter_id, actor=REVIEWER, at=at + timedelta(minutes=30), outbox=outbox
    )
