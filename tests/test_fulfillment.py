"""Access packages, deletion with exemptions, opt-out, and closing."""

import hashlib
import json

import pytest
from helpers import (
    ALEX,
    ALEX_ACCOUNT,
    AVERY,
    CASEY,
    LANE,
    MORGAN,
    NOW,
    add_letter,
    event_types,
    events,
    make_request,
    reviewed,
)

from dsr_pipeline.connectors import MarketingConnector, UsersConnector
from dsr_pipeline.discovery import run_discovery
from dsr_pipeline.fulfillment import (
    complete_request,
    deny_request,
    fulfill_access,
    fulfill_deletion,
    fulfill_opt_out,
)
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.lifecycle import IllegalTransition
from dsr_pipeline.requests import get_request
from dsr_pipeline.store_changes import load_changes


def actions(conn, request_id):
    return conn.execute(
        "SELECT store, action, exemption_code FROM fulfillment_actions WHERE request_id = ?",
        (request_id,),
    ).fetchall()


def current(conn, connector_type, key):
    found = connector_type(load_inventory(), load_changes(conn)).records([key])
    return found[0][1] if found else None


def fixture_hashes():
    return {
        store.id: hashlib.sha256(store.path.read_bytes()).hexdigest()
        for store in load_inventory().stores
    }


def test_access_package_has_the_records_and_the_inventory_disclosures(conn, tmp_path):
    request_id = reviewed(conn)
    folder = fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)
    package = json.loads((folder / "access-package.json").read_text(encoding="utf-8"))

    assert package["company"] == "Fabledesk"
    assert package["stores_searched"] == ["users", "analytics", "tickets", "marketing"]
    by_store = {store["store"]: store for store in package["stores"]}
    assert {key: len(store["records"]) for key, store in by_store.items()} == {
        "users": 1, "analytics": 3, "tickets": 1, "marketing": 1,
    }  # fmt: skip
    marketing = by_store["marketing"]
    assert "Cedar Ads" in [r["name"] for r in marketing["recipients"]]
    assert marketing["retention"].startswith("Fabledesk policy")
    assert marketing["purposes"] and marketing["sources"] and marketing["categories"]
    assert by_store["users"]["records"][0]["account_number"] == ALEX_ACCOUNT
    assert {key: store["may_contain_phi"] for key, store in by_store.items()} == {
        "users": False, "analytics": False, "tickets": True, "marketing": False,
    }  # fmt: skip

    summary = (folder / "summary.md").read_text(encoding="utf-8")
    assert "Who else receives it" in summary and "TCK-5001" in summary
    assert summary.count("Health information:") == 1
    assert get_request(conn, request_id)["status"] == "fulfilling"
    assert {row["action"] for row in actions(conn, request_id)} == {"export"}
    log = json.dumps([dict(row) for row in events(conn, request_id)])
    assert ALEX not in log and ALEX_ACCOUNT not in log


def test_full_deletion_removes_everything_and_leaves_the_fixture_files_alone(conn):
    before = fixture_hashes()
    request_id = reviewed(conn, "deletion")
    result = fulfill_deletion(conn, request_id, actor="sam", at=NOW)

    assert (result.status, result.deleted, result.retained) == ("fulfilled", 6, 0)
    assert get_request(conn, request_id)["status"] == "fulfilling"
    assert fixture_hashes() == before
    assert current(conn, UsersConnector, ALEX) is None

    # The account is gone, so a new request for the same email cannot verify
    # and an opt-out search finds nothing.
    again = make_request(conn, account_number=ALEX_ACCOUNT)
    assert get_request(conn, again)["identity_status"] == "failed"
    opt_out = make_request(conn, request_type="opt_out")
    assert sum(run_discovery(conn, opt_out, actor="sam", at=NOW).values()) == 0


