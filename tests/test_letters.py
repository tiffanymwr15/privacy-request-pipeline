"""The approval gate, the outbox, and extensions."""

from datetime import datetime, timezone

import pytest
from helpers import ALEX, NOW, event_types, events, make_request, reviewed

from dsr_pipeline.fulfillment import complete_request, fulfill_access, fulfill_deletion
from dsr_pipeline.letters import (
    LetterNotFound,
    approve_letter,
    draft_letter,
    get_letter,
    list_letters,
    reject_letter,
)
from dsr_pipeline.lifecycle import IllegalTransition, transition
from dsr_pipeline.requests import get_request

# CCPA access received 2 March 2026: legal due 16 April, extension notice due 16 April.
ON_TIME = datetime(2026, 4, 16, 20, 0, tzinfo=timezone.utc)  # 4 p.m. in New York
LATE = datetime(2026, 4, 17, 14, 0, tzinfo=timezone.utc)


def body(conn, letter_id):
    return get_letter(conn, letter_id)["body"]


def test_a_letter_is_not_sent_until_a_second_person_approves_it(conn, tmp_path):
    request_id = reviewed(conn)
    fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)
    letter_id = draft_letter(conn, request_id, "fulfillment", actor="sam", at=NOW)

    letter = get_letter(conn, letter_id)
    assert (letter["approval_status"], letter["sent_at"], letter["drafted_by"]) == (
        "pending_approval", None, "sam",
    )  # fmt: skip
    assert not (tmp_path / "letters").exists()
    with pytest.raises(IllegalTransition, match="fulfillment letter first"):
        complete_request(conn, request_id, actor="sam", at=NOW)
    with pytest.raises(IllegalTransition, match="drafted a letter cannot approve"):
        approve_letter(conn, letter_id, actor=" SAM ", at=NOW, outbox=tmp_path)

    path = approve_letter(conn, letter_id, actor="lee", at=NOW, outbox=tmp_path)
    assert path == tmp_path / "letters" / "DSR-2026-0001-001-fulfillment.txt"
    assert path.read_text(encoding="utf-8") == body(conn, letter_id)
    letter = get_letter(conn, letter_id)
    assert (letter["approval_status"], letter["approved_by"]) == ("approved", "lee")
    assert letter["sent_at"] == "2026-03-02T15:00:00Z"
    with pytest.raises(IllegalTransition, match="is approved"):
        approve_letter(conn, letter_id, actor="lee", at=NOW, outbox=tmp_path)

    assert complete_request(conn, request_id, actor="sam", at=NOW) == "fulfilled"
    sent = events(conn, request_id)[-2]
    assert sent["event_type"] == "letter_sent" and sent["actor"] == "lee"
    assert '"body_sha256"' in sent["payload_json"] and '"drafted_by":"sam"' in sent["payload_json"]


def test_an_access_letter_counts_every_record_in_the_package(conn, tmp_path):
    request_id = reviewed(conn)
    fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)
    letter_id = draft_letter(conn, request_id, "fulfillment", actor="sam", at=NOW)

    assert "- Product analytics: 3 records" in body(conn, letter_id)
    assert "- Account directory: 1 record\n" in body(conn, letter_id)


def test_the_log_keeps_a_hash_of_the_letter_not_the_text(conn, tmp_path):
    request_id = make_request(conn, request_type="opt_out")
    letter_id = draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    approve_letter(conn, letter_id, actor="lee", at=NOW, outbox=tmp_path)
    assert "Alex Rivera (synthetic)" in body(conn, letter_id)
    log = " ".join(f"{e['summary']} {e['payload_json']}" for e in events(conn, request_id))
    assert "Alex Rivera" not in log and ALEX not in log


def test_a_rejected_letter_is_never_sent_and_can_be_redrafted(conn, tmp_path):
    request_id = make_request(conn)
    first = draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    with pytest.raises(IllegalTransition, match="already waiting for approval"):
        draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    with pytest.raises(ValueError, match="reason is required"):
        reject_letter(conn, first, actor="lee", at=NOW, reason=" ")
    reject_letter(conn, first, actor="lee", at=NOW, reason="Wrong date")
    with pytest.raises(IllegalTransition, match="is rejected"):
        approve_letter(conn, first, actor="lee", at=NOW, outbox=tmp_path)
    assert get_letter(conn, first)["sent_at"] is None
    assert "letter_rejected" in event_types(conn, request_id)

    second = draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    approve_letter(conn, second, actor="lee", at=NOW, outbox=tmp_path)
    with pytest.raises(IllegalTransition, match="already sent"):
        draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    assert [row["approval_status"] for row in list_letters(conn, request_id)] == [
        "rejected", "approved",
    ]  # fmt: skip
    with pytest.raises(LetterNotFound):
        get_letter(conn, 99)


def test_acknowledging_an_opt_out_moves_it_to_acknowledged(conn, tmp_path):
    request_id = make_request(conn, request_type="opt_out")
    letter_id = draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
    assert get_request(conn, request_id)["status"] == "received"
    approve_letter(conn, letter_id, actor="lee", at=NOW, outbox=tmp_path)
    assert get_request(conn, request_id)["status"] == "acknowledged"
    assert "does not need an identity check" in body(conn, letter_id)


