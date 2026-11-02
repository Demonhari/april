"""Every user-visible April action has a discoverable or explicitly retired ID."""
from pathlib import Path

import yaml

from services.capabilities.registry import capability_inventory


def test_ui_capability_inventory() -> None:
    fixture = Path(__file__).parent / "fixtures" / "ui_capabilities.yaml"
    inventory = yaml.safe_load(fixture.read_text(encoding="utf-8"))["capabilities"]
    actual = {entry["id"]: entry for entry in capability_inventory()}
    assert inventory
    assert len({row["id"] for row in inventory}) == len(inventory)
    for row in inventory:
        assert row["id"]
        assert row["endpoint"]
        assert row["examples"]
        assert row["surfaces"]
        assert row["confirmation"] in {"none", "undo_card", "confirm_card", "exact_approval"}
        if row.get("retired"):
            assert len(row["retired"]) > 10
            continue
        assert row["id"] in actual, row["id"]
