"""Guard native APRIL startup against FastAPI route schema failures.

Runs offline: no provider credentials, audio device, database, server, or model.
"""

from __future__ import annotations

import io
import sys
import wave
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.check_native_desktop_routes import check_live_diagnostics, check_routes
from services.api.application import create_application
from services.api.routes.capabilities import hosted_speech_available
from services.api.routes.speech import register_speech_routes


def _wav_sample() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16_000)
        output.writeframes(b"\x00\x00" * 3_200)
    return stream.getvalue()


def test_native_core_can_register_all_routes_without_starting_a_server(
    settings_tmp: Any, monkeypatch: Any
) -> None:
    """The native host uses create_application() before it creates a window."""
    monkeypatch.setattr("services.api.application.get_settings", lambda: settings_tmp)

    async def build_container() -> Any:
        raise AssertionError("Native route registration must not start workers")

    async def readiness(_active: Any) -> dict[str, Any]:
        return {"checks": []}

    app = create_application(
        container_builder=build_container,
        readiness_payload=readiness,
    )
    routes = {
        (method, route.path) for route in app.routes for method in getattr(route, "methods", ())
    }
    assert ("POST", "/voice/transcribe") in routes
    assert ("POST", "/chat/stream") in routes
    assert ("GET", "/capabilities") in routes


def test_packaging_route_registration_check() -> None:
    assert check_routes() >= 5
    check_live_diagnostics()


def test_hosted_cloudflare_speech_is_discoverable_without_local_models() -> None:
    app = FastAPI()
    module_name = "services.april_runtime.cloudflare_backend"
    backend_module = ModuleType(module_name)
    cloudflare_client = SimpleNamespace(configured=lambda: object())
    backend_module.CloudflareClient = cloudflare_client  # type: ignore[attr-defined]
    with patch.dict(sys.modules, {module_name: backend_module}):
        assert hosted_speech_available(app) is True

        def not_configured() -> object:
            raise RuntimeError("not configured")

        cloudflare_client.configured = not_configured
        assert hosted_speech_available(app) is False
        app.state.assistant_speech_provider = object()
        assert hosted_speech_available(app) is True


def test_hosted_speech_success_and_error_responses_register() -> None:
    app = FastAPI()

    async def authorized() -> None:
        return None

    register_speech_routes(app, authorized)
    route = next(route for route in app.routes if route.path == "/voice/transcribe")
    assert route.response_model is None

    class SpeechStub:
        async def transcribe(self, audio: bytes) -> str:
            assert audio.startswith(b"RIFF")
            return "transcribed"

    app.state.assistant_speech_provider = SpeechStub()
    with TestClient(app) as client:
        wrong_type = client.post(
            "/voice/transcribe",
            content=b"not wav",
            headers={"content-type": "text/plain"},
        )
        assert wrong_type.status_code == 415

        success = client.post(
            "/voice/transcribe",
            content=_wav_sample(),
            headers={"content-type": "audio/wav"},
        )
        assert success.status_code == 200
        assert success.json() == {"text": "transcribed", "provider": "cloudflare"}

        class FailingSpeech:
            async def transcribe(self, audio: bytes) -> str:
                raise RuntimeError("synthetic provider failure")

        app.state.assistant_speech_provider = FailingSpeech()
        failure = client.post(
            "/voice/transcribe",
            content=_wav_sample(),
            headers={"content-type": "audio/wav"},
        )
        assert failure.status_code == 503
        assert failure.json()["error"]["code"] == "speech_unavailable"
