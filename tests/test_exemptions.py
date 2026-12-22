"""Each written exemption rule, and the case where no rule applies."""

import pytest

from dsr_pipeline.exemptions import load_rules, propose, rule_by_id
from dsr_pipeline.models import JURISDICTIONS

ACCOUNT = {"fraud_signal": "false"}
FLAGGED = {"fraud_signal": "true"}
OPEN = {"status": "open"}
CLOSED = {"status": "closed"}


def decisions(person):
    return {
        (p.store, p.record_key): (p.rule.id if p.rule else "delete", p.needs_decision)
        for p in propose(person, load_rules())
    }


def test_every_rule_cites_a_basis_for_every_jurisdiction():
    rules = load_rules()
    assert [rule.id for rule in rules] == ["EX-SERVICE", "EX-SECURITY"]
    for rule in rules:
        assert set(rule.basis) == set(JURISDICTIONS)
        assert all(text.strip() for text in rule.basis.values())
        assert rule.rationale and rule.retain_until
    assert "§ 1798.105(d)(1)" in rule_by_id(rules, "EX-SERVICE").basis["ccpa_cpra"]
    assert "§ 1798.105(d)(2)" in rule_by_id(rules, "EX-SECURITY").basis["ccpa_cpra"]


def test_no_rule_means_delete():
    person = {"users": [("u", ACCOUNT)], "analytics": [("e", {})], "tickets": [("t", CLOSED)]}
    assert decisions(person) == {
        ("users", "u"): ("delete", False),
        ("analytics", "e"): ("delete", False),
        ("tickets", "t"): ("delete", False),
    }


def test_an_open_ticket_keeps_the_ticket_and_its_account_without_asking():
    person = {"users": [("u", ACCOUNT)], "tickets": [("t1", OPEN), ("t2", CLOSED)]}
    assert decisions(person) == {
        ("users", "u"): ("EX-SERVICE", False),
        ("tickets", "t1"): ("EX-SERVICE", False),
        ("tickets", "t2"): ("delete", False),
    }


def test_a_fraud_signal_waits_for_a_privacy_lead_and_keeps_two_fields():
    assert decisions({"users": [("u", FLAGGED)]}) == {("users", "u"): ("EX-SECURITY", True)}
    assert rule_by_id(load_rules(), "EX-SECURITY").keep == ("account_number", "fraud_signal")


def test_the_first_matching_rule_wins():
    person = {"users": [("u", FLAGGED)], "tickets": [("t", OPEN)]}
    assert decisions(person)[("users", "u")] == ("EX-SERVICE", False)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("    when: open_ticket", "    when: full_moon"), "unknown condition"),
        (("    decision: automatic", "    decision: maybe"), "decision must be"),
        (('    keep: [account_number, fraud_signal]', '    keep: [shoe_size]'), "does not have"),
        (('      pipeda: "PIPEDA Schedule 1, Principle 4.5.3', '      other: "x'), "no basis"),
    ],
)
def test_a_broken_rule_file_is_refused(tmp_path, change, message):
    from dsr_pipeline.exemptions import exemptions_path

    text = exemptions_path().read_text(encoding="utf-8")
    assert change[0] in text
    path = tmp_path / "exemptions.yaml"
    path.write_text(text.replace(change[0], change[1], 1), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_rules(path)
