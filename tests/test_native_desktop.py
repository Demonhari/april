"""Offline tests for the single-process native desktop transport."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from apps.desktop.diagnostics import LiveDiagnostics
from apps.desktop.native_app import (
    DesktopHost,
    NativeBridge,
    _oauth_callback_body,
    _oauth_callback_failure,
    _safe_path,
)
from services.april_runtime.client import RuntimeClient


@pytest.mark.parametrize("path", [
    "https://example.com", "//example.com", "relative", "/line\nbreak",
    "/" + "a" * 2200,
])
def test_native_transport_rejects_untrusted_destinations(path: str) -> None:
    with pytest.raises(ValueError, match="Invalid native"):
        _safe_path(path)


def test_verify_bridge_is_disabled_without_explicit_verify_profile() -> None:
    bridge = NativeBridge(object())  # type: ignore[arg-type]
    with patch.dict(os.environ, {}, clear=True):
        assert bridge.verification_open_screen() is None
        assert bridge.verification_run() == {"enabled": False}


def test_long_oauth_callback_path_reaches_core_but_other_path_stays_limited() -> None:
    host = object.__new__(DesktopHost)
    seen: list[str] = []

    async def fake_request(
        method: str, path: str, _body: object, _raw_type: object
    ) -> dict[str, object]:
        assert method == "GET"
        seen.append(path)
        return {"ok": True, "status": 200, "data": {}, "error": None}

    host._request = fake_request  # type: ignore[method-assign]
    host._submit = lambda coroutine: asyncio.run(coroutine)
    callback = "/auth/callback?code=" + "c" * 2980
    assert len(callback) >= 3000
    assert host.request("GET", callback)["ok"]
    assert seen == [callback]

    rejected = host.request("GET", "/other?value=" + "x" * 3000)
    assert rejected["error"]["code"] == "invalid_path"
    assert seen == [callback]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("invalid_path", "callback_path_rejected"),
        ("native_unavailable", "native_unavailable"),
        ("native_error", "native_error"),
    ],
)
def test_native_oauth_failure_without_reason_gets_safe_reason(
    code: str, expected: str, tmp_path: Path
) -> None:
    log = LiveDiagnostics(tmp_path / "live.log", echo=False)
    outcome = {
        "ok": False,
        "error": {"code": code, "message": "fixed failure"},
    }
    with patch("apps.desktop.native_app.event", side_effect=log.emit):
        reason, error_type = _oauth_callback_failure(outcome)
    row = json.loads((tmp_path / "live.log").read_text(encoding="utf-8"))
    assert reason == expected
    assert error_type is None
    assert row["reason"] == expected
    assert f"reason: {expected}".encode() in _oauth_callback_body(False, reason)


def test_native_host_uses_embedded_apps_and_no_listening_ports() -> None:
    runtime = FastAPI()
    core = FastAPI()
    core.state.container = object()
    seen: list[str] = []
    callback_query_lengths: list[int] = []

    @core.get("/probe")
    async def probe(request: Request) -> dict[str, str | None]:
        seen.append("core")
        return {"auth": request.headers.get("authorization")}

    @core.get("/auth/callback")
    async def oauth_callback(request: Request) -> dict[str, str]:
        callback_query_lengths.append(len(request.url.query))
        return {"reached": "core"}

    @core.get("/capabilities")
    async def features() -> dict[str, object]:
        return {"features": {"events": True, "work": True}, "capabilities": []}

    @core.post("/chat/stream")
    async def chat_stream() -> StreamingResponse:
        async def events():
            yield ('event: token\ndata: {"request_id":"local","event":"token",'
                   '"payload":{"text":"Hello"}}\n\n')
            yield ('event: done\ndata: {"request_id":"local","event":"done",'
                   '"payload":{}}\n\n')
        return StreamingResponse(events(), media_type="text/event-stream")

    config = SimpleNamespace(
        runtime=SimpleNamespace(backend="hosted", request_timeout_seconds=5),
        api=SimpleNamespace(token="secret-on-python-side", port=18765),
    )
    with (
        patch("apps.desktop.native_app.get_settings", return_value=config),
        patch("apps.desktop.native_app.audit_startup_decision",
              return_value=SimpleNamespace(accepted=True)),
        patch("apps.desktop.native_app.create_runtime_app", return_value=runtime),
        patch("apps.desktop.native_app.create_application", return_value=core),
    ):
        host = DesktopHost()
        host.start()
        try:
            bridge = NativeBridge(host)
            assert not hasattr(bridge, "get_token")
            with patch("apps.desktop.native_app.webbrowser.open", return_value=True) as browser:
                assert bridge.open_external("https://example.com/oauth")
                assert not bridge.open_external("http://localhost:8765/")
                assert not bridge.open_external("javascript:alert(1)")
                browser.assert_called_once_with("https://example.com/oauth", new=2)
            assert bridge.request("GET", "/probe")["data"]["auth"] == (
                "Bearer secret-on-python-side"
            )
            long_callback = "/auth/callback?code=" + "c" * 3000
            result = bridge.request("GET", long_callback)
            assert result["ok"] is True
            assert result["data"]["reached"] == "core"
            assert callback_query_lengths == [len("code=" + "c" * 3000)]
            assert bridge.request("GET", "/capabilities")["data"]["features"]["events"] is False
            assert bridge.request("GET", "//evil")["status"] == 400
            stream = bridge.stream_start("/chat/stream", {"message": "Hi"})
            assert stream["ok"]
            received = []
            for _ in range(20):
                packet = bridge.stream_next(stream["id"])
                received.extend(packet["events"])
                if packet["done"]:
                    break
            assert [row["event"] for row in received] == ["token", "done"]
            assert seen == ["core"]
            assert host._oauth_server is None
        finally:
            host.stop()


@pytest.mark.asyncio
async def test_runtime_client_uses_in_process_httpx_transport() -> None:
    runtime = FastAPI()

    @runtime.get("/runtime/health")
    async def health(request: Request) -> dict[str, str]:
        return {
            "status": "ok", "backend": "hosted",
            "auth": request.headers.get("authorization", ""),
        }

    client = RuntimeClient(
        "http://runtime.internal", token="opaque-python-token",
        transport=httpx.ASGITransport(app=runtime),
    )
    result = await client.health()
    assert result["status"] == "ok"
    assert result["backend"] == "hosted"
    assert result["auth"] == "Bearer opaque-python-token"
