"""Intake and the identity check."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from helpers import ALEX, ALEX_ACCOUNT, NOW, events, make_request

from dsr_pipeline import intake
from dsr_pipeline.jurisdictions import suggest_jurisdiction
from dsr_pipeline.lifecycle import IllegalTransition
from dsr_pipeline.requests import get_request
from dsr_pipeline.verification import check_identity


def test_intake_saves_the_request_its_clocks_and_an_audit_event(conn):
    request_id = make_request(conn, request_type="deletion", region_hint="us-ca")
    row = get_request(conn, request_id)
    assert row["external_ref"] == "DSR-2026-0001"
    assert (row["owner"], row["region_hint"]) == ("pat", "US-CA")
    assert row["received_at"] == "2026-03-02T15:00:00Z"
    # 2 March plus 45 days is 16 April, stored as the end of that day in New York.
    assert row["legal_due_at"] == "2026-04-17T03:59:59Z"
    assert row["ack_due_at"] == "2026-03-17T03:59:59Z"
    assert row["slo_due_at"] == "2026-04-12T03:59:59Z"
    assert row["slo_ack_due_at"] == "2026-03-06T04:59:59Z"

    first = events(conn, request_id)[0]
    assert (first["event_type"], first["to_status"]) == ("request_received", "received")
    payload = json.loads(first["payload_json"])
    assert payload["legal_due_on"] == "2026-04-16"
    assert payload["owner"] == "pat"


def test_a_backdated_request_keeps_its_real_receipt_date(conn):
    received = NOW - timedelta(days=10)
    row = get_request(conn, make_request(conn, received_at=received))
    assert row["received_at"] == "2026-02-20T15:00:00Z"
    assert row["created_at"] == "2026-03-02T15:00:00Z"


def test_a_match_verifies_and_saves_only_the_result(conn):
    request_id = make_request(conn, email=" Alex.Rivera@Fabledesk.example ", account_number="fd-10042 ")
    row = get_request(conn, request_id)
    assert (row["status"], row["identity_status"]) == ("identity_verified", "verified")
    check = conn.execute("SELECT * FROM identity_checks").fetchone()
    assert (check["fields_used"], check["result"]) == ("email,account_number", "pass")


@pytest.mark.parametrize(
    ("email", "number", "reason"),
    [
        (ALEX, "FD-10043", "account_number_mismatch"),  # a real number, someone else's account
        ("nobody@fabledesk.example", ALEX_ACCOUNT, "no_account"),
    ],
)
def test_a_failed_check_is_recorded_not_raised(conn, email, number, reason):
    request_id = make_request(conn, email=email, account_number=number)
    row = get_request(conn, request_id)
    assert (row["status"], row["identity_status"]) == ("identity_failed", "failed")
    check = conn.execute("SELECT * FROM identity_checks").fetchone()
    assert (check["result"], check["notes"]) == ("fail", reason)


def test_a_retry_can_pass_and_does_not_move_the_deadline(conn):
    request_id = make_request(conn, account_number="FD-00000")
    due = get_request(conn, request_id)["legal_due_at"]
    later = NOW + timedelta(days=20)
    assert check_identity(conn, request_id, ALEX_ACCOUNT, actor="sam", at=later) is True
    row = get_request(conn, request_id)
    assert row["status"] == "identity_verified"
    assert row["legal_due_at"] == due
    results = [item["result"] for item in conn.execute("SELECT result FROM identity_checks")]
    assert results == ["fail", "pass"]
    with pytest.raises(IllegalTransition, match="not waiting"):
        check_identity(conn, request_id, ALEX_ACCOUNT, actor="sam", at=later)


def test_a_missing_account_number_does_not_block_intake(conn):
    row = get_request(conn, make_request(conn, account_number="  "))
    assert (row["status"], row["identity_status"]) == ("identity_pending", "pending")
    assert conn.execute("SELECT COUNT(*) FROM identity_checks").fetchone()[0] == 0


def test_opt_out_skips_the_check_and_ignores_an_account_number(conn):
    request_id = make_request(conn, request_type="opt_out", account_number=ALEX_ACCOUNT)
    row = get_request(conn, request_id)
    assert (row["status"], row["identity_status"]) == ("received", "not_required")
    assert row["ack_due_at"] is None
    assert conn.execute("SELECT COUNT(*) FROM identity_checks").fetchone()[0] == 0
    with pytest.raises(IllegalTransition, match="does not need"):
        check_identity(conn, request_id, ALEX_ACCOUNT, actor="sam", at=NOW)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("request_type", "correction", "request type"),
        ("jurisdiction", "", "jurisdiction"),
        ("email", "not-an-email", "valid email"),
        ("name", " ", "name is required"),
        ("owner", "", "owner is required"),
        ("actor", "", "operator is required"),
        ("received_at", NOW + timedelta(minutes=1), "future"),
        ("received_at", datetime(2026, 3, 1), "timezone-aware"),
    ],
)
def test_bad_intake_is_rejected_and_saves_nothing(conn, field, value, message):
    with pytest.raises(ValueError, match=message):
        make_request(conn, **{field: value})
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


def test_a_failure_partway_through_intake_leaves_nothing_behind(conn, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("directory offline")

    monkeypatch.setattr(intake, "check_identity", broken)
    with pytest.raises(RuntimeError, match="directory offline"):
        make_request(conn, account_number=ALEX_ACCOUNT)
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 0


def test_region_only_suggests_where_the_law_is_clear():
    assert suggest_jurisdiction("us-ca") == "ccpa_cpra"
    assert suggest_jurisdiction("DE") == "gdpr"
    assert suggest_jurisdiction("NO") == "gdpr"  # YAML would read a bare NO as false
    assert suggest_jurisdiction("CA-ON") == "pipeda"
    for unclear in (None, "", "CA", "CA-QC", "GB", "US-NY"):
        assert suggest_jurisdiction(unclear) is None


def test_now_defaults_to_the_current_time(conn):
    row = get_request(conn, make_request(conn, now=None))
    received = datetime.fromisoformat(row["received_at"].replace("Z", "+00:00"))
    assert abs(datetime.now(timezone.utc) - received) < timedelta(minutes=1)
