"""Networkless tests for the owner-authenticated APRIL Brain API."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.desktop.diagnostics import LiveDiagnostics
from services.api.routes import brain as brain_routes
from services.api.routes.brain import register_brain_routes
from services.brain.config import default_config


class FakeAccount:
    def read(self) -> dict[str, str]:
        return {"subject": "account-subject"}

    def cached_models(self, _subject: str, *, now: float) -> list[dict[str, str]]:
        assert now >= 0
        return [{"slug": "fast-model", "display_name": "Fast model"}]


def _client(tmp_path: Path, monkeypatch: Any) -> tuple[TestClient, list[dict[str, Any]]]:
    active = SimpleNamespace(
        settings=SimpleNamespace(home=tmp_path, database_path=tmp_path / "data" / "april.db"),
    )

    async def authorized() -> Any:
        return active

    async def lane(_app: FastAPI, _active: Any, provider: str) -> dict[str, str]:
        return {"id": provider, "state": "connected", "label": provider}

    monkeypatch.setattr(brain_routes, "_lane", lane)
    monkeypatch.setattr(brain_routes, "_oauth", lambda _app, _active: FakeAccount())
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        brain_routes,
        "event",
        lambda name, **fields: events.append({"event": name, **fields}),
    )
    app = FastAPI()
    register_brain_routes(app, authorized)
    return TestClient(app), events


def test_get_brain_shape_and_cached_models(tmp_path: Path, monkeypatch: Any) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    response = client.get("/brain")
    assert response.status_code == 200
    payload = response.json()
    assert payload["config"] == default_config().as_dict()
    assert set(payload["allowed_providers"]) == {"everyday", "deep_thinker", "coder", "reviewer"}
    assert payload["connection_status"]["openai_chatgpt_plan"]["state"] == "connected"
    assert payload["chatgpt_models"] == [{"slug": "fast-model", "display_name": "Fast model"}]
    assert payload["locked_rules"]


def test_put_returns_fixed_validation_errors_and_diagnostics(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, events = _client(tmp_path, monkeypatch)
    raw = default_config().as_dict()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    assert isinstance(roles["everyday"], dict)
    roles["everyday"]["provider"] = "codex_cli"
    response = client.put("/brain", json=raw)
    assert response.status_code == 422
    assert response.json()["errors"] == [
        {"field": "roles.everyday.provider", "code": "provider_not_allowed"}
    ]
    assert events[-1] == {
        "event": "brain.save",
        "state": "failed",
        "reason": "provider_not_allowed",
    }


def test_save_reset_history_and_restore(tmp_path: Path, monkeypatch: Any) -> None:
    client, events = _client(tmp_path, monkeypatch)
    raw = default_config().as_dict()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    assert isinstance(roles["reviewer"], dict)
    roles["reviewer"]["daily_limit"] = 9
    saved = client.put("/brain", json=raw)
    assert saved.status_code == 200
    saved_version = saved.json()["version"]
    assert events[-1] == {"event": "brain.save", "state": "success", "version": saved_version}
    history = client.get("/brain/history").json()["history"]
    assert history[0]["version"] == saved_version
    reset = client.post("/brain/reset")
    assert reset.status_code == 200
    assert client.get("/brain").json()["config"] == default_config().as_dict()
    restored = client.post(f"/brain/restore/{saved_version}")
    assert restored.status_code == 200
    assert client.get("/brain").json()["config"] == raw


def test_brain_diagnostics_keep_only_allowlisted_reason_and_version(tmp_path: Path) -> None:
    diagnostics = LiveDiagnostics(tmp_path / "live.log", echo=False)
    assert diagnostics.emit("brain.save", state="success", version=7, token="private-token")
    assert diagnostics.emit("brain.save", state="failed", reason="provider_not_allowed")
    assert diagnostics.emit("brain.save", state="failed", reason="unexpected-owner-value")
    log_text = diagnostics.path.read_text(encoding="utf-8")
    records = [json.loads(line) for line in log_text.splitlines()]
    assert records[0]["version"] == 7
    assert "token" not in records[0]
    assert records[1]["reason"] == "provider_not_allowed"
    assert "reason" not in records[2]
    assert "private-token" not in log_text
