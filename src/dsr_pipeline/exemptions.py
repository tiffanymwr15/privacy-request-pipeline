"""Deletion exemption rules, and which records each one keeps.

The rules and their cited bases live in config/exemptions.yaml.
docs/DELETION_EXEMPTIONS.md explains them. This module only matches them.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.models import JURISDICTIONS
from dsr_pipeline.paths import read_yaml, repo_root

DECISIONS = ("automatic", "privacy_lead")

# One person's records, by store, as (record_key, row) pairs.
PersonRecords = Mapping[str, Sequence[tuple[str, dict[str, Any]]]]
Condition = Callable[[str, dict[str, Any], PersonRecords], bool]


def _open_ticket(store: str, row: dict[str, Any], person: PersonRecords) -> bool:
    if store == "tickets":
        return row["status"] == "open"
    return any(ticket["status"] == "open" for _, ticket in person.get("tickets", ()))


def _fraud_signal(store: str, row: dict[str, Any], _person: PersonRecords) -> bool:
    return store == "users" and row["fraud_signal"] == "true"


CONDITIONS: dict[str, Condition] = {
    "open_ticket": _open_ticket,
    "fraud_signal": _fraud_signal,
}


@dataclass(frozen=True)
class ExemptionRule:
    id: str
    name: str
    stores: tuple[str, ...]
    when: str
    decision: str
    keep: tuple[str, ...] | None  # None keeps the whole record
    retain_until: str
    rationale: str
    basis: Mapping[str, str]

    @property
    def needs_privacy_lead(self) -> bool:
        return self.decision == "privacy_lead"


@dataclass(frozen=True)
class Proposal:
    """What the rules say should happen to one record."""

    store: str
    record_key: str
    rule: ExemptionRule | None

    @property
    def needs_decision(self) -> bool:
        return self.rule is not None and self.rule.needs_privacy_lead


def exemptions_path() -> Path:
    return repo_root() / "config" / "exemptions.yaml"


def load_rules(path: Path | None = None) -> tuple[ExemptionRule, ...]:
    inventory = load_inventory()
    rules: list[ExemptionRule] = []
    for raw in read_yaml(path or exemptions_path())["rules"]:
        rule_id = raw["id"]
        if raw["when"] not in CONDITIONS:
            raise ValueError(f"{rule_id}: unknown condition {raw['when']!r}")
        if raw["decision"] not in DECISIONS:
            raise ValueError(f"{rule_id}: decision must be one of {DECISIONS}")
        missing = set(JURISDICTIONS) - set(raw["basis"])
        if missing:
            raise ValueError(f"{rule_id}: no basis for {sorted(missing)}")
        keep = None if raw["keep"] == "all" else tuple(raw["keep"])
        for store_id in raw["stores"]:
            columns = inventory.store(store_id).columns
            if keep is not None and not set(keep) <= set(columns):
                raise ValueError(f"{rule_id}: keeps fields the {store_id} store does not have")
        if any(rule.id == rule_id for rule in rules):
            raise ValueError(f"duplicate exemption rule {rule_id}")
        rules.append(
            ExemptionRule(
                id=rule_id,
                name=raw["name"],
                stores=tuple(raw["stores"]),
                when=raw["when"],
                decision=raw["decision"],
                keep=keep,
                retain_until=raw["retain_until"],
                rationale=raw["rationale"],
                basis=dict(raw["basis"]),
            )
        )
    return tuple(rules)


def rule_by_id(rules: Sequence[ExemptionRule], rule_id: str) -> ExemptionRule:
    for rule in rules:
        if rule.id == rule_id:
            return rule
    raise KeyError(rule_id)


def propose(person: PersonRecords, rules: Sequence[ExemptionRule]) -> list[Proposal]:
    """One proposal per record. The first matching rule wins. No match means delete."""

    proposals: list[Proposal] = []
    for store, records in person.items():
        for key, row in records:
            match = next(
                (
                    rule
                    for rule in rules
                    if store in rule.stores and CONDITIONS[rule.when](store, row, person)
                ),
                None,
            )
            proposals.append(Proposal(store=store, record_key=key, rule=match))
    return proposals
