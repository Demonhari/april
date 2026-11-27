"""Plain-language Fix-code requests are recognised without a model call."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routes import brain as brain_routes
from services.api.routes import chat as chat_routes
from services.api.routes.chat import SELF_PROJECT_MISSING_REPLY, register_chat_routes
from services.api.streaming import sse_event
from services.brain import projects as project_service
from services.brain.config import default_config
from services.brain.fix_intent import FixIntent, detect_fix_intent

OWNER_MESSAGE = (
    "hey look into april git repo. i saw an issue in april. which in starting a new chat "
    "conversation in april . lets use april to fix april."
)
SELF = {"id": "april-self", "name": "APRIL", "repo_path": "/x/april", "is_self": True}
OWNIT = {"id": "ownit", "name": "OWNIT", "repo_path": "/x/ownit", "is_self": False}


@pytest.mark.parametrize(
    "text",
    [
        OWNER_MESSAGE,
        "There's a bug in your code when I open settings",
        "april's codebase has an error on startup, fix it",
        "Let April fix herself: the drawer crashes",
        "fix yourself, the composer is broken",
        "the APRIL repo isn't working after the update",
    ],
)
def test_self_fix_requests_are_recognised(text: str) -> None:
    assert detect_fix_intent(text, [SELF, OWNIT]) == FixIntent(
        is_self=True, project_id="april-self"
    )
    assert detect_fix_intent(text, [OWNIT]) == FixIntent(is_self=True, project_id=None)


@pytest.mark.parametrize(
    "text",
    [
        "What's the weather like in April?",
        "I had a tax issue in April",
        "remind me to fix the sink in April",
        "April, can you fix this email for me?",
        "how do I fix my bike chain",
        "explain your code style preferences",
        "look into the april release notes",
        "",
    ],
)
def test_ordinary_chat_is_not_a_fix_request(text: str) -> None:
    assert detect_fix_intent(text, [SELF, OWNIT]) is None


def test_named_projects_need_an_action_and_a_code_noun() -> None:
    assert detect_fix_intent("please fix the checkout bug in the ownit repo", [SELF, OWNIT]) == (
        FixIntent(is_self=False, project_id="ownit")
    )
    assert detect_fix_intent("ownit has an issue", [SELF, OWNIT]) is None
    scratch = dict(OWNIT, is_scratch=True)
    assert detect_fix_intent("fix the bug in the ownit repo", [scratch]) is None


# --- chat routing --------------------------------------------------------------


def _config(projects: list[dict[str, object]], project_id: str | None) -> Any:
    config = default_config()
    workflow = next(row for row in config.workflows if row["id"] == "fix-code")
    workflow["enabled"] = True
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = project_id
    return replace(config, projects=projects)


def _app(
    monkeypatch: Any, store: Any, manager: Any, messages: list[str], home: Path | None = None
) -> TestClient:
    monkeypatch.setattr(chat_routes, "_store", lambda _app, _active: store)
    monkeypatch.setattr(chat_routes, "_paid_authorized", lambda _active: False)
    monkeypatch.setattr(chat_routes, "get_brain_run_manager", lambda _app, _active: manager)

    async def value(result: object) -> object:
        return result

    async def add(_conversation_id: str, _role: str, text: str) -> None:
        messages.append(text)

    memory = SimpleNamespace(
        create_conversation=lambda **_kwargs: value("conversation-1"),
        ensure_conversation=lambda *_args, **_kwargs: value(None),
        add_message=add,
    )
    import tempfile

    active = SimpleNamespace(
        memory=memory, settings=SimpleNamespace(home=home or Path(tempfile.mkdtemp()))
    )

    async def authorized() -> Any:
        return active

    app = FastAPI()
    register_chat_routes(app, authorized, sse_event=sse_event)
    return TestClient(app)


class _Manager:
    def __init__(self) -> None:
        self.launched: list[tuple[Any, str]] = []

    def launch(self, workflow: Any, task: str, **_kwargs: Any) -> str:
        self.launched.append((workflow, task))
        return "run-12345678"

    def get(self, _run_id: str) -> dict[str, object]:
        return {"run_id": "run-12345678", "state": "committed", "branch": "april/x"}

    def is_active(self, _run_id: str) -> bool:
        return False


def _project(path: Path, project_id: str, *, is_self: bool) -> dict[str, object]:
    return {
        "id": project_id,
        "name": "APRIL" if is_self else "Sample",
        "repo_path": str(path),
        "base_branch": "main",
        "test_commands": [["make", "desktop-js"]],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": is_self,
    }


def test_owner_message_starts_fix_code_on_the_self_project(
    tmp_path: Path, monkeypatch: Any
) -> None:
    sample = _project(tmp_path / "s", "sample", is_self=False)
    april = _project(tmp_path / "a", "april-self", is_self=True)
    config = _config([sample, april], "sample")
    store = SimpleNamespace(load=lambda: config)
    manager = _Manager()
    messages: list[str] = []
    client = _app(monkeypatch, store, manager, messages)
    response = client.post("/chat/stream", json={"message": OWNER_MESSAGE, "origin": "text"})
    assert response.status_code == 200
    assert "needs a selected local project" not in response.text
    assert len(manager.launched) == 1
    workflow, task = manager.launched[0]
    assert task == OWNER_MESSAGE
    worktree = next(node for node in workflow["nodes"] if node["type"] == "dev.worktree_create")
    assert worktree["config"] == {"project_id": "april-self"}
    # The saved workflow is untouched: only this run targets the self project.
    saved = next(row for row in config.workflows if row["id"] == "fix-code")
    saved_node = next(node for node in saved["nodes"] if node["type"] == "dev.worktree_create")
    assert saved_node["config"]["project_id"] == "sample"


def test_missing_self_checkout_explains_and_opens_projects(
    tmp_path: Path, monkeypatch: Any
) -> None:
    config = _config([_project(tmp_path / "s", "sample", is_self=False)], "sample")
    store = SimpleNamespace(load=lambda: config)
    monkeypatch.setattr(chat_routes, "april_repo_path", lambda: tmp_path / "missing")
    monkeypatch.setattr(brain_routes, "april_repo_path", lambda: tmp_path / "missing")
    manager = _Manager()
    messages: list[str] = []
    client = _app(monkeypatch, store, manager, messages)
    response = client.post("/chat/stream", json={"message": OWNER_MESSAGE, "origin": "text"})
    assert response.status_code == 200
    assert "settings/brain" in response.text
    assert messages[-1] == SELF_PROJECT_MISSING_REPLY
    assert not manager.launched


def test_self_fix_request_registers_the_checkout_with_real_tests(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo = tmp_path / "april"
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(repo)],
        check=True,
        capture_output=True,
    )
    for module in (chat_routes, brain_routes, project_service):
        monkeypatch.setattr(module, "april_repo_path", lambda: repo)
    from services.brain.config import BrainConfigStore

    real_store = BrainConfigStore(tmp_path / "home")
    active_home = SimpleNamespace(home=tmp_path / "home")
    manager = _Manager()
    messages: list[str] = []
    client = _app(monkeypatch, real_store, manager, messages)
    # _app gives a placeholder home; the helper needs the real data directory.
    monkeypatch.setattr(
        brain_routes,
        "register_april_self_project",
        _with_home(brain_routes.register_april_self_project, active_home),
    )
    monkeypatch.setattr(
        chat_routes,
        "register_april_self_project",
        _with_home(brain_routes.register_april_self_project, active_home),
    )
    response = client.post("/chat/stream", json={"message": OWNER_MESSAGE, "origin": "text"})
    assert response.status_code == 200, response.text
    saved = real_store.load()
    self_project = next(row for row in saved.projects if row["id"] == "april-self")
    assert self_project["is_self"] is True
    assert self_project["test_commands"], "a chat-registered self project always has tests"
    fix_code = next(row for row in saved.workflows if row["id"] == "fix-code")
    node = next(item for item in fix_code["nodes"] if item["type"] == "dev.worktree_create")
    assert node["config"]["project_id"] == "april-self", "an empty Fix code project is filled"
    # Fix code itself is still off by default, so nothing launches yet.
    assert not manager.launched
    assert messages[-1].startswith("Fix code is off.")


def _with_home(function: Any, settings: Any) -> Any:
    def call(store: Any, _active: Any, **kwargs: Any) -> Any:
        return function(store, SimpleNamespace(settings=settings), **kwargs)

    return call
