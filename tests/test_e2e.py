"""End-to-end: seed, dashboard, report, audit export, then one request from intake to close."""

import json
import re
from datetime import date

from dsr_pipeline.app import create_app
from dsr_pipeline.cli import main
from dsr_pipeline.db import open_db
from dsr_pipeline.metrics import as_of_moment
from dsr_pipeline.requests import list_requests
from dsr_pipeline.seed import seed_requests
from helpers import ALEX, ALEX_ACCOUNT

AS_OF = as_of_moment(date(2026, 12, 22))


def post(client, url, data):
    page = client.get("/intake").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post(url, data=data | {"csrf_token": token}, follow_redirects=True)


def test_seed_dashboard_report_audit_and_one_request_to_close(tmp_path, capsys):
    db_path = tmp_path / "e2e.db"
    outbox = tmp_path / "outbox"
    conn = open_db(db_path)
    seed_requests(conn, as_of=AS_OF, outbox=outbox)
    conn.close()

    client = create_app(db_path, outbox).test_client()
    dash = client.get("/dashboard?as_of=2026-12-22").get_data(as_text=True)
    assert "DSR-2026-0001" in dash
    api = client.get("/api/dashboard?as_of=2026-12-22").get_json()
    assert api["request_count"] == 30
    assert api["hand_check"]["days_left"] == 24
    assert api["privacy_lead_escalations"]

    db = ["--db", str(db_path), "--outbox", str(outbox)]
    assert main([*db, "report", "--as-of", "2026-12-22"]) == 0
    report = capsys.readouterr().out
    assert "Requests: 30" in report
    assert "DSR-2026-0004" in report

    audit_path = tmp_path / "audit.json"
    assert main([*db, "export-audit", "--out", str(audit_path)]) == 0
    exported = json.loads(audit_path.read_text(encoding="utf-8"))
    assert exported["event_count"] > 30
    capsys.readouterr()

    form = {
        "request_type": "access",
        "jurisdiction": "pipeda",
        "email": ALEX,
        "name": "Alex Rivera (synthetic)",
        "owner": "pat",
        "operator": "sam",
        "account_number": ALEX_ACCOUNT,
        "received_at": "2026-12-20T10:00",
    }
    page = post(client, "/intake", form)
    assert page.status_code == 200
    conn = open_db(db_path)
    match = [
        row
        for row in list_requests(conn)
        if row["jurisdiction"] == "pipeda"
        and row["requester_email"] == ALEX
        and row["received_at"].startswith("2026-12-20")
    ]
    assert match
    ref = match[0]["external_ref"]
    conn.close()
    url = f"/requests/{ref}"
    post(client, f"{url}/discover", {"operator": "sam"})
    post(client, f"{url}/fulfill", {"operator": "sam"})
    post(client, f"{url}/draft-letter", {"operator": "sam", "letter_type": "fulfillment"})
    letter_id = 1
    # Seed already wrote letters, so approve the newest pending letter on this request.
    detail = client.get(url).get_data(as_text=True)
    found = re.search(r"Letter (\d+) was drafted", detail)
    assert found
    letter_id = int(found.group(1))
    post(client, f"{url}/letters/{letter_id}/approve", {"operator": "lee"})
    closed = post(client, f"{url}/close", {"operator": "sam"}).get_data(as_text=True)
    assert "Closed as fulfilled." in closed

    after = client.get("/api/dashboard?as_of=2026-12-22").get_json()
    assert after["request_count"] == 31
    later = client.get("/api/audit").get_json()
    assert later["event_count"] > exported["event_count"]