def test_partial_deletion_keeps_the_open_ticket_and_its_account(conn):
    request_id = reviewed(conn, "deletion", MORGAN)
    result = fulfill_deletion(conn, request_id, actor="sam", at=NOW)

    assert (result.status, result.deleted, result.retained) == ("partially_fulfilled", 2, 2)
    kept = {(row["store"], row["exemption_code"]) for row in actions(conn, request_id) if row["action"] == "retain_exempt"}
    assert kept == {("users", "EX-SERVICE"), ("tickets", "EX-SERVICE")}
    applied = conn.execute(
        "SELECT rule_id, store, rationale, decided_by FROM exemptions_applied WHERE request_id = ?",
        (request_id,),
    ).fetchall()
    assert {row["decided_by"] for row in applied} == {"system"}
    assert all("§ 1798.105(d)(1)" in row["rationale"] for row in applied)
    assert current(conn, UsersConnector, MORGAN[0])["email"] == MORGAN[0]


def test_denied_deletion_when_every_record_is_kept(conn, tmp_path):
    from dsr_pipeline.letters import approve_letter, draft_letter

    request_id = reviewed(conn, "deletion", CASEY)
    result = fulfill_deletion(conn, request_id, actor="sam", at=NOW)

    assert (result.status, result.deleted, result.retained) == ("denied", 0, 2)
    assert get_request(conn, request_id)["status"] == "pending_review"
    with pytest.raises(IllegalTransition, match="already been decided"):
        fulfill_deletion(conn, request_id, actor="sam", at=NOW)
    with pytest.raises(IllegalTransition, match="denial letter first"):
        deny_request(conn, request_id, actor="sam", at=NOW)

    letter = draft_letter(
        conn, request_id, "denial", actor="sam", at=NOW,
        reason="Your support ticket is still open, so we need these records to finish it.",
    )  # fmt: skip
    body = conn.execute("SELECT body FROM communications WHERE id = ?", (letter,)).fetchone()[0]
    assert "EX-SERVICE" in body and "Kept until" in body
    approve_letter(conn, letter, actor="lee", at=NOW, outbox=tmp_path)
    deny_request(conn, request_id, actor="sam", at=NOW)
    row = get_request(conn, request_id)
    assert (row["status"], row["outcome"]) == ("closed", "denied")


def test_a_fraud_signal_escalates_and_deletes_nothing_until_a_lead_decides(conn):
    email, number = AVERY
    request_id = reviewed(conn, "deletion", AVERY)
    waiting = fulfill_deletion(conn, request_id, actor="sam", at=NOW)

    assert waiting.status == "needs_decision"
    assert [(p.store, p.rule.id) for p in waiting.waiting] == [("users", "EX-SECURITY")]
    assert get_request(conn, request_id)["escalated"] == 1
    assert get_request(conn, request_id)["status"] == "pending_review"
    assert actions(conn, request_id) == [] and load_changes(conn) == []
    assert event_types(conn, request_id)[-1] == "escalated"

    # Running it again without a ruling does not escalate twice.
    fulfill_deletion(conn, request_id, actor="sam", at=NOW)
    assert event_types(conn, request_id).count("escalated") == 1

    with pytest.raises(ValueError, match="privacy-lead decision"):
        fulfill_deletion(conn, request_id, actor="lead", at=NOW, rulings={("tickets", "TCK-5003"): "retain"})
    with pytest.raises(ValueError, match="must be one of"):
        fulfill_deletion(conn, request_id, actor="lead", at=NOW, rulings={("users", email): "maybe"})

    result = fulfill_deletion(conn, request_id, actor="lead", at=NOW, rulings={("users", email): "retain"})
    assert (result.status, result.deleted, result.retained) == ("partially_fulfilled", 3, 1)
    row = current(conn, UsersConnector, email)
    assert {field: value for field, value in row.items() if value} == {
        "account_number": number,
        "fraud_signal": "true",
    }
    decided = conn.execute(
        "SELECT rule_id, decided_by FROM exemptions_applied WHERE request_id = ?", (request_id,)
    ).fetchall()
    assert [tuple(r) for r in decided] == [("EX-SECURITY", "lead")]
    payload = json.loads(events(conn, request_id)[-2]["payload_json"])
    assert payload["privacy_lead_rulings"] == [
        {"store": "users", "rule_id": "EX-SECURITY", "ruling": "retain"}
    ]


