"""The command line and the web pages both go through the same services."""

import re

import pytest
from helpers import ALEX, ALEX_ACCOUNT, AVERY, CASEY

from dsr_pipeline.app import create_app
from dsr_pipeline.cli import main
from dsr_pipeline.db import open_db
from dsr_pipeline.display import days_left_phrase, moment_text
from dsr_pipeline.requests import find_by_ref, list_requests

FORM = {
    "request_type": "access",
    "jurisdiction": "ccpa_cpra",
    "email": ALEX,
    "name": "Alex Rivera (synthetic)",
    "owner": "pat",
    "operator": "sam",
    "account_number": ALEX_ACCOUNT,
    "received_at": "2026-03-02T10:00",
}


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def outbox(tmp_path):
    return tmp_path / "outbox"


@pytest.fixture
def client(db_path, outbox):
    return create_app(db_path, outbox).test_client()


def post(client, url, data):
    page = client.get("/intake").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post(url, data=data | {"csrf_token": token}, follow_redirects=True)


def rows(db_path):
    conn = open_db(db_path)
    try:
        return list_requests(conn)
    finally:
        conn.close()


def test_cli_runs_a_request_from_intake_to_review(db_path, capsys):
    db = ["--db", str(db_path)]
    intake = [
        *db, "intake", "--type", "access", "--region", "US-CA", "--email", ALEX,
        "--name", "Alex Rivera (synthetic)", "--owner", "pat", "--operator", "sam",
        "--received-at", "2026-03-02T15:00:00Z",
    ]  # fmt: skip
    assert main(intake) == 1
    assert "suggests ccpa_cpra" in capsys.readouterr().err
    assert rows(db_path) == []

    assert main([*intake, "--jurisdiction", "ccpa_cpra"]) == 0
    assert "2026-04-16" in capsys.readouterr().out
    ref = ["DSR-2026-0001", "--operator", "sam"]
    assert main([*db, "discover", *ref]) == 1
    assert main([*db, "verify", *ref, "--account-number", ALEX_ACCOUNT]) == 0
    assert main([*db, "discover", *ref]) == 0
    assert main([*db, "assign", *ref, "--owner", "lee"]) == 0
    assert main([*db, "list"]) == 0
    assert main([*db, "show", "dsr-2026-0001"]) == 0
    shown = capsys.readouterr().out
    assert re.search(r"TCK-5001 .*\[may contain PHI\]", shown)
    assert not re.search(r"EVT-7001 .*PHI", shown)
    assert "PHI handling, Support tickets: An Acme Health ticket" in shown
    assert main([*db, "show", "DSR-2026-9999"]) == 1
    assert (rows(db_path)[0]["status"], rows(db_path)[0]["owner"]) == ("pending_review", "lee")


def test_cli_runs_an_escalated_deletion_to_close(db_path, tmp_path, capsys):
    db = ["--db", str(db_path), "--outbox", str(tmp_path / "outbox")]
    avery = "avery.shah@fabledesk.example"
    assert main([
        *db, "intake", "--type", "deletion", "--jurisdiction", "ccpa_cpra", "--email", avery,
        "--name", "Avery Shah (synthetic)", "--owner", "pat", "--operator", "sam",
        "--account-number", "FD-10047",
    ]) == 0  # fmt: skip
    capsys.readouterr()
    ref = rows(db_path)[0]["external_ref"]  # the year is today's
    assert main([*db, "discover", ref, "--operator", "sam"]) == 0
    assert main([*db, "fulfill", ref, "--operator", "sam"]) == 0
    assert "users:avery.shah@fabledesk.example  rule EX-SECURITY" in capsys.readouterr().out
    assert main([*db, "fulfill", ref, "--operator", "lead", "--decide", "users:oops"]) == 1
    decide = ["--decide", f"users:{avery}=retain"]
    assert main([*db, "fulfill", ref, "--operator", "lead", *decide]) == 0
    assert "deleted 3, kept 1" in capsys.readouterr().out

    assert main([*db, "draft-letter", ref, "--type", "fulfillment", "--operator", "sam"]) == 0
    assert "Rule EX-SECURITY, Fraud signal on the account:" in capsys.readouterr().out
    assert main([*db, "close", ref, "--operator", "sam"]) == 1
    assert main([*db, "approve-letter", "1", "--operator", "sam"]) == 1
    assert main([*db, "approve-letter", "1", "--operator", "lee"]) == 0
    assert main([*db, "approve-letter", "7", "--operator", "lee"]) == 1
    assert main([*db, "close", ref, "--operator", "sam"]) == 0
    assert "closed as partially fulfilled" in capsys.readouterr().out
    assert len(list((tmp_path / "outbox" / "letters").iterdir())) == 1
    assert main([*db, "show", ref]) == 0
    shown = capsys.readouterr().out
    assert "retain_exempt" in shown and "approved by lee" in shown


