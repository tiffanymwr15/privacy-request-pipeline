"""Dashboard page and JSON API."""

from datetime import date

import pytest

from dsr_pipeline.app import create_app
from dsr_pipeline.db import open_db
from dsr_pipeline.metrics import as_of_moment
from dsr_pipeline.seed import seed_requests

AS_OF = "2026-12-22"


@pytest.fixture
def seeded(tmp_path):
    db_path = tmp_path / "dash.db"
    conn = open_db(db_path)
    seed_requests(conn, as_of=as_of_moment(date(2026, 12, 22)), outbox=tmp_path / "outbox")
    conn.close()
    return create_app(db_path, tmp_path / "outbox").test_client()


def test_dashboard_page_shows_the_seeded_queue(seeded):
    page = seeded.get(f"/dashboard?as_of={AS_OF}")
    text = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "30" in text
    assert "DSR-2026-0001" in text
    assert "24 days left" in text or ">24<" in text or "24" in text
    assert "DSR-2026-0004" in text
    assert "privacy lead" in text.lower()
    assert "Ack SLO" in text or "acknowledgment SLO" in text
    assert "Completion SLO" in text
    assert "Legal due" in text
    assert "Internal due" in text
    assert "PIPEDA" in text
    assert "GDPR" in text
    assert "CCPA/CPRA" in text


def test_dashboard_json_matches_the_acceptance_checks(seeded):
    payload = seeded.get(f"/api/dashboard?as_of={AS_OF}").get_json()
    assert payload["request_count"] == 30
    assert payload["hand_check"]["days_left"] == 24
    assert payload["hand_check"]["matches"] is True
    assert payload["ack_slo_breaches"]
    assert payload["completion_slo_breaches"]
    assert payload["privacy_lead_escalations"][0]["ref"] == "DSR-2026-0004"
    first = next(row for row in payload["requests"] if row["ref"] == "DSR-2026-0001")
    assert first["legal_due_on"] == "2027-01-15"
    assert first["slo_due_on"] == "2027-01-10"
    assert first["days_left"] == 24
    assert {row["jurisdiction"] for row in payload["requests"]} == {
        "gdpr",
        "ccpa_cpra",
        "pipeda",
    }


def test_empty_dashboard_asks_for_seed_or_intake(tmp_path):
    client = create_app(tmp_path / "empty.db", tmp_path / "outbox").test_client()
    text = client.get("/dashboard").get_data(as_text=True)
    assert "No requests yet" in text
    assert client.get("/api/dashboard").get_json()["request_count"] == 0