def test_a_lead_can_rule_that_the_flagged_account_is_deleted(conn):
    request_id = reviewed(conn, "deletion", AVERY)
    result = fulfill_deletion(
        conn, request_id, actor="lead", at=NOW, rulings={("users", AVERY[0]): "delete"}
    )
    assert (result.status, result.deleted, result.retained) == ("fulfilled", 4, 0)
    assert get_request(conn, request_id)["escalated"] == 1


def test_opt_out_sets_the_flags_and_logs_who_would_be_told(conn):
    before = fixture_hashes()
    request_id = reviewed(conn, "opt_out")
    told = fulfill_opt_out(conn, request_id, actor="sam", at=NOW)

    assert told == ["Cedar Ads"]
    user = current(conn, UsersConnector, ALEX)
    assert (user["sale_opt_out"], user["share_opt_out"]) == ("true", "true")
    assert user["marketing_opt_in"] == "true"  # an opt-out of sale is not an unsubscribe
    listing = current(conn, MarketingConnector, "ML-2001")
    assert (listing["sale_eligible"], listing["share_eligible"], listing["suppressed"]) == (
        "false", "false", "false",
    )  # fmt: skip
    assert {row["store"] for row in actions(conn, request_id)} == {"users", "marketing"}
    stub = events(conn, request_id)[-2]
    assert stub["event_type"] == "processor_notice_stub"
    assert json.loads(stub["payload_json"]) == {"sent": False, "would_notify": ["cedar_ads"]}
    assert "Nothing was sent" in stub["summary"]
    assert get_request(conn, request_id)["status"] == "fulfilling"
    assert fixture_hashes() == before


def test_opt_out_for_someone_with_no_account(conn):
    request_id = reviewed(conn, "opt_out", (LANE, None))
    assert fulfill_opt_out(conn, request_id, actor="sam", at=NOW) == ["Cedar Ads"]
    assert current(conn, MarketingConnector, "ML-2007")["sale_eligible"] == "false"


def test_fulfillment_checks_the_type_and_the_state(conn, tmp_path):
    request_id = reviewed(conn)
    with pytest.raises(IllegalTransition, match="access request"):
        fulfill_deletion(conn, request_id, actor="sam", at=NOW)
    with pytest.raises(IllegalTransition, match="access request"):
        fulfill_opt_out(conn, request_id, actor="sam", at=NOW)
    fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)
    with pytest.raises(IllegalTransition, match="not waiting for review"):
        fulfill_access(conn, request_id, actor="sam", at=NOW, outbox=tmp_path)

    unverified = make_request(conn, request_type="deletion")
    with pytest.raises(IllegalTransition, match="not waiting for review"):
        fulfill_deletion(conn, unverified, actor="sam", at=NOW)


def test_closing_needs_the_fulfillment_letter_and_picks_the_outcome(conn):
    request_id = reviewed(conn, "deletion", MORGAN)
    fulfill_deletion(conn, request_id, actor="sam", at=NOW)
    with pytest.raises(IllegalTransition, match="fulfillment letter first"):
        complete_request(conn, request_id, actor="sam", at=NOW)
    add_letter(conn, request_id, "denial", "approved", sent=True)
    with pytest.raises(IllegalTransition, match="fulfillment letter first"):
        complete_request(conn, request_id, actor="sam", at=NOW)
    add_letter(conn, request_id, "fulfillment", "approved", sent=True)
    assert complete_request(conn, request_id, actor="sam", at=NOW) == "partially_fulfilled"
    assert get_request(conn, request_id)["outcome"] == "partially_fulfilled"


def test_nothing_found_still_completes(conn):
    request_id = reviewed(conn, "opt_out", ("nobody@fabledesk.example", None))
    assert fulfill_opt_out(conn, request_id, actor="sam", at=NOW) == []
    add_letter(conn, request_id, "fulfillment", "approved", sent=True)
    assert complete_request(conn, request_id, actor="sam", at=NOW) == "fulfilled"