def test_web_form_runs_a_request_from_intake_to_review(client, db_path):
    assert "No requests yet" in client.get("/").get_data(as_text=True)
    page = post(client, "/intake", FORM)
    assert page.status_code == 200
    assert "Identity verified." in page.get_data(as_text=True)
    # 10:00 in New York on 2 March is 15:00 UTC.
    assert rows(db_path)[0]["received_at"] == "2026-03-02T15:00:00Z"

    url = "/requests/DSR-2026-0001"
    page = post(client, f"{url}/discover", {"operator": "sam"}).get_data(as_text=True)
    assert "TCK-5001" in page
    assert page.count('<span class="flag">May contain PHI</span>') == 1
    assert "Support tickets may contain PHI." in page
    page = post(client, f"{url}/assign", {"operator": "sam", "owner": "lee"})
    assert "Owner changed from pat to lee." in page.get_data(as_text=True)
    assert "DSR-2026-0001" in client.get("/").get_data(as_text=True)


def test_web_form_asks_the_operator_to_confirm_the_suggestion(client, db_path):
    page = post(client, "/intake", FORM | {"jurisdiction": "", "region_hint": "CA-ON"})
    text = page.get_data(as_text=True)
    assert page.status_code == 400
    assert "suggests PIPEDA" in text
    assert '<option value="pipeda" selected>' in text
    assert rows(db_path) == []
    assert ALEX_ACCOUNT not in text
    assert "Enter the account number again" in text

    page = post(client, "/intake", FORM | {"jurisdiction": "", "region_hint": "CA-QC"})
    assert "does not suggest one" in page.get_data(as_text=True)


def test_web_errors_are_shown_and_save_nothing(client, db_path):
    page = post(client, "/intake", FORM | {"email": "nope"})
    assert page.status_code == 400
    assert "A valid email is required." in page.get_data(as_text=True)
    assert post(client, "/intake", FORM | {"received_at": "soon"}).status_code == 400
    assert rows(db_path) == []
    assert client.get("/requests/DSR-2026-0404").status_code == 404


def test_web_actions_need_an_operator_and_the_right_state(client, db_path):
    post(client, "/intake", FORM | {"account_number": "FD-99999"})
    url = "/requests/DSR-2026-0001"
    page = post(client, f"{url}/discover", {"operator": ""})
    assert "Operator is required." in page.get_data(as_text=True)
    page = post(client, f"{url}/discover", {"operator": "sam"})
    assert "cannot move to discovery" in page.get_data(as_text=True)
    page = post(client, f"{url}/verify", {"operator": "sam", "account_number": ALEX_ACCOUNT})
    assert "Identity verified." in page.get_data(as_text=True)


def test_dates_read_naturally_and_use_the_display_zone():
    assert [days_left_phrase(n) for n in (45, 1, 0, -1, -3)] == [
        "45 days left",
        "1 day left",
        "Due today",
        "1 day overdue",
        "3 days overdue",
    ]
    assert moment_text("2026-12-02T04:05:00Z") == "Dec 1, 2026 at 11:05 PM EST"
    assert moment_text("2026-07-01T16:00:00Z") == "Jul 1, 2026 at 12:00 PM EDT"


def test_web_posts_need_the_form_token(client, db_path):
    assert client.post("/intake", data=FORM).status_code == 400
    client.get("/intake")
    assert client.post("/intake", data=FORM | {"csrf_token": "guess"}).status_code == 400
    assert rows(db_path) == []


def test_web_pages_escape_what_people_type(client, db_path):
    page = post(client, "/intake", FORM | {"name": "<script>alert(1)</script>"})
    assert "<script>" not in page.get_data(as_text=True)
    conn = open_db(db_path)
    assert find_by_ref(conn, "DSR-2026-0001")["requester_name"].startswith("<script>")
    conn.close()


def _open_reviewed(client, db_path, form):
    post(client, "/intake", form)
    ref = rows(db_path)[0]["external_ref"]
    url = f"/requests/{ref}"
    if form["request_type"] != "opt_out":
        post(client, f"{url}/verify", {"operator": "sam", "account_number": form["account_number"]})
    post(client, f"{url}/discover", {"operator": "sam"})
    return ref, url


def test_web_runs_an_access_request_from_review_to_close(client, db_path, outbox):
    ref, url = _open_reviewed(client, db_path, FORM)
    page = client.get(url).get_data(as_text=True)
    assert "Build the access package" in page
    assert "Support tickets may contain PHI." in page

    page = post(client, f"{url}/fulfill", {"operator": "sam"}).get_data(as_text=True)
    assert "Access package built with 6 records." in page
    assert "Draft the fulfillment letter" in page
    assert (outbox / "packages" / ref / "access-package.json").is_file()

    page = post(client, f"{url}/close", {"operator": "sam"}).get_data(as_text=True)
    assert "Send an approved fulfillment letter first." in page
    assert rows(db_path)[0]["status"] == "fulfilling"

    page = post(
        client, f"{url}/draft-letter", {"operator": "sam", "letter_type": "fulfillment"}
    ).get_data(as_text=True)
    assert "letter 1 drafted" in page
    assert "Product analytics: 3 records" in page
    assert "Approve the fulfillment letter" in page

    page = post(client, f"{url}/letters/1/approve", {"operator": "sam"}).get_data(as_text=True)
    assert "The person who drafted a letter cannot approve it." in page
    page = post(client, f"{url}/letters/1/approve", {"operator": "lee"}).get_data(as_text=True)
    assert "approved and written to the outbox" in page
    assert "Close the request" in page
    assert (outbox / "letters" / f"{ref}-001-fulfillment.txt").is_file()

    page = post(client, f"{url}/close", {"operator": "sam"}).get_data(as_text=True)
    assert "Closed as fulfilled." in page
    assert rows(db_path)[0]["outcome"] == "fulfilled"


