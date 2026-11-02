"""Offline tests for the single-process native desktop transport."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from apps.desktop.native_app import DesktopHost, NativeBridge, _safe_path
from services.april_runtime.client import RuntimeClient


@pytest.mark.parametrize("path", [
    "https://example.com", "//example.com", "relative", "/line\nbreak",
    "/" + "a" * 2200,
])
def test_native_transport_rejects_untrusted_destinations(path: str) -> None:
    with pytest.raises(ValueError, match="Invalid native"):
        _safe_path(path)


def test_native_host_uses_embedded_apps_and_no_listening_ports() -> None:
    runtime = FastAPI()
    core = FastAPI()
    core.state.container = object()
    seen: list[str] = []

    @core.get("/probe")
    async def probe(request: Request) -> dict[str, str | None]:
        seen.append("core")
        return {"auth": request.headers.get("authorization")}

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
