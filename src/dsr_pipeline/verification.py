"""Identity check for access and deletion requests.

The email must match one account, and the account number must match that same
account. The submitted number is compared and then dropped. Only the field
names and pass or fail are saved. A retry asks for the number again.

This is a deterministic match against synthetic records. It stands in for real
identity proofing.
"""

import sqlite3
from collections.abc import Sequence
from datetime import datetime

from dsr_pipeline.connectors.base import (
    StoreChange,
    normalize_account_number,
    normalize_email,
)
from dsr_pipeline.connectors.users import UsersConnector
from dsr_pipeline.db import transaction
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.lifecycle import IllegalTransition, transition
from dsr_pipeline.requests import get_request
from dsr_pipeline.store_changes import load_changes
from dsr_pipeline.timeutil import format_utc

METHOD = "email_plus_account_number"
FIELDS_USED = "email,account_number"

_SUMMARIES = {
    "matched": "Identity verified.",
    "no_account": "Identity check failed. No account has that email.",
    "account_number_mismatch": "Identity check failed. The account number does not match.",
}


def account_number_for(email: str, changes: Sequence[StoreChange] = ()) -> str | None:
    """The account number on file for an email, or None.

    A deleted or minimized account has no email left, so it is not on file.
    """

    for row in UsersConnector(load_inventory(), changes).rows():
        if normalize_email(row["email"]) == normalize_email(email):
            return row["account_number"]
    return None


def check_identity(
    conn: sqlite3.Connection,
    request_id: int,
    account_number: str,
    *,
    actor: str,
    at: datetime,
) -> bool:
    """Check once, record the result, and return True when it passed."""

    submitted = normalize_account_number(account_number)
    if not submitted:
        raise ValueError("account number is required")
    with transaction(conn):
        request = get_request(conn, request_id)
        if request["identity_status"] == "not_required":
            raise IllegalTransition("an opt-out does not need an identity check")
        if request["status"] == "identity_failed":
            transition(
                conn,
                request_id,
                "identity_pending",
                actor=actor,
                at=at,
                summary="Identity check retried.",
            )
        elif request["status"] != "identity_pending":
            raise IllegalTransition(f"{request['status']} is not waiting for an identity check")

        on_file = account_number_for(request["requester_email"], load_changes(conn))
        if on_file is None:
            reason = "no_account"
        elif normalize_account_number(on_file) != submitted:
            reason = "account_number_mismatch"
        else:
            reason = "matched"
        passed = reason == "matched"
        result = "pass" if passed else "fail"

        conn.execute(
            """
            INSERT INTO identity_checks (
                request_id, method, fields_used, result, notes, checked_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (request_id, METHOD, FIELDS_USED, result, reason, format_utc(at)),
        )
        conn.execute(
            "UPDATE requests SET identity_status = ? WHERE id = ?",
            ("verified" if passed else "failed", request_id),
        )
        transition(
            conn,
            request_id,
            "identity_verified" if passed else "identity_failed",
            actor=actor,
            at=at,
            event_type="identity_checked",
            summary=_SUMMARIES[reason],
            payload={
                "method": METHOD,
                "fields_used": FIELDS_USED.split(","),
                "result": result,
                "reason": reason,
            },
        )
        return passed
