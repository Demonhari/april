from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import BaseModel, ConfigDict, Field

CAPABILITIES = frozenset(
    {"system.info", "files.list", "files.read", "files.write_text", "apps.open"}
)
READ_ONLY = frozenset({"system.info", "files.list", "files.read"})


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(min_length=1, max_length=64)
    capability: Literal["system.info", "files.list", "files.read", "files.write_text", "apps.open"]
    arguments: dict[str, Any] = Field(default_factory=dict)


def validate_action(action: Action) -> None:
    a = action.arguments
    allowed = {
        "system.info": set(),
        "files.list": {"path"},
        "files.read": {"path"},
        "files.write_text": {"path", "text", "expected_sha256"},
        "apps.open": {"app_id"},
    }[action.capability]
    if set(a) != allowed:
        raise ValueError("Arguments must exactly match the capability schema")
    if any(not isinstance(v, str) for v in a.values()):
        raise ValueError("Capability arguments must be strings")
    if len(canonical(a)) > 32768:
        raise ValueError("Action arguments are too large")
    if action.capability.startswith("files."):
        path = a["path"]
        if (
            not path
            or path.startswith(("/", "\\"))
            or "\\" in path
            or ":" in path
            or "\x00" in path
            or any(x in ("", "..") for x in path.split("/"))
        ):
            raise ValueError("Use a relative path inside the device's approved workspace")
    if action.capability == "files.write_text":
        expected = a["expected_sha256"]
        if expected != "absent" and (
            len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected)
        ):
            raise ValueError("Writes require the exact previous SHA256 or 'absent'")


class CommandSigner:
    def __init__(self, private_bytes: bytes):
        self.key = Ed25519PrivateKey.from_private_bytes(private_bytes)

    @property
    def public_key(self) -> str:
        return base64.b64encode(
            self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        ).decode()

    def sign(self, command: dict[str, Any]) -> dict[str, Any]:
        return {
            "command": command,
            "signature": base64.b64encode(self.key.sign(canonical(command))).decode(),
        }


def verify_command(
    envelope: dict[str, Any],
    public_key: str,
    device_id: str,
    capabilities: set[str],
    now: float | None = None,
) -> dict[str, Any]:
    command = envelope["command"]
    Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key, validate=True)).verify(
        base64.b64decode(envelope["signature"], validate=True), canonical(command)
    )
    current = time.time() if now is None else now
    if command.get("protocol") != 1 or command.get("device_id") != device_id:
        raise ValueError("Wrong protocol or device")
    if not command["issued_at"] - 30 <= current < command["expires_at"]:
        raise ValueError("Command is expired or from the future")
    if command["expires_at"] - command["issued_at"] > 120:
        raise ValueError("Command validity window exceeds the local limit")
    action = Action.model_validate(command["action"])
    validate_action(action)
    if action.device_id != device_id or action.capability not in capabilities:
        raise ValueError("Capability is not locally authorised")
    if command["action_digest"] != digest(action.model_dump()):
        raise ValueError("Approval digest mismatch")
    return command
