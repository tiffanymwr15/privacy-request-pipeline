"""CLI report aging and metrics."""

from datetime import date

from dsr_pipeline.cli import main
from dsr_pipeline.db import open_db
from dsr_pipeline.metrics import as_of_moment, dashboard_payload, format_report
from dsr_pipeline.seed import seed_requests

AS_OF = as_of_moment(date(2026, 12, 22))


def test_report_lists_aging_slo_breaches_and_the_hand_check(conn, tmp_path):
    seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    text = format_report(dashboard_payload(conn, as_of=AS_OF))
    assert "Requests: 30" in text
    assert "Acknowledgment SLO breaches:" in text
    assert "Completion SLO breaches:" in text
    assert "still inside the legal deadline" in text
    assert "Privacy-lead escalations: 1" in text
    assert "DSR-2026-0004" in text
    assert "24 days left" in text
    assert "pipeda" in text
    assert "Aging of open requests" in text


def test_cli_report_prints_and_can_save(tmp_path, capsys):
    db_path = tmp_path / "report.db"
    conn = open_db(db_path)
    seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    conn.close()
    out = tmp_path / "report.txt"
    assert main(["--db", str(db_path), "report", "--as-of", "2026-12-22", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Requests: 30" in printed
    assert out.read_text(encoding="utf-8") == printed
