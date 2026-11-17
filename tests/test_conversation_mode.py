"""Networkless checks for Conversation Mode settings and native ownership."""

from __future__ import annotations

import json
import threading
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.conversation_mode import ConversationModeSettings
from apps.desktop.native_app import DesktopHost, NativeBridge
from apps.desktop.voice_wake import DesktopVoiceWake
from april_common.errors import RuntimeUnavailableError
from services.april_runtime.client import _runtime_payload
from services.april_runtime.hosted_backend import HostedBackend
from services.april_runtime.schemas import ChatMessage, ChatRequest
from services.tri_triag.hosted_providers import HostedProviders
from services.tri_triag.paid_ledger import PaidUsageLedger
from services.tri_triag.policy import ConnectionLane

SPEAKER = AudioDevice(1, "speaker-uid", "Built in", "bltn")
MICROPHONE = AudioDevice(2, "mic-uid", "Built in microphone", "bltn")


def test_conversation_settings_default_off_and_validate_enums(tmp_path: Path) -> None:
    settings = ConversationModeSettings(tmp_path)
    assert settings.status() == {
        "enabled": False,
        "microphone_consent": False,
        "silence_timeout": 60,
        "voice_brain": "openai_chatgpt_plan",
        "show_what_i_said": False,
    }
    assert not settings.configure(
        enabled=True,
        microphone_consent=True,
        silence_timeout=45,
        voice_brain="openai_chatgpt_plan",
    )
    assert not settings.configure(
        enabled=True,
        microphone_consent=True,
        silence_timeout=60,
        voice_brain="openai_api",
    )
    assert settings.configure(
        enabled=True,
        microphone_consent=True,
        silence_timeout=30,
        voice_brain="codex_cli",
    )
    assert settings.configure(
        enabled=True,
        microphone_consent=True,
        silence_timeout=300,
        voice_brain="codex_cli",
    )
    assert settings.configure(
        enabled=True,
        microphone_consent=True,
        silence_timeout=600,
        voice_brain="codex_cli",
    )
    assert settings.status()["microphone_consent"] is True
    reloaded = ConversationModeSettings(tmp_path)
    assert reloaded.status()["voice_brain"] == "codex_cli"


def test_native_conversation_start_checks_consent_route_and_end_reason() -> None:
    class Wake:
        def __init__(self) -> None:
            self.active: list[bool] = []

        def set_conversation_active(self, active: bool) -> None:
            self.active.append(active)

        def pause_wake(self) -> bool:
            return True

        def cancel_dictation(self) -> None:
            pass

    wake = Wake()
    settings = SimpleNamespace(enabled=True, microphone_consent=True)
    host = SimpleNamespace(
        conversation_settings=settings,
        conversation_route_status=lambda: {"input_ready": True, "output_ready": True},
        voice_wake=wake,
        mac_speech=SimpleNamespace(status=lambda: {"speech_done_seq": 3}),
    )
    bridge = NativeBridge(host)
    started = bridge.conversation_start()
    assert started["ok"]
    assert started["speech_done_seq"] == 3
    assert wake.active == [True]
    assert bridge.conversation_end("arbitrary") == {
        "ok": False,
        "error": "invalid_conversation_end_reason",
    }
    assert bridge.conversation_end("goodbye")["ok"]
    assert wake.active == [True, False]
    settings.microphone_consent = False
    assert bridge.conversation_start()["error"] == "conversation_consent_required"


def test_wake_phrase_is_ignored_during_conversation_and_released_after(tmp_path: Path) -> None:
    class AirPods:
        def status(self) -> dict[str, bool]:
            return {"active": False, "enabled": False, "mic_ready": False}

    wake = DesktopVoiceWake(
        tmp_path,
        AirPods(),
        snapshot=lambda: AudioSnapshot((SPEAKER, MICROPHONE), SPEAKER.uid, MICROPHONE.uid),
        conversation_enabled=lambda: True,
        speak=lambda _argv: None,
    )
    wake._enabled = True
    wake.set_conversation_active(True)
    assert not wake.recognized("Hey April")
    wake.set_conversation_active(False)
    assert wake._conversation_active is False


def test_wake_signals_webview_only_after_greeting_success(tmp_path: Path) -> None:
    from unittest.mock import patch

    class AirPods:
        def status(self) -> dict[str, bool]:
            return {"active": False, "enabled": False, "mic_ready": False}

    class Window:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def show(self) -> None:
            pass

        def restore(self) -> None:
            pass

        def evaluate_js(self, script: str) -> None:
            self.calls.append(script)

    window = Window()
    wake = DesktopVoiceWake(
        tmp_path,
        AirPods(),
        snapshot=lambda: AudioSnapshot((SPEAKER, MICROPHONE), SPEAKER.uid, MICROPHONE.uid),
        conversation_enabled=lambda: True,
        speak=lambda _argv: None,
    )
    wake._enabled = True
    wake._window = window
    wake.set_webview_ready()
    appkit = ModuleType("AppKit")
    appkit.__spec__ = ModuleSpec("AppKit", loader=None)
    appkit.NSApp = SimpleNamespace(activateIgnoringOtherApps_=lambda _value: None)
    with (
        patch.object(wake.voice_style, "cached_speech", return_value=("Serena", 150)),
        patch.object(wake.voice_style, "prepare", return_value={"serena"}),
        patch.object(wake.voice_style, "delivery", return_value=("Welcome back sir", 150)),
        patch("apps.desktop.voice_wake._mac_available", return_value=True),
        patch.dict("sys.modules", {"AppKit": appkit}),
    ):
        assert wake.recognized("Hey April")
    assert window.calls == ["window.AprilConversationWake && window.AprilConversationWake()"]


