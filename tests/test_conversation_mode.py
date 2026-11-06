"""Networkless checks for Conversation Mode settings and native ownership."""

from __future__ import annotations

from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType, SimpleNamespace

from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.conversation_mode import ConversationModeSettings
from apps.desktop.native_app import DesktopHost, NativeBridge
from apps.desktop.voice_wake import DesktopVoiceWake
from services.april_runtime.client import _runtime_payload
from services.april_runtime.hosted_backend import HostedBackend
from services.april_runtime.schemas import ChatMessage, ChatRequest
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
    assert settings.status()["microphone_consent"] is True
    reloaded = ConversationModeSettings(tmp_path)
    assert reloaded.status()["voice_brain"] == "codex_cli"


def test_native_conversation_start_checks_consent_route_and_end_reason() -> None:
    class Wake:
        def __init__(self) -> None:
            self.active: list[bool] = []

        def set_conversation_active(self, active: bool) -> None:
            self.active.append(active)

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
    assert voice_call["required_lane"] is ConnectionLane.OPENAI_CHATGPT_PLAN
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
    assert text_call["required_lane"] is None
    assert "This reply will be spoken aloud." not in str(text_call["system"])


def test_text_runtime_payload_does_not_gain_voice_fields() -> None:
    request = ChatRequest(model_id="april-brain", messages=[ChatMessage(role="user", content="hi")])
    payload = _runtime_payload(request)
    assert "turn_origin" not in payload
    assert "voice_brain" not in payload
