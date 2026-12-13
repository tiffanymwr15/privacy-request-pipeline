"""Load the Fabledesk data inventory and check the synthetic files exist."""

from dataclasses import dataclass
from pathlib import Path

from dsr_pipeline.paths import read_yaml, repo_root

STORE_IDS = ("users", "analytics", "tickets", "marketing")


@dataclass(frozen=True)
class Store:
    id: str
    name: str
    sensitivity: str
    file: str
    format: str
    columns: tuple[str, ...]
    categories: tuple[str, ...]
    record_list_key: str | None
    path: Path


@dataclass(frozen=True)
class Inventory:
    company_name: str
    verification_method: str
    account_detail: str
    demo_email: str
    demo_account_number: str
    stores: tuple[Store, ...]

    def store(self, store_id: str) -> Store:
        for item in self.stores:
            if item.id == store_id:
                return item
        raise KeyError(store_id)


def inventory_path() -> Path:
    return repo_root() / "config" / "inventory.yaml"


def load_inventory(path: Path | None = None) -> Inventory:
    payload = read_yaml(path or inventory_path())
    root = repo_root()
    stores: list[Store] = []
    for raw in payload["stores"]:
        relative = raw["file"]
        file_path = root / relative
        if not file_path.is_file():
            raise ValueError(f"missing synthetic file for store {raw['id']}: {file_path}")
        stores.append(
            Store(
                id=raw["id"],
                name=raw["name"],
                sensitivity=raw["sensitivity"],
                file=relative,
                format=raw["format"],
                columns=tuple(raw["columns"]),
                categories=tuple(item["id"] for item in raw["categories"]),
                record_list_key=raw.get("record_list_key"),
                path=file_path,
            )
        )
    found_ids = tuple(store.id for store in stores)
    if found_ids != STORE_IDS:
        raise ValueError(f"expected stores {STORE_IDS}, found {found_ids}")
    company = payload["company"]
    demo = payload["demo_subject"]
    return Inventory(
        company_name=company["name"],
        verification_method=company["verification"]["method"],
        account_detail=company["verification"]["account_detail"],
        demo_email=demo["email"],
        demo_account_number=demo["account_number"],
        stores=tuple(stores),
    )
