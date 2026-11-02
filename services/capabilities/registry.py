"""Trusted presentation registry for April's assistant UI.

Descriptors describe *discoverability*, not permission decisions. Invocation is
always validated independently through the existing tool and approval stack.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

Effect = Literal["read", "write", "external", "navigate"]
_READY = frozenset({
    "conversations.open", "projects.open", "projects.switch", "approvals.open",
    "memory.open", "reminders.open", "reminders.create", "settings.open",
    "connections.open", "usage.open", "system.status", "system.activity",
    "work.open", "work.start", "work.cancel", "work.resume",
    "projects.edit", "reminders.edit", "connections.verify",
    "connections.paid_consent", "usage.limits",
    "voice.transcribe",
})
_NAVIGATION = {
    "settings.open": "settings",
    "connections.open": "settings/connections",
    "usage.open": "settings/usage",
    "system.status": "settings/diagnostics",
    "system.activity": "settings/diagnostics",
    "conversations.open": "drawer/conversations",
    "projects.open": "drawer/projects",
    "approvals.open": "drawer/inbox",
    "reminders.open": "settings/reminders",
    "memory.open": "settings/memory",
    "work.open": "drawer/inbox",
}
_WRITES = frozenset({
    "reminders.create", "reminders.cancel", "reminders.edit",
    "projects.create", "projects.edit", "projects.switch", "memory.add",
    "conversations.delete", "work.start", "work.cancel", "work.resume",
    "usage.limits", "connections.paid_consent", "evolution.toggle",
    "playbooks.run", "files.index", "system.emergency_stop",
})
_EXTERNAL = frozenset({
    "approvals.approve", "approvals.reject", "connections.verify",
})
_INVENTORY_PATH = Path(__file__).with_name("inventory.yaml")


@lru_cache(maxsize=1)
def capability_inventory() -> tuple[dict[str, Any], ...]:
    data = yaml.safe_load(_INVENTORY_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("capabilities"), list):
        raise RuntimeError("APRIL capability inventory is invalid")
    entries: list[dict[str, Any]] = []
    ids: set[str] = set()
    for original in data["capabilities"]:
        if not isinstance(original, dict):
            raise RuntimeError("Invalid capability")
        item = dict(original)
        name = item.get("id")
        if not isinstance(name, str) or name in ids:
            raise RuntimeError("Duplicate/invalid capability ID")
        ids.add(name)
        if not isinstance(item.get("examples"), list):
            raise RuntimeError("Missing capability examples")
        if item.get("retired"):
            continue
        item["title"] = name.replace(".", " ").replace("_", " ").title()
        item["params"] = {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        }
        if name == "reminders.create":
            item["params"] = {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "due_at": {"type": "string", "format": "date-time"},
                },
                "required": ["content", "due_at"],
                "additionalProperties": False,
            }
        if name == "projects.switch":
            item["params"] = {
                "type": "object",
                "properties": {"project_id": {"type": ["string", "null"]}},
                "required": ["project_id"],
            }
        effect: Effect = (
            "navigate" if name in _NAVIGATION
            else "external" if name in _EXTERNAL
            else "write" if name in _WRITES
            else "read"
        )
        item["effect"] = effect
        item["voice_policy"] = (
            "gesture_required" if item["confirmation"] == "exact_approval"
            else "opens_card" if item["confirmation"] == "confirm_card"
            else "allowed"
        )
        item["progress"] = "inline"
        item["availability"] = "ready" if name in _READY else "backend_missing"
        item["availability_reason"] = (
            None if name in _READY
            else "This action is not yet available through April's unified action handler."
        )
        entries.append(item)
    return tuple(entries)


def navigation_target(capability: str) -> str | None:
    return _NAVIGATION.get(capability)


def public_capabilities(*, features: dict[str, Any] | None = None) -> dict[str, Any]:
    available = {
        "chat_origin": False,
        "conversations": False,
        "active_project": False,
        "work": False,
        "events": False,
        "connections": False,
        "speech": {"transcribe": False, "speak": False},
        "usage": False,
        "hosted_readiness": False,
        "actions": True,
    }
    if features:
        available.update(features)
    return {"version": 1, "features": available, "capabilities": list(capability_inventory())}
