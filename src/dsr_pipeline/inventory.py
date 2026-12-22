"""Load the Fabledesk data inventory and check the synthetic files exist."""

from dataclasses import dataclass
from pathlib import Path

from dsr_pipeline.paths import read_yaml, repo_root

STORE_IDS = ("users", "analytics", "tickets", "marketing")


@dataclass(frozen=True)
class Processor:
    id: str
    name: str
    role: str
    purpose: str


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
    category_examples: tuple[tuple[str, str], ...] = ()
    purposes: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    recipients: tuple[str, ...] = ()
    retention: str = ""
    may_contain_phi: bool = False
    phi_note: str = ""


@dataclass(frozen=True)
class Inventory:
    company_name: str
    verification_method: str
    account_detail: str
    demo_email: str
    demo_account_number: str
    stores: tuple[Store, ...]
    processors: tuple[Processor, ...] = ()

    def store(self, store_id: str) -> Store:
        for item in self.stores:
            if item.id == store_id:
                return item
        raise KeyError(store_id)

    def phi_store_ids(self) -> tuple[str, ...]:
        return tuple(store.id for store in self.stores if store.may_contain_phi)

    def processor(self, processor_id: str) -> Processor:
        for item in self.processors:
            if item.id == processor_id:
                return item
        raise KeyError(processor_id)


def inventory_path() -> Path:
    return repo_root() / "config" / "inventory.yaml"


def load_inventory(path: Path | None = None) -> Inventory:
    payload = read_yaml(path or inventory_path())
    root = repo_root()
    processors = tuple(
        Processor(id=raw["id"], name=raw["name"], role=raw["role"], purpose=raw["purpose"])
        for raw in payload["processors"]
    )
    known = {processor.id for processor in processors}
    stores: list[Store] = []
    for raw in payload["stores"]:
        relative = raw["file"]
        file_path = root / relative
        if not file_path.is_file():
            raise ValueError(f"missing synthetic file for store {raw['id']}: {file_path}")
        unknown = set(raw["recipients"]) - known
        if unknown:
            raise ValueError(f"store {raw['id']} names unknown recipients {sorted(unknown)}")
        phi = raw.get("may_contain_phi")
        if not isinstance(phi, bool):
            raise ValueError(f"store {raw['id']} must set may_contain_phi to true or false")
        if phi and not raw.get("phi_note"):
            raise ValueError(f"store {raw['id']} may contain PHI, so it needs a phi_note")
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
                category_examples=tuple(
                    (item["id"], item["examples"]) for item in raw["categories"]
                ),
                purposes=tuple(raw["purposes"]),
                sources=tuple(raw["sources"]),
                recipients=tuple(raw["recipients"]),
                retention=raw["retention"],
                may_contain_phi=phi,
                phi_note=raw.get("phi_note", ""),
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
        processors=processors,
    )