def test_route_readiness_uses_live_selected_coreaudio_devices() -> None:
    snapshot = AudioSnapshot((SPEAKER, MICROPHONE), SPEAKER.uid, MICROPHONE.uid)

    class AirPods:
        def _read_snapshot(self) -> AudioSnapshot:
            return snapshot

        def status(self) -> dict[str, bool]:
            return {"active": False}

    host = DesktopHost.__new__(DesktopHost)
    host.airpods = AirPods()
    assert host.conversation_route_status()["input_ready"] is True
    assert host.conversation_route_status()["output_ready"] is True

    class MissingInput(AirPods):
        def _read_snapshot(self) -> AudioSnapshot:
            return AudioSnapshot((SPEAKER, MICROPHONE), SPEAKER.uid, None)

    host.airpods = MissingInput()
    assert host.conversation_route_status()["input_ready"] is False
    assert host.conversation_route_status()["output_ready"] is True


def test_voice_provider_lane_is_required_and_text_lane_is_unchanged() -> None:
    class Providers:
        def __init__(self) -> None:
            self.env: dict[str, str] = {}
            self.calls: list[dict[str, object]] = []

        async def generate(self, **kwargs: object) -> object:
            self.calls.append(kwargs)
            return SimpleNamespace(content="A short answer.", usage={})

    import asyncio

    providers = Providers()
    backend = HostedBackend(providers=providers)  # type: ignore[arg-type]
    backend.model = SimpleNamespace(role="brain")  # type: ignore[assignment]
    messages = [ChatMessage(role="user", content="Question")]
    asyncio.run(
        backend.generate_messages(
            "Question",
            messages=messages,
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="voice",
            voice_brain="openai_chatgpt_plan",
        )
    )
    voice_call = providers.calls[-1]
    assert "required_lane" not in voice_call
    assert voice_call["owner_subscription_lane"] is ConnectionLane.OPENAI_CHATGPT_PLAN
    assert "This reply will be spoken aloud." in str(voice_call["system"])
    asyncio.run(
        backend.generate_messages(
            "Question",
            messages=messages,
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="text",
        )
    )
    text_call = providers.calls[-1]
    assert "required_lane" not in text_call
    assert text_call["owner_subscription_lane"] is ConnectionLane.OPENAI_CHATGPT_PLAN
    assert "This reply will be spoken aloud." not in str(text_call["system"])


class _FakeChatGPTAccount:
    def __init__(self, signed_in: bool = True) -> None:
        self.signed_in = signed_in

    def status(self) -> dict[str, bool]:
        return {"plan_usage_enabled": self.signed_in}

    async def access_token(self) -> str:
        if not self.signed_in:
            raise RuntimeError("signed out")
        return "fake-chatgpt-access-token"


class _FakeCLI:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def status(self, name: str) -> dict[str, bool]:
        self.calls.append(("status", name))
        return {"subscription_authenticated": True}

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
    ) -> dict[str, str]:
        del prompt, schema, cancelled
        self.calls.append(("generate", name))
        return {"answer": "Answer from " + name + " CLI."}


def _openai_mock_transport(
    requests: list[httpx.Request], systems: list[str]
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"models": [{"slug": "test-model", "visibility": "list"}]},
            )
        assert request.url.path == "/v1/responses"
        payload = json.loads(request.content)
        systems.append(str(payload["input"][0]["content"]))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text=(
                'data: {"type":"response.output_text.delta","delta":"Hosted "}\n\n'
                'data: {"type":"response.output_text.delta","delta":"answer."}\n\n'
                'data: {"type":"response.completed","response":{"usage":{}}}\n\n'
            ),
        )

    return httpx.MockTransport(handle)


def _hosted_backend(providers: HostedProviders) -> HostedBackend:
    backend = HostedBackend(providers=providers)
    backend.model = SimpleNamespace(role="general")  # type: ignore[assignment]
    return backend


def _capture_selected_lanes(monkeypatch: pytest.MonkeyPatch) -> list[ConnectionLane]:
    from services.tri_triag import hosted_providers as provider_module

    selected: list[ConnectionLane] = []
    original = provider_module.choose_connection

    def capture(*args: object, **kwargs: object) -> ConnectionLane:
        lane = original(*args, **kwargs)  # type: ignore[arg-type]
        selected.append(lane)
        return lane

    monkeypatch.setattr(provider_module, "choose_connection", capture)
    return selected


