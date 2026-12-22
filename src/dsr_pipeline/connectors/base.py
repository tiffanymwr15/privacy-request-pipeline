"""The interface every store connector shares."""

import csv
import json
from abc import ABC, abstractmethod
from collections.abc import Sequence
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


@dataclass(frozen=True)
class StoreChange:
    store: str
    record_key: str
    change: str
    kept_fields: tuple[str, ...] = ()


class Connector(ABC):
    """Finds, reads, and changes one person's records in one store.

    The synthetic file is never written. ``changes`` are the deletions,
    minimizations, and opt-outs already recorded, applied in order on read.
    """

    store_id: str
    key_column: str
    # Field values an opt-out of sale/sharing sets. Empty means the store has none.
    opt_out_values: dict[str, str] = {}

    def __init__(self, inventory: Inventory, changes: Sequence[StoreChange] = ()) -> None:
        self.store = inventory.store(self.store_id)
        self.changes = [change for change in changes if change.store == self.store_id]

    def source_rows(self) -> list[dict[str, Any]]:
        with self.store.path.open(encoding="utf-8", newline="") as handle:
            if self.store.format == "csv":
                return list(csv.DictReader(handle))
            return json.load(handle)[self.store.record_list_key]

    def rows(self) -> list[dict[str, Any]]:
        kept: list[dict[str, Any]] = []
        for row in self.source_rows():
            changed = self._apply(row)
            if changed is not None:
                kept.append(changed)
        return kept

    def records(self, keys: Sequence[str]) -> list[tuple[str, dict[str, Any]]]:
        """(record key, current row) for these keys, in file order.

        The key is the one in the file, which a minimized row may have cleared.
        """

        wanted = set(keys)
        return [
            (str(row[self.key_column]), changed)
            for row in self.source_rows()
            if str(row[self.key_column]) in wanted
            and (changed := self._apply(row)) is not None
        ]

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

    def _apply(self, row: dict[str, Any]) -> dict[str, Any] | None:
        # Changes are matched on the key in the file, so a minimized row whose
        # key field was cleared still gets every later change.
        key = str(row[self.key_column])
        current: dict[str, Any] | None = dict(row)
        for change in self.changes:
            if current is None or change.record_key != key:
                continue
            if change.change == "deleted":
                current = None
            elif change.change == "minimized":
                current = {
                    field: value if field in change.kept_fields else ""
                    for field, value in current.items()
                }
            elif change.change == "opted_out":
                current |= self.opt_out_values
            else:
                raise ValueError(f"unknown store change {change.change!r}")
        return current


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