def test_web_runs_the_escalated_deletion_example_to_close(client, db_path, outbox):
    email, number = AVERY
    form = FORM | {
        "request_type": "deletion",
        "email": email,
        "name": "Avery Shah (synthetic)",
        "account_number": number,
    }
    ref, url = _open_reviewed(client, db_path, form)
    page = post(client, f"{url}/fulfill", {"operator": "sam"}).get_data(as_text=True)
    assert "Escalated to a privacy lead" in page
    assert "Privacy lead decision" in page
    assert f"users · {email}" in page or email in page
    assert "EX-SECURITY" in page
    assert "A privacy lead must decide" in page
    assert rows(db_path)[0]["status"] == "pending_review"
    assert rows(db_path)[0]["escalated"] == 1

    page = post(
        client,
        f"{url}/fulfill",
        {
            "operator": "lead",
            "store": "users",
            "record_key": email,
            "ruling_0": "retain",
        },
    ).get_data(as_text=True)
    assert "Deleted 3 records. Kept 1 under exemptions." in page
    assert "EX-SECURITY" in page
    assert "lead" in page
    assert "A privacy lead must decide" not in page
    assert "Draft the fulfillment letter" in page

    post(client, f"{url}/draft-letter", {"operator": "sam", "letter_type": "fulfillment"})
    page = client.get(url).get_data(as_text=True)
    assert "Rule EX-SECURITY, Fraud signal on the account:" in page
    post(client, f"{url}/letters/1/approve", {"operator": "lee"})
    page = post(client, f"{url}/close", {"operator": "sam"}).get_data(as_text=True)
    assert "Closed as partially fulfilled." in page
    assert rows(db_path)[0]["outcome"] == "partially_fulfilled"


def test_web_denies_only_after_an_approved_denial_letter(client, db_path):
    email, number = CASEY
    form = FORM | {
        "request_type": "deletion",
        "email": email,
        "name": "Casey Moreno (synthetic)",
        "account_number": number,
    }
    ref, url = _open_reviewed(client, db_path, form)
    page = post(client, f"{url}/fulfill", {"operator": "sam"}).get_data(as_text=True)
    assert "Deleted 0 records. Kept 2 under exemptions." in page
    assert "Draft the denial letter" in page

    page = post(client, f"{url}/deny", {"operator": "sam"}).get_data(as_text=True)
    assert "Send an approved denial letter first." in page
    assert rows(db_path)[0]["status"] == "pending_review"

    page = post(
        client,
        f"{url}/draft-letter",
        {
            "operator": "sam",
            "letter_type": "denial",
            "reason": "Your support ticket is still open, so we need these records to finish it.",
        },
    ).get_data(as_text=True)
    assert "EX-SERVICE" in page
    post(client, f"{url}/letters/1/approve", {"operator": "lee"})
    page = post(client, f"{url}/deny", {"operator": "sam"}).get_data(as_text=True)
    assert "Closed as denied." in page
    assert rows(db_path)[0]["outcome"] == "denied"


def test_web_letter_reject_needs_a_reason_and_a_second_person_can_send_it_back(client, db_path):
    ref, url = _open_reviewed(client, db_path, FORM)
    post(client, f"{url}/fulfill", {"operator": "sam"})
    post(client, f"{url}/draft-letter", {"operator": "sam", "letter_type": "fulfillment"})
    page = post(client, f"{url}/letters/1/reject", {"operator": "lee", "reason": ""}).get_data(
        as_text=True
    )
    assert "Reason is required." in page
    page = post(
        client, f"{url}/letters/1/reject", {"operator": "lee", "reason": "Wrong record count"}
    ).get_data(as_text=True)
    assert "rejected" in page.lower()
    assert "Draft the fulfillment letter" in page


def test_web_fulfillment_pages_keep_the_phi_warning_on_ticket_hits(client, db_path):
    ref, url = _open_reviewed(client, db_path, FORM)
    post(client, f"{url}/fulfill", {"operator": "sam"})
    page = client.get(url).get_data(as_text=True)
    assert page.count('<span class="flag">May contain PHI</span>') >= 1
    assert "Support tickets may contain PHI." in page
    assert "do not copy ticket text into notes, letters, or the audit log" in page
