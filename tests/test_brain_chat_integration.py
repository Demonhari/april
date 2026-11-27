"""Networkless chat routing into the Fix Code run card stream."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routes import chat as chat_routes
from services.api.routes.chat import register_chat_routes
from services.api.streaming import sse_event
from services.brain.config import default_config


def test_enabled_fix_code_phrase_starts_manager_and_streams_run_card(
    tmp_path: Path, monkeypatch: Any
) -> None:
    config = default_config()
    workflow = next(row for row in config.workflows if row["id"] == "fix-code")
    workflow["enabled"] = True
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = "sample"
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(tmp_path),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    config = replace(config, projects=[project])

    class FakeStore:
        def load(self) -> Any:
            return config

    class FakeManager:
        def __init__(self) -> None:
            self.launch_args: tuple[Any, ...] | None = None
            self.calls = 0

        def launch(self, selected: Any, task: str, **kwargs: Any) -> str:
            self.launch_args = (selected, task, kwargs)
            return "run-12345678"

        def get(self, _run_id: str) -> dict[str, object]:
            self.calls += 1
            return {"run_id": "run-12345678", "state": "committed", "branch": "april/sample-test"}

        def is_active(self, _run_id: str) -> bool:
            return False

    manager = FakeManager()
    monkeypatch.setattr(chat_routes, "_store", lambda _app, _active: FakeStore())
    monkeypatch.setattr(chat_routes, "_paid_authorized", lambda _active: False)
    monkeypatch.setattr(chat_routes, "get_brain_run_manager", lambda _app, _active: manager)
    memory = SimpleNamespace(
        create_conversation=lambda **_kwargs: _async_value("conversation-1"),
        ensure_conversation=lambda *_args, **_kwargs: _async_value(None),
        add_message=lambda *_args, **_kwargs: _async_value(None),
    )
    active = SimpleNamespace(memory=memory, settings=SimpleNamespace(home=tmp_path))

    async def authorized() -> Any:
        return active

    app = FastAPI()
    register_chat_routes(app, authorized, sse_event=sse_event)
    response = TestClient(app).post("/chat/stream", json={"message": "fix the sample header"})
    assert response.status_code == 200
    assert "event: workflow_run" in response.text
    assert '"state": "committed"' in response.text
    assert "Fix-code run committed" in response.text
    assert manager.launch_args is not None
    assert manager.launch_args[1] == "fix the sample header"
    assert manager.launch_args[2]["projects"] == [project]


def test_disabled_fix_code_phrase_returns_setup_message_without_legacy_intercept(
    tmp_path: Path, monkeypatch: Any
) -> None:
    config = default_config()

    class FakeStore:
        def load(self) -> Any:
            return config

    monkeypatch.setattr(chat_routes, "_store", lambda _app, _active: FakeStore())
    monkeypatch.setattr(chat_routes, "_paid_authorized", lambda _active: False)
    monkeypatch.setattr(
        chat_routes,
        "get_brain_run_manager",
        lambda *_args: (_ for _ in ()).throw(AssertionError("disabled workflow must not launch")),
    )
    messages: list[tuple[str, str]] = []
    memory = SimpleNamespace(
        create_conversation=lambda **_kwargs: _async_value("conversation-1"),
        ensure_conversation=lambda *_args, **_kwargs: _async_value(None),
        add_message=lambda _conversation_id, role, text: _append(messages, role, text),
    )
    active = SimpleNamespace(memory=memory, settings=SimpleNamespace(home=tmp_path))

    async def authorized() -> Any:
        return active

    app = FastAPI()
    register_chat_routes(app, authorized, sse_event=sse_event)
    response = TestClient(app).post(
        "/chat/stream", json={"message": "fix: sample task", "origin": "text"}
    )
    assert response.status_code == 200
    assert "Fix code is off." in response.text
    assert "Set up Fix code." in response.text
    assert "This request needs a selected local project" not in response.text
    assert messages[-1] == (
        "assistant",
        "Fix code is off. Use Settings → APRIL Brain → Workflows → Set up Fix code.",
    )


async def _append(messages: list[tuple[str, str]], role: str, text: str) -> None:
    messages.append((role, text))


async def _async_value(value: object) -> object:
    return value
