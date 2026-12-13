"""Which state changes are allowed, and what closing a request needs."""

import itertools

import pytest
from helpers import NOW, add_letter, events, force_status, make_request

from dsr_pipeline.lifecycle import TRANSITIONS, IllegalTransition, transition
from dsr_pipeline.models import STATUSES
from dsr_pipeline.requests import RequestNotFound, change_owner, get_request


def move(conn, request_id, to_status, **extra):
    transition(conn, request_id, to_status, actor="sam", at=NOW, summary="Test move.", **extra)


def test_every_status_has_a_rule():
    assert set(TRANSITIONS) == set(STATUSES)


ILLEGAL = [
    pair for pair in itertools.product(STATUSES, STATUSES) if pair[1] not in TRANSITIONS[pair[0]]
]


@pytest.mark.parametrize(("start", "end"), ILLEGAL)
def test_illegal_jumps_fail_and_change_nothing(conn, start, end):
    request_id = make_request(conn)
    force_status(conn, request_id, start, identity_status="verified")
    before = len(events(conn, request_id))
    with pytest.raises(IllegalTransition):
        move(conn, request_id, end)
    assert get_request(conn, request_id)["status"] == start
    assert len(events(conn, request_id)) == before


def test_a_legal_move_writes_one_matching_event(conn):
    request_id = make_request(conn, request_type="opt_out")
    move(conn, request_id, "acknowledged")
    last = events(conn, request_id)[-1]
    assert (last["from_status"], last["to_status"]) == ("received", "acknowledged")
    assert get_request(conn, request_id)["status"] == "acknowledged"


def test_unknown_status_and_unknown_request_fail(conn):
    request_id = make_request(conn)
    with pytest.raises(IllegalTransition, match="unknown status"):
        move(conn, request_id, "done")
    with pytest.raises(RequestNotFound):
        move(conn, 999, "acknowledged")


@pytest.mark.parametrize("start", ["received", "acknowledged"])
def test_access_cannot_skip_the_identity_check(conn, start):
    request_id = make_request(conn)
    force_status(conn, request_id, start)
    with pytest.raises(IllegalTransition, match="verified identity"):
        move(conn, request_id, "discovery")


def test_verified_status_needs_a_passed_check(conn):
    request_id = make_request(conn)
    with pytest.raises(IllegalTransition, match="has not been verified"):
        move(conn, request_id, "identity_verified")


def test_closing_needs_an_outcome_and_a_letter_or_reason(conn):
    request_id = make_request(conn)
    force_status(conn, request_id, "fulfilling", identity_status="verified")
    with pytest.raises(IllegalTransition, match="needs an outcome"):
        move(conn, request_id, "closed")
    with pytest.raises(IllegalTransition, match="sent letter or a reason"):
        move(conn, request_id, "closed", outcome="fulfilled")
    with pytest.raises(IllegalTransition, match="sent letter or a reason"):
        move(conn, request_id, "closed", outcome="fulfilled", no_letter_reason="  ")
    move(conn, request_id, "closed", outcome="fulfilled", no_letter_reason="Requester asked for none.")
    row = get_request(conn, request_id)
    assert (row["status"], row["outcome"]) == ("closed", "fulfilled")
    assert row["closed_at"] is not None
    assert "Requester asked for none." in events(conn, request_id)[-1]["payload_json"]


@pytest.mark.parametrize(
    ("letter_type", "approval", "sent"),
    [
        ("acknowledgment", "approved", True),
        ("fulfillment", "pending_approval", False),
        ("fulfillment", "approved", False),
        ("fulfillment", "rejected", True),
    ],
)
def test_the_wrong_letter_does_not_close_a_request(conn, letter_type, approval, sent):
    request_id = make_request(conn)
    force_status(conn, request_id, "fulfilling", identity_status="verified")
    add_letter(conn, request_id, letter_type, approval, sent=sent)
    with pytest.raises(IllegalTransition, match="sent letter"):
        move(conn, request_id, "closed", outcome="fulfilled")


def test_an_approved_and_sent_letter_closes_a_request(conn):
    request_id = make_request(conn)
    force_status(conn, request_id, "fulfilling", identity_status="verified")
    add_letter(conn, request_id, "fulfillment", "approved", sent=True)
    move(conn, request_id, "closed", outcome="fulfilled")
    assert get_request(conn, request_id)["status"] == "closed"


def test_a_denial_always_needs_a_letter(conn):
    request_id = make_request(conn, account_number="FD-99999")
    assert get_request(conn, request_id)["status"] == "identity_failed"
    with pytest.raises(IllegalTransition, match="denial needs"):
        move(conn, request_id, "closed", outcome="denied", no_letter_reason="Skipping it.")
    add_letter(conn, request_id, "denial", "approved", sent=True)
    move(conn, request_id, "closed", outcome="denied")


def test_outcome_must_fit_the_state(conn):
    request_id = make_request(conn)
    with pytest.raises(IllegalTransition, match="cannot close as fulfilled"):
        move(conn, request_id, "closed", outcome="fulfilled", no_letter_reason="No.")
    move(conn, request_id, "closed", outcome="withdrawn", no_letter_reason="Requester withdrew.")


def test_owner_change_is_logged_and_stops_at_closing(conn):
    request_id = make_request(conn, owner="pat")
    change_owner(conn, request_id, " lee ", actor="sam", at=NOW)
    assert get_request(conn, request_id)["owner"] == "lee"
    last = events(conn, request_id)[-1]
    assert last["event_type"] == "owner_changed"
    assert last["payload_json"] == '{"from_owner":"pat","to_owner":"lee"}'

    count = len(events(conn, request_id))
    change_owner(conn, request_id, "lee", actor="sam", at=NOW)
    assert len(events(conn, request_id)) == count
    with pytest.raises(ValueError, match="owner is required"):
        change_owner(conn, request_id, " ", actor="sam", at=NOW)
    move(conn, request_id, "closed", outcome="withdrawn", no_letter_reason="Requester withdrew.")
    with pytest.raises(ValueError, match="closed request"):
        change_owner(conn, request_id, "pat", actor="sam", at=NOW)
