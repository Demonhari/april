"""Advanced Settings discovers local preview access without probing a denied route."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routes import capabilities as capabilities_routes
from services.api.routes.capabilities import register_capability_routes
from services.api.routes.developer import register_developer_routes


def test_developer_preview_capability_is_false_when_local_gate_is_off(
    tmp_path: Path, monkeypatch: Any
) -> None:
    active = SimpleNamespace(
        settings=SimpleNamespace(
            home=tmp_path,
            environment="production",
            api=SimpleNamespace(host="127.0.0.1", cors_enabled=False),
        )
    )

    async def authorized() -> Any:
        return active

    monkeypatch.delenv("APRIL_DEVELOPER_ENABLED", raising=False)
    monkeypatch.setattr(capabilities_routes, "hosted_speech_available", lambda _app: False)
    app = FastAPI()
    register_capability_routes(app, authorized)
    register_developer_routes(app, authorized)
    client = TestClient(app)
    capabilities = client.get("/capabilities")
    assert capabilities.status_code == 200
    assert capabilities.json()["features"]["developer_preview"] is False
    # The strict authorization boundary remains intact.
    assert client.get("/developer/status").status_code == 403
