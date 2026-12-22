"""The command line and the web pages both go through the same services."""

import re

import pytest
from helpers import ALEX, ALEX_ACCOUNT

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
def client(db_path):
    return create_app(db_path).test_client()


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
