"""The seed set is 30 synthetic requests with the Milestone 4 mix."""

from datetime import date

from dsr_pipeline.metrics import HAND_CHECK_DAYS_LEFT, as_of_moment, dashboard_payload
from dsr_pipeline.requests import list_requests
from dsr_pipeline.seed import seed_requests

AS_OF = as_of_moment(date(2026, 12, 22))


def test_seed_creates_thirty_requests_with_the_required_mix(conn, tmp_path):
    refs = seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    rows = list_requests(conn)
    assert len(refs) == 30
    assert len(rows) == 30
    laws = {row["jurisdiction"] for row in rows}
    assert laws == {"gdpr", "ccpa_cpra", "pipeda"}
    types = {row["request_type"] for row in rows}
    assert types == {"access", "deletion", "opt_out"}
    assert all("(synthetic)" in row["requester_name"] for row in rows)
    assert all(row["requester_email"].endswith("@fabledesk.example") for row in rows)


def test_seed_shows_both_slo_breaches_the_escalated_deletion_and_the_hand_check(conn, tmp_path):
    seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    dash = dashboard_payload(conn, as_of=AS_OF)
    assert dash["request_count"] == 30
    assert dash["ack_slo_breaches"]
    assert dash["completion_slo_breaches"]
    assert dash["slo_missed_inside_legal"]
    assert [row["ref"] for row in dash["privacy_lead_escalations"]] == ["DSR-2026-0004"]
    hand = dash["hand_check"]
    assert hand["ref"] == "DSR-2026-0001"
    assert hand["received_on"] == "2026-12-01"
    assert hand["legal_due_on"] == "2027-01-15"
    assert hand["days_left"] == HAND_CHECK_DAYS_LEFT
    assert hand["matches"] is True


def test_seed_refuses_a_database_that_already_has_requests(conn, tmp_path):
    seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    try:
        seed_requests(conn, as_of=AS_OF, outbox=tmp_path / "outbox")
    except ValueError as exc:
        assert "already has requests" in str(exc)
    else:
        raise AssertionError("second seed should refuse")
