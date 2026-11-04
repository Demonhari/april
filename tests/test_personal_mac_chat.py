"""Single-owner Mac chat selection: subscription CLI only after explicit opt-in.

These tests use fake provider adapters and a temporary SQLite database.
No account sign-in, API calls, billing or code execution is performed.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.macos_preview.launch import native_desktop_environment
from services.api.routes.chat import _hosted_gate
from services.api.server import create_app
from april_common.errors import RuntimeUnavailableError
from services.april_runtime.hosted_backend import _personal_mac_cli_selected
from services.tri_triag.hosted_providers import HostedInferenceError, HostedProviders
from services.tri_triag.policy import ConnectionLane, Role
from tests.test_core_api import auth, make_container


class FakeAccount:
    def status(self) -> dict[str, object]:
        return {}


class FakeClaudeCLI:
    def __init__(self, signed_in: bool) -> None:
        self.signed_in = signed_in
        self.calls = 0

    def status(self, name: str) -> dict[str, object]:
        assert name in {"claude", "codex"}
        return {"subscription_authenticated": self.signed_in}

    def generate(self, *_args: object, **_kwargs: object) -> dict[str, str]:
        self.calls += 1
        return {"answer": "Subscription-only response"}


@pytest.mark.asyncio
async def test_selected_cli_does_not_fall_back_to_enabled_paid_api() -> None:
    cli = FakeClaudeCLI(signed_in=False)
    providers = HostedProviders(
        account=FakeAccount(),
        env={
            "APRIL_ENV": "test",
            "APRIL_ALLOW_PAID_AI": "1",
            "ANTHROPIC_API_KEY": "fake-test-key",
            "APRIL_PERSONAL_CLI_ENABLED": "1",
        },
        cli=cli,
    )
    with pytest.raises(HostedInferenceError, match="No approved"):
        await providers.generate(
            role=Role.BRAIN, developer=True,
            required_lane=ConnectionLane.CLAUDE_CODE_CLI,
            system="Reply safely", prompt="Hello",
        )
    assert cli.calls == 0


@pytest.mark.asyncio
async def test_selected_cli_uses_authenticated_subscription() -> None:
    cli = FakeClaudeCLI(signed_in=True)
    providers = HostedProviders(
        account=FakeAccount(),
        env={"APRIL_ENV": "test", "APRIL_PERSONAL_CLI_ENABLED": "1"},
        cli=cli,
    )
    result = await providers.generate(
        role=Role.BRAIN, developer=True,
        required_lane=ConnectionLane.CLAUDE_CODE_CLI,
        system="Reply safely", prompt="Hello",
    )
    assert result.lane == ConnectionLane.CLAUDE_CODE_CLI
    assert result.content == "Subscription-only response"
    assert cli.calls == 1


def test_cli_choice_fails_closed_when_database_is_unavailable(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    with patch(
        "april_common.settings.get_settings",
        return_value=SimpleNamespace(database_path=missing),
    ):
        with pytest.raises(RuntimeUnavailableError, match="selection is unavailable"):
            _personal_mac_cli_selected({
                "APRIL_HOME": str(tmp_path),
                "APRIL_PERSONAL_MAC_DESKTOP": "1",
            })


def test_cli_choice_is_mac_only_and_comes_from_sqlite(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE scheduler_state(key TEXT PRIMARY KEY,value TEXT)")
        connection.execute(
            "INSERT INTO scheduler_state VALUES(?,?)",
            ("assistant.connection.chat_primary", "claude_code_cli"),
        )
    env = {"APRIL_HOME": str(tmp_path), "APRIL_PERSONAL_MAC_DESKTOP": "1"}
    with patch("april_common.settings.get_settings",
               return_value=SimpleNamespace(database_path=db)):
        assert _personal_mac_cli_selected(env)
        assert not _personal_mac_cli_selected({"APRIL_HOME": str(tmp_path)})
        with sqlite3.connect(db) as connection:
            connection.execute(
                "UPDATE scheduler_state SET value='claude_api'"
            )
        assert not _personal_mac_cli_selected(env)
    native = native_desktop_environment(tmp_path, {})
    assert native["APRIL_PERSONAL_MAC_DESKTOP"] == "1"


@pytest.mark.asyncio
async def test_core_gate_requires_verification_for_cli_selection() -> None:
    class Memory:
        async def get_scheduler_state(self, key: str) -> str:
            return {
                "assistant.connection.chat_primary": "claude_code_cli",
                "assistant.connection.verified.claude_code_cli": "",
            }.get(key, "")

    active = SimpleNamespace(
        settings=SimpleNamespace(runtime=SimpleNamespace(backend="hosted")),
        memory=Memory(),
    )
    with patch.dict(os.environ, {"APRIL_PERSONAL_MAC_DESKTOP": "1"}):
        assert await _hosted_gate(FastAPI(), active) == "connection_required"


def test_mac_selector_requires_a_verified_connection(settings_tmp: object) -> None:
    container = anyio.run(make_container, settings_tmp)
    with patch.dict(os.environ, {"APRIL_PERSONAL_MAC_DESKTOP": "1"}):
        with TestClient(create_app(container)) as client:
            headers = auth(settings_tmp)
            selected = client.put(
                "/connections/chat-primary",
                headers=headers, json={"lane": "claude_code_cli"},
            )
            assert selected.status_code == 409
            anyio.run(
                container.memory.set_scheduler_state,
                "assistant.connection.verified.claude_code_cli",
                "verified-in-test",
            )
            selected = client.put(
                "/connections/chat-primary",
                headers=headers, json={"lane": "claude_code_cli"},
            )
            assert selected.status_code == 200, selected.text
            assert selected.json()["chat_primary"] == "claude_code_cli"
            state = client.get("/connections", headers=headers)
            assert state.json()["chat_primary"] == "claude_code_cli"
            ready = client.get("/readiness?profile=hosted", headers=headers)
            assert ready.json()["checks"][0]["label"] == "Claude Code subscription"