def test_letters_wait_for_the_right_state(conn, tmp_path):
    request_id = reviewed(conn)
    with pytest.raises(IllegalTransition, match="while pending_review"):
        draft_letter(conn, request_id, "fulfillment", actor="sam", at=NOW)
    with pytest.raises(ValueError, match="needs a reason"):
        draft_letter(conn, request_id, "denial", actor="sam", at=NOW)
    with pytest.raises(ValueError, match="letter type"):
        draft_letter(conn, request_id, "postcard", actor="sam", at=NOW)

    # A denial drafted in review cannot go out once the request is being fulfilled.
    denial = draft_letter(conn, request_id, "denial", actor="sam", at=NOW, reason="Test.")
    fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)
    with pytest.raises(IllegalTransition, match="while fulfilling"):
        approve_letter(conn, denial, actor="lee", at=NOW, outbox=tmp_path)


def test_an_extension_with_an_on_time_notice_moves_the_due_date(conn, tmp_path):
    request_id = make_request(conn)
    before = get_request(conn, request_id)
    letter_id = draft_letter(
        conn, request_id, "extension", actor="sam", at=ON_TIME,
        reason="The records span four systems and need a second review.",
    )  # fmt: skip
    assert "May 31, 2026" in body(conn, letter_id)
    assert get_request(conn, request_id)["extended_due_at"] is None  # not until approved

    approve_letter(conn, letter_id, actor="lee", at=ON_TIME, outbox=tmp_path)
    after = get_request(conn, request_id)
    assert after["extension_status"] == "notified"
    assert after["extension_reason"].startswith("The records span")
    assert after["legal_due_at"] == before["legal_due_at"]
    assert after["extended_due_at"] == "2026-06-01T03:59:59Z"  # end of 31 May in New York
    assert after["slo_due_at"] == "2026-05-27T03:59:59Z"
    assert event_types(conn, request_id)[-1] == "extension_applied"

    with pytest.raises(IllegalTransition, match="already extended"):
        draft_letter(conn, request_id, "extension", actor="sam", at=ON_TIME, reason="Again.")


def test_a_late_extension_notice_is_refused_and_the_date_stays(conn, tmp_path):
    request_id = make_request(conn)
    with pytest.raises(IllegalTransition, match="due by 2026-04-16. The legal due date stays 2026-04-16"):
        draft_letter(conn, request_id, "extension", actor="sam", at=LATE, reason="Late.")

    # Drafted in time, approved a day late.
    letter_id = draft_letter(conn, request_id, "extension", actor="sam", at=ON_TIME, reason="Busy.")
    with pytest.raises(IllegalTransition, match="extension notice was due"):
        approve_letter(conn, letter_id, actor="lee", at=LATE, outbox=tmp_path)
    row = get_request(conn, request_id)
    assert (row["extension_status"], row["extended_due_at"]) == ("none", None)
    assert get_letter(conn, letter_id)["sent_at"] is None
    assert not (tmp_path / "letters").exists()


def test_a_request_type_with_no_extension_cannot_get_one(conn):
    request_id = make_request(conn, request_type="opt_out")
    with pytest.raises(IllegalTransition, match="CCPA/CPRA opt-out of sale/sharing request cannot be extended"):
        draft_letter(conn, request_id, "extension", actor="sam", at=NOW, reason="Busy.")


def test_jurisdiction_recourse_wording(conn):
    gdpr = make_request(conn, jurisdiction="gdpr", account_number="FD-99999")
    denial = draft_letter(conn, gdpr, "denial", actor="sam", at=NOW, reason="We could not verify you.")
    assert "supervisory authority" in body(conn, denial)
    assert "account number for the email you used" in body(conn, denial)

    pipeda = make_request(conn, jurisdiction="pipeda")
    notice = draft_letter(conn, pipeda, "extension", actor="sam", at=NOW, reason="Consultations.")
    assert "Privacy Commissioner of Canada" in body(conn, notice)


def test_a_deletion_letter_explains_what_was_kept(conn, tmp_path):
    from helpers import MORGAN

    request_id = reviewed(conn, "deletion", MORGAN)
    fulfill_deletion(conn, request_id, actor="sam", at=NOW)
    text = body(conn, draft_letter(conn, request_id, "fulfillment", actor="sam", at=NOW))
    assert "We deleted these records" in text
    assert "Rule EX-SERVICE, Open service request:" in text
    assert "- Account directory: 1 record\n- Support tickets: 1 record\n" in text
    assert text.count("Cal. Civ. Code § 1798.105(d)(1)") == 1


def test_a_closed_request_takes_no_letters(conn):
    request_id = make_request(conn)
    transition(
        conn, request_id, "closed", actor="sam", at=NOW, summary="Withdrawn.",
        outcome="withdrawn", no_letter_reason="Requester withdrew.",
    )  # fmt: skip
    with pytest.raises(IllegalTransition, match="closed"):
        draft_letter(conn, request_id, "acknowledgment", actor="sam", at=NOW)
