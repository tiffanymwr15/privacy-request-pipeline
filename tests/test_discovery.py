"""Searching the four stores, and what gets saved."""

import json

import pytest
from helpers import ALEX, ALEX_ACCOUNT, NOW, events, make_request

from dsr_pipeline.connectors import TicketsConnector
from dsr_pipeline.connectors.base import Identity, matches
from dsr_pipeline.discovery import DiscoveryError, find_records, run_discovery
from dsr_pipeline.lifecycle import IllegalTransition
from dsr_pipeline.requests import get_request, list_discoveries
from dsr_pipeline.verification import check_identity


def test_the_demo_person_is_found_in_all_four_stores(conn):
    request_id = make_request(conn, account_number=ALEX_ACCOUNT)
    counts = run_discovery(conn, request_id, actor="sam", at=NOW)
    assert counts == {"users": 1, "analytics": 3, "tickets": 1, "marketing": 1}

    found = {(row["store"], row["record_key"]) for row in list_discoveries(conn, request_id)}
    assert found == {
        ("users", ALEX),
        ("analytics", "EVT-7001"),
        ("analytics", "EVT-7002"),
        ("analytics", "EVT-7003"),
        ("tickets", "TCK-5001"),
        ("marketing", "ML-2001"),
    }
    assert get_request(conn, request_id)["status"] == "pending_review"
    last = events(conn, request_id)[-1]
    assert last["event_type"] == "discovery_completed"
    payload = json.loads(last["payload_json"])
    assert payload["records_by_store"] == counts
    assert payload["phi_possible"] == ["tickets"]
    assert last["summary"].endswith("May contain PHI: Support tickets.")


def test_an_unknown_email_finds_nothing_and_still_finishes(conn):
    request_id = make_request(conn, request_type="opt_out", email="nobody@fabledesk.example")
    counts = run_discovery(conn, request_id, actor="sam", at=NOW)
    assert counts == {"users": 0, "analytics": 0, "tickets": 0, "marketing": 0}
    assert get_request(conn, request_id)["status"] == "pending_review"
    last = events(conn, request_id)[-1]
    assert json.loads(last["payload_json"])["phi_possible"] == []
    assert "PHI" not in last["summary"]


def test_an_opt_out_finds_someone_who_has_no_account(conn):
    request_id = make_request(conn, request_type="opt_out", email="lane.prospect@fabledesk.example")
    counts = run_discovery(conn, request_id, actor="sam", at=NOW)
    assert counts == {"users": 0, "analytics": 0, "tickets": 0, "marketing": 1}


@pytest.mark.parametrize("number", [None, "FD-99999"])
def test_discovery_waits_for_a_verified_identity(conn, number):
    request_id = make_request(conn, account_number=number)
    with pytest.raises(IllegalTransition):
        run_discovery(conn, request_id, actor="sam", at=NOW)
    assert list_discoveries(conn, request_id) == []


def test_one_broken_store_saves_nothing(conn, monkeypatch):
    request_id = make_request(conn, account_number=ALEX_ACCOUNT)
    before = len(events(conn, request_id))

    def broken(_self, _identity):
        raise OSError("disk")

    monkeypatch.setattr(TicketsConnector, "discover", broken)
    with pytest.raises(DiscoveryError, match="tickets"):
        run_discovery(conn, request_id, actor="sam", at=NOW)
    assert get_request(conn, request_id)["status"] == "identity_verified"
    assert list_discoveries(conn, request_id) == []
    assert len(events(conn, request_id)) == before


def test_a_shared_account_number_does_not_pull_in_another_person():
    alex = Identity(ALEX, ALEX_ACCOUNT)
    assert matches({"email": ALEX.upper(), "account_number": ""}, alex)
    assert matches({"email": "", "account_number": ALEX_ACCOUNT}, alex)
    assert not matches({"email": "teammate@fabledesk.example", "account_number": ALEX_ACCOUNT}, alex)
    assert not matches({"email": "", "account_number": ALEX_ACCOUNT}, Identity(ALEX))
    assert not matches({"email": "", "account_number": ""}, alex)


def test_excerpts_leave_out_personal_details():
    for hits in find_records(Identity(ALEX, ALEX_ACCOUNT)).values():
        for hit in hits:
            assert "Alex" not in hit.excerpt
            assert "@" not in hit.excerpt
            assert ALEX_ACCOUNT not in hit.excerpt
            assert "Synthetic" not in hit.excerpt  # ticket subject and body start this way


def test_the_account_number_is_never_saved_and_the_log_has_no_name_or_email(conn):
    request_id = make_request(conn, account_number="FD-10043")  # wrong number first
    check_identity(conn, request_id, ALEX_ACCOUNT, actor="sam", at=NOW)
    run_discovery(conn, request_id, actor="sam", at=NOW)
    dump = "\n".join(conn.iterdump())
    assert ALEX_ACCOUNT not in dump
    assert "FD-10043" not in dump

    log = "\n".join(f"{row['summary']} {row['payload_json']}" for row in events(conn, request_id))
    assert ALEX not in log
    assert "Alex Rivera" not in log
