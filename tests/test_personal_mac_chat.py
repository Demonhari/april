"""Networkless regression tests for hosted CLI provider authorization."""

from __future__ import annotations

import os
from unittest.mock import patch

import anyio
import pytest
from fastapi.testclient import TestClient

from services.api.server import create_app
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
            role=Role.BRAIN,
            developer=True,
            required_lane=ConnectionLane.CLAUDE_CODE_CLI,
            system="Reply safely",
            prompt="Hello",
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
        role=Role.BRAIN,
        developer=True,
        required_lane=ConnectionLane.CLAUDE_CODE_CLI,
        system="Reply safely",
        prompt="Hello",
    )
    assert result.lane == ConnectionLane.CLAUDE_CODE_CLI
    assert result.content == "Subscription-only response"
    assert cli.calls == 1


def test_mac_selector_requires_a_verified_connection(settings_tmp: object) -> None:
    container = anyio.run(make_container, settings_tmp)
    with (
        patch.dict(os.environ, {"APRIL_PERSONAL_MAC_DESKTOP": "1"}),
        TestClient(create_app(container)) as client,
    ):
        headers = auth(settings_tmp)
        selected = client.put(
            "/connections/chat-primary",
            headers=headers,
            json={"lane": "claude_code_cli"},
        )
        assert selected.status_code == 409
        anyio.run(
            container.memory.set_scheduler_state,
            "assistant.connection.verified.claude_code_cli",
            "verified-in-test",
        )
        selected = client.put(
            "/connections/chat-primary",
            headers=headers,
            json={"lane": "claude_code_cli"},
        )
        assert selected.status_code == 200, selected.text
        assert selected.json()["chat_primary"] == "claude_code_cli"
        state = client.get("/connections", headers=headers)
        assert state.json()["chat_primary"] == "claude_code_cli"
        ready = client.get("/readiness?profile=hosted", headers=headers)
        assert ready.json()["checks"][0]["label"] == "Claude Code subscription"
