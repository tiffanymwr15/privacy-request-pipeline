"""The inventory points at four synthetic stores, and the files match it."""

import csv
import json
import re

import pytest

from dsr_pipeline.inventory import inventory_path, load_inventory

EMAIL = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+")


def test_inventory_covers_the_four_stores_and_the_demo_person():
    inventory = load_inventory()
    assert inventory.company_name == "Fabledesk"
    assert inventory.verification_method == "email_plus_account_number"
    assert inventory.account_detail == "account_number"
    assert [store.id for store in inventory.stores] == [
        "users",
        "analytics",
        "tickets",
        "marketing",
    ]
    emails: list[str] = []
    for store in inventory.stores:
        text = store.path.read_text(encoding="utf-8")
        assert inventory.demo_email in text
        assert inventory.demo_account_number in text
        emails.extend(EMAIL.findall(text))
        if store.format == "csv":
            with store.path.open(encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle)
                assert next(reader) == list(store.columns)
        else:
            payload = json.loads(text)
            assert payload["events"]
            assert set(payload["events"][0]) == set(store.columns)
    assert emails
    assert {email.split("@", 1)[1] for email in emails} == {"fabledesk.example"}


def test_only_the_ticket_store_is_flagged_for_phi_and_it_says_how_to_handle_it():
    inventory = load_inventory()
    assert inventory.phi_store_ids() == ("tickets",)
    assert "patient id" in inventory.store("tickets").phi_note


def test_every_store_must_say_whether_it_may_hold_phi(tmp_path):
    text = inventory_path().read_text(encoding="utf-8")
    missing = tmp_path / "missing.yaml"
    missing.write_text(text.replace("    may_contain_phi: false\n", "", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="store users must set may_contain_phi"):
        load_inventory(missing)
    no_note = tmp_path / "no_note.yaml"
    no_note.write_text(re.sub(r"    phi_note: .*\n", "", text), encoding="utf-8")
    with pytest.raises(ValueError, match="store tickets may contain PHI, so it needs a phi_note"):
        load_inventory(no_note)


def test_person_names_are_marked_synthetic():
    inventory = load_inventory()
    users = inventory.store("users").path
    marketing = inventory.store("marketing").path
    with users.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            assert row["name"].endswith("(synthetic)")
    with marketing.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            assert row["name"].endswith("(synthetic)")