@pytest.mark.asyncio
async def test_voice_chatgpt_lane_runs_through_real_policy_and_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    systems: list[str] = []
    selected = _capture_selected_lanes(monkeypatch)
    async with httpx.AsyncClient(transport=_openai_mock_transport(requests, systems)) as client:
        providers = HostedProviders(
            account=_FakeChatGPTAccount(),  # type: ignore[arg-type]
            http=client,
            env={"APRIL_CHATGPT_MODEL": "test-model"},
        )
        backend = _hosted_backend(providers)
        result = await backend.generate_messages(
            "Question",
            messages=[ChatMessage(role="user", content="Question")],
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="voice",
            voice_brain="openai_chatgpt_plan",
        )
    assert result.text == "Hosted answer."
    assert selected == [ConnectionLane.OPENAI_CHATGPT_PLAN]
    assert len(requests) == 2
    assert "You are APRIL's Claude brain" not in systems[0]
    assert "This reply will be spoken aloud." in systems[0]


@pytest.mark.asyncio
async def test_signed_out_voice_chatgpt_does_not_fall_back_to_paid_claude(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ledger = PaidUsageLedger(tmp_path / "data" / "hosted" / "usage.db")
    ledger.consent(True)
    ledger.limits(1.0, 2.0)
    requests: list[httpx.Request] = []
    systems: list[str] = []
    async with httpx.AsyncClient(transport=_openai_mock_transport(requests, systems)) as client:
        providers = HostedProviders(
            account=_FakeChatGPTAccount(signed_in=False),  # type: ignore[arg-type]
            http=client,
            env={
                "APRIL_HOME": str(tmp_path),
                "APRIL_MAX_SINGLE_PAID_REQUEST_USD": "0.25",
                "ANTHROPIC_API_KEY": "test-claude-key",
                "APRIL_CLAUDE_MODEL": "test-claude-model",
            },
        )
        backend = _hosted_backend(providers)
        with pytest.raises(RuntimeUnavailableError) as caught:
            await backend.generate_messages(
                "Question",
                messages=[ChatMessage(role="user", content="Question")],
                temperature=0.2,
                max_output_tokens=30,
                turn_origin="voice",
                voice_brain="openai_chatgpt_plan",
            )
    assert caught.value.details == {"reason": "provider_unavailable"}
    assert requests == []


@pytest.mark.asyncio
async def test_legacy_voice_brain_and_personal_cli_do_not_override_everyday_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    systems: list[str] = []
    selected = _capture_selected_lanes(monkeypatch)
    cli = _FakeCLI()
    async with httpx.AsyncClient(transport=_openai_mock_transport(requests, systems)) as client:
        providers = HostedProviders(
            account=_FakeChatGPTAccount(),  # type: ignore[arg-type]
            http=client,
            env={"APRIL_CHATGPT_MODEL": "test-model", "APRIL_PERSONAL_CLI_ENABLED": "1"},
            cli=cli,
        )
        backend = _hosted_backend(providers)
        voice_result = await backend.generate_messages(
            "Question",
            messages=[ChatMessage(role="user", content="Question")],
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="voice",
            voice_brain="codex_cli",
        )
        text_result = await backend.generate_messages(
            "Question",
            messages=[ChatMessage(role="user", content="Question")],
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="text",
            voice_brain="openai_chatgpt_plan",
        )
    assert voice_result.text == "Hosted answer."
    assert selected == [ConnectionLane.OPENAI_CHATGPT_PLAN, ConnectionLane.OPENAI_CHATGPT_PLAN]
    assert cli.calls == []
    assert text_result.text == "Hosted answer."


@pytest.mark.asyncio
async def test_legacy_codex_voice_brain_does_not_route_to_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected = _capture_selected_lanes(monkeypatch)
    cli = _FakeCLI()
    async with httpx.AsyncClient(transport=_openai_mock_transport([], [])) as client:
        providers = HostedProviders(
            account=_FakeChatGPTAccount(),  # type: ignore[arg-type]
            env={"APRIL_CHATGPT_MODEL": "test-model"},
            http=client,
            cli=cli,
        )
        backend = _hosted_backend(providers)
        result = await backend.generate_messages(
            "Question",
            messages=[ChatMessage(role="user", content="Question")],
            temperature=0.2,
            max_output_tokens=30,
            turn_origin="voice",
            voice_brain="codex_cli",
        )
    assert selected == [ConnectionLane.OPENAI_CHATGPT_PLAN]
    assert result.text == "Hosted answer."
    assert not cli.calls


def test_text_runtime_payload_does_not_gain_voice_fields() -> None:
    request = ChatRequest(model_id="april-brain", messages=[ChatMessage(role="user", content="hi")])
    payload = _runtime_payload(request)
    assert "turn_origin" not in payload
    assert "voice_brain" not in payload
