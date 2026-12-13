"""The interface every store connector shares."""

import csv
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from dsr_pipeline.inventory import Inventory


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_account_number(value: str) -> str:
    return value.strip().upper()


@dataclass(frozen=True)
class Identity:
    email: str
    account_number: str | None = None


@dataclass(frozen=True)
class RecordHit:
    store: str
    record_key: str
    categories: tuple[str, ...]
    sensitivity: str
    excerpt: str


class Connector(ABC):
    """Finds one person's records in one store.

    Export, delete, and opt-out join this interface in Milestone 3.
    """

    store_id: str
    key_column: str

    def __init__(self, inventory: Inventory) -> None:
        self.store = inventory.store(self.store_id)

    def rows(self) -> list[dict[str, Any]]:
        with self.store.path.open(encoding="utf-8", newline="") as handle:
            if self.store.format == "csv":
                return list(csv.DictReader(handle))
            return json.load(handle)[self.store.record_list_key]

    def discover(self, identity: Identity) -> list[RecordHit]:
        return [
            RecordHit(
                store=self.store.id,
                record_key=str(row[self.key_column]),
                categories=self.store.categories,
                sensitivity=self.store.sensitivity,
                excerpt=self.excerpt(row),
            )
            for row in self.rows()
            if matches(row, identity)
        ]

    @abstractmethod
    def excerpt(self, row: dict[str, Any]) -> str:
        """A short description. No name, email, account number, or free text."""


def matches(row: dict[str, Any], identity: Identity) -> bool:
    # The account number only finds rows that carry no email. A row with a
    # different email on the same account is another person's record.
    email = normalize_email(row["email"] or "")
    if email:
        return email == normalize_email(identity.email)
    if identity.account_number is None:
        return False
    number = normalize_account_number(row["account_number"] or "")
    return bool(number) and number == normalize_account_number(identity.account_number)
