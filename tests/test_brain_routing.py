"""Networkless Everyday-role routing tests through the real hosted provider policy."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from april_common.errors import RuntimeUnavailableError
from services.april_runtime.hosted_backend import HostedBackend
from services.april_runtime.schemas import ChatMessage
from services.brain.config import BrainConfigStore, default_config
from services.tri_triag.hosted_providers import HostedProviders
from services.tri_triag.policy import ConnectionLane


class FakeAccount:
    def status(self) -> dict[str, bool]:
        return {"plan_usage_enabled": True}

    async def access_token(self) -> str:
        return "fake-access-token"


def _transport(
    requests: list[tuple[str, dict[str, Any] | None]],
    *,
    chatgpt_status: int = 200,
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/models":
            requests.append(("models", None))
            return httpx.Response(
                200,
                json={"models": [{"slug": "fast-model", "visibility": "list"}]},
            )
        payload = json.loads(request.content)
        requests.append((request.url.path, payload))
        if request.url.path == "/v1/responses":
            if chatgpt_status != 200:
                return httpx.Response(chatgpt_status, json={"error": "bounded test error"})
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text=(
                    'data: {"type":"response.output_text.delta","delta":"ChatGPT reply."}\n\n'
                    'data: {"type":"response.completed","response":{"usage":{}}}\n\n'
                ),
            )
        assert request.url.host == "api.anthropic.com"
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "Claude reply."}], "usage": {}},
        )

    return httpx.MockTransport(handle)


def _save_brain(home: Path, *, provider: str, model: str | None, fallback: str) -> None:
    raw = default_config().as_dict()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    assert isinstance(roles["everyday"], dict)
    roles["everyday"].update(provider=provider, model=model, fallback=fallback)
    BrainConfigStore(home, paid_authorized=True).save(raw)


def _backend(providers: HostedProviders) -> HostedBackend:
    backend = HostedBackend(providers=providers)
    backend.model = SimpleNamespace(role="general")  # type: ignore[assignment]
    return backend


async def _turn(backend: HostedBackend, *, origin: str) -> Any:
    return await backend.generate_messages(
        "A private test question",
        messages=[ChatMessage(role="user", content="A private test question")],
        temperature=0.2,
        max_output_tokens=64,
        turn_origin=origin,
        voice_brain="codex_cli",
    )


@pytest.mark.asyncio
async def test_everyday_role_pins_provider_and_per_call_model_for_text_and_voice(
    tmp_path: Path,
) -> None:
    _save_brain(tmp_path, provider="openai_chatgpt_plan", model="fast-model", fallback="ask")
    requests: list[tuple[str, dict[str, Any] | None]] = []
    async with httpx.AsyncClient(transport=_transport(requests)) as client:
        providers = HostedProviders(
            account=FakeAccount(),  # type: ignore[arg-type]
            http=client,
            env={"APRIL_HOME": str(tmp_path)},
        )
        backend = _backend(providers)
        for origin in ("text", "voice"):
            result = await _turn(backend, origin=origin)
            assert result.text == "ChatGPT reply."
            assert requests[-1][1]["model"] == "fast-model"  # type: ignore[index]
        assert [entry[0] for entry in requests] == ["models", "/v1/responses"] * 2
        assert backend.last_metadata["everyday_provider"] == "openai_chatgpt_plan"


@pytest.mark.asyncio
async def test_everyday_ask_fallback_fails_closed_with_typed_rate_limit(
    tmp_path: Path,
) -> None:
    _save_brain(tmp_path, provider="openai_chatgpt_plan", model="fast-model", fallback="ask")
    requests: list[tuple[str, dict[str, Any] | None]] = []
    async with httpx.AsyncClient(transport=_transport(requests, chatgpt_status=429)) as client:
        providers = HostedProviders(
            account=FakeAccount(),  # type: ignore[arg-type]
            http=client,
            env={"APRIL_HOME": str(tmp_path)},
        )
        with pytest.raises(RuntimeUnavailableError) as caught:
            await _turn(_backend(providers), origin="text")
    assert caught.value.details == {"reason": "rate_limited"}
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_explicit_fallback_is_used_and_announced_in_text_and_metadata(
    tmp_path: Path,
) -> None:
    _save_brain(tmp_path, provider="openai_chatgpt_plan", model="fast-model", fallback="claude_api")
    requests: list[tuple[str, dict[str, Any] | None]] = []
    async with httpx.AsyncClient(transport=_transport(requests, chatgpt_status=429)) as client:
        providers = HostedProviders(
            account=FakeAccount(),  # type: ignore[arg-type]
            http=client,
            env={
                "APRIL_HOME": str(tmp_path),
                "APRIL_ENV": "test",
                "APRIL_ALLOW_PAID_AI": "1",
                "ANTHROPIC_API_KEY": "fake-key",
                "APRIL_CLAUDE_MODEL": "review-model",
            },
        )
        backend = _backend(providers)
        result = await _turn(backend, origin="voice")
    assert result.text == "Using Claude as your fallback.\nClaude reply."
    assert result.metadata["fallback_notice"] == "Using Claude as your fallback."
    assert [entry[0] for entry in requests] == ["models", "/v1/responses", "/v1/messages"]


@pytest.mark.asyncio
async def test_voice_runtime_refuses_cli_fallback_even_with_invalid_injected_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.april_runtime import hosted_backend as module

    _save_brain(tmp_path, provider="openai_chatgpt_plan", model="fast-model", fallback="ask")
    monkeypatch.setattr(
        module,
        "_brain_config",
        lambda _providers: SimpleNamespace(
            roles={
                "everyday": SimpleNamespace(
                    provider="openai_chatgpt_plan", model="fast-model", fallback="codex_cli"
                )
            }
        ),
    )
    requests: list[tuple[str, dict[str, Any] | None]] = []
    async with httpx.AsyncClient(transport=_transport(requests, chatgpt_status=429)) as client:
        backend = _backend(
            HostedProviders(
                account=FakeAccount(),  # type: ignore[arg-type]
                http=client,
                env={"APRIL_HOME": str(tmp_path)},
            )
        )
        with pytest.raises(RuntimeUnavailableError) as caught:
            await _turn(backend, origin="voice")
    assert caught.value.details == {"reason": "provider_unavailable"}
    # Save/run validation rejects the injected voice graph before any provider call.
    assert requests == []


def test_defaults_are_role_config_not_provider_lane_defaults() -> None:
    assert default_config().roles["everyday"].provider == "openai_chatgpt_plan"
    assert default_config().roles["deep_thinker"].provider == "openai_chatgpt_plan"
    assert ConnectionLane.OPENAI_CHATGPT_PLAN.value == "openai_chatgpt_plan"
