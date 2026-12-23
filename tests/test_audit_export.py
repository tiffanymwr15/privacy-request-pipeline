"""Audit export reads the append-only log and does not change it."""

import json
from datetime import date

from dsr_pipeline.app import create_app
from dsr_pipeline.audit_export import export_audit, write_audit_export
from dsr_pipeline.cli import main
from dsr_pipeline.db import open_db
from dsr_pipeline.metrics import as_of_moment
from dsr_pipeline.requests import list_all_events
from dsr_pipeline.seed import seed_requests
from helpers import make_request

AS_OF = as_of_moment(date(2026, 12, 22))


def test_export_includes_every_event_and_leaves_the_log_alone(conn, tmp_path):
    make_request(conn)
    before = [(row["id"], row["payload_sha256"]) for row in list_all_events(conn)]
    payload = export_audit(conn)
    after = [(row["id"], row["payload_sha256"]) for row in list_all_events(conn)]
    assert after == before
    assert payload["event_count"] == len(before)
    assert payload["events"][0]["event_type"] == "request_received"
    assert "requester_email" not in json.dumps(payload)
    path = tmp_path / "audit.json"
    write_audit_export(conn, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["event_count"] == payload["event_count"]


def test_cli_and_web_export_the_seeded_log(tmp_path, capsys):
    db_path = tmp_path / "audit.db"
    conn = open_db(db_path)
    seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    count = len(list_all_events(conn))
    conn.close()
    out = tmp_path / "from-cli.json"
    assert main(["--db", str(db_path), "export-audit", "--out", str(out)]) == 0
    assert f"{count} audit events" in capsys.readouterr().out
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["event_count"] == count

    client = create_app(db_path, tmp_path / "outbox").test_client()
    api = client.get("/api/audit").get_json()
    assert api["event_count"] == count
    download = client.get("/audit.json")
    assert download.status_code == 200
    assert "attachment" in download.headers["Content-Disposition"]
