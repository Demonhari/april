"""Conversation-first repository work: look into, change, follow-ups."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routes import brain as brain_routes
from services.api.routes import chat as chat_routes
from services.api.routes.brain import list_repo_choices, register_brain_routes
from services.api.routes.chat import register_chat_routes
from services.api.streaming import sse_event
from services.brain.conversation_repos import ConversationRepoStore
from services.brain.repo_intent import RepoRef, classify_action, detect_repo_intent
from tests.test_brain_fix_intent import _config, _Manager, _project

SELF_ROW = {"id": "april-self", "name": "APRIL", "is_self": True, "repo_path": "/x/april"}
OWNIT_ROW = {
    "id": "gh-demonhari-ownit",
    "name": "ownit",
    "source": {"kind": "github", "full_name": "Demonhari/ownit"},
    "repo_path": "/x/ownit",
}
CATALOG = [
    {"full_name": "Demonhari/april", "name": "april"},
    {"full_name": "Demonhari/ownit", "name": "ownit"},
    {"full_name": "Demonhari/GoodOne", "name": "GoodOne"},
    {"full_name": "Demonhari/manas", "name": "manas"},
]
APRIL = RepoRef("self", "APRIL", "april-self")


# --- intent ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "action", "label"),
    [
        ("hey april, look into april git repo and make changes to chat history", "change", "APRIL"),
        ("look into april git repo, how does the drawer load conversations?", "read", "APRIL"),
        ("why does the checkout page crash in the goodone app", "read", "GoodOne"),
        ("there's a bug in the manas app login", "change", "manas"),
        ("explain the cart code in Demonhari/ownit", "read", "ownit"),
    ],
)
def test_explicit_repo_requests(text: str, action: str, label: str) -> None:
    intent = detect_repo_intent(text, projects=[SELF_ROW, OWNIT_ROW], catalog_rows=CATALOG)
    assert intent is not None
    assert intent.action == action
    assert intent.target is not None
    assert intent.target.label == label
    assert intent.from_memory is False


@pytest.mark.parametrize(
    "text",
    [
        "hey april what's the weather",
        "remind me to fix the sink in April",
        "add a reminder for 9am",
        "how are you today",
        "what is the capital of france",
        "make me a cup of tea",
    ],
)
def test_ordinary_chat_stays_chat_even_inside_a_repo_conversation(text: str) -> None:
    assert (
        detect_repo_intent(text, projects=[SELF_ROW], catalog_rows=CATALOG, remembered=APRIL)
        is None
    )


def test_follow_ups_use_the_conversation_repo() -> None:
    intent = detect_repo_intent(
        "now make the drawer wider", projects=[SELF_ROW], catalog_rows=CATALOG, remembered=APRIL
    )
    assert intent is not None
    assert intent.target == APRIL
    assert intent.from_memory is True
    assert intent.action == "change"
    go = detect_repo_intent("go ahead", projects=[], remembered=APRIL)
    assert go is not None
    assert go.go_ahead is True
    assert detect_repo_intent("go ahead", projects=[]) is None


def test_two_repos_ask_which_and_bare_april_never_selects_the_repo() -> None:
    both = detect_repo_intent(
        "look into ownit and manas repos", projects=[OWNIT_ROW], catalog_rows=CATALOG
    )
    assert both is not None
    assert both.target is None
    assert {ref.label for ref in both.candidates} == {"ownit", "manas"}
    assert detect_repo_intent("fix the april calendar", projects=[], catalog_rows=CATALOG) is None
    assert classify_action("look into it and then fix it") == "change"


# --- store and listing -------------------------------------------------------------


def test_conversation_store_is_private_bounded_and_keeps_findings(tmp_path: Path) -> None:
    store = ConversationRepoStore(tmp_path / "brain" / "conversation_repos.json")
    assert store.get("conv-1") is None
    store.set("conv-1", APRIL)
    store.remember_findings("conv-1", "why is chat slow?", "Because of X in chat.py:10")
    assert store.get("conv-1") == APRIL
    assert store.findings("conv-1") == {
        "question": "why is chat slow?",
        "answer": "Because of X in chat.py:10",
    }
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    store.set("conv-1", RepoRef("github", "manas", None, "Demonhari/manas"))
    assert store.findings("conv-1") is None, "findings belong to the previous repo"
    store.set("conv-1", None)
    assert store.get("conv-1") is None
    assert store.get("../escape") is None


def test_repo_choices_list_april_first_then_projects_then_github() -> None:
    choices = list_repo_choices([OWNIT_ROW, SELF_ROW], CATALOG)
    labels = [item["label"] for item in choices]
    assert labels[0] == "APRIL"
    assert labels[1] == "ownit"
    assert "GoodOne" in labels
    assert labels.count("ownit") == 1, "a registered GitHub repo is listed once"
    assert labels.count("APRIL") == 1
    assert [item["label"] for item in list_repo_choices([], CATALOG, "good")] == ["GoodOne"]
    without_self = list_repo_choices([OWNIT_ROW], CATALOG)
    assert without_self[0]["kind"] == "self", "Demonhari/april is APRIL itself"
    assert without_self[0]["full_name"] == "Demonhari/april"
    assert sum(1 for item in choices if item["full_name"] == "Demonhari/april") == 0


# --- chat routing ----------------------------------------------------------------


class FakeCatalog:
    def __init__(self, checkout: Path) -> None:
        self.checkout = checkout
        self.materialized: list[str] = []

    def settings(self) -> dict[str, object]:
        return {"enabled": True}

    def rows(self) -> list[dict[str, Any]]:
        return CATALOG

    def materialize_checkout(self, row: dict[str, Any]) -> tuple[Path, str]:
        self.materialized.append(str(row["full_name"]))
        return self.checkout, "managed"


class FakeExplorer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Path, str]] = []

    async def explore(self, question: str, checkout: Path, *, repo_label: str, cancel: Any) -> str:
        self.calls.append((question, checkout, repo_label))
        return f"**Finding** for {repo_label}: see `chat.py:42`."


def _client(
    tmp_path: Path, monkeypatch: Any, config: Any, manager: _Manager
) -> tuple[TestClient, FakeExplorer, FakeCatalog, list[str]]:
    explorer = FakeExplorer()
    catalog = FakeCatalog(tmp_path / "checkout")
    (tmp_path / "checkout").mkdir()
    messages: list[str] = []
    store = SimpleNamespace(load=lambda: config)
    monkeypatch.setattr(chat_routes, "_store", lambda _app, _active: store)
    monkeypatch.setattr(chat_routes, "_paid_authorized", lambda _active: False)
    monkeypatch.setattr(chat_routes, "get_brain_run_manager", lambda _app, _active: manager)
    monkeypatch.setattr(chat_routes, "get_github_catalog", lambda _app, _active: catalog)
    monkeypatch.setattr(chat_routes, "get_repo_explorer", lambda _app, _active: explorer)

    async def value(result: object) -> object:
        return result

    async def add(_conversation_id: str, _role: str, text: str) -> None:
        messages.append(text)

    memory = SimpleNamespace(
        create_conversation=lambda **_kwargs: value("conversation-1"),
        ensure_conversation=lambda *_args, **_kwargs: value(None),
        add_message=add,
    )
    active = SimpleNamespace(memory=memory, settings=SimpleNamespace(home=tmp_path / "home"))

    async def authorized() -> Any:
        return active

    app = FastAPI()
    register_chat_routes(app, authorized, sse_event=sse_event)
    return TestClient(app), explorer, catalog, messages


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines and "data" in lines:
            found.append((lines["event"], json.loads(lines["data"])["payload"]))
    return found


def test_look_into_reads_the_repo_and_remembers_it(tmp_path: Path, monkeypatch: Any) -> None:
    april = _project(tmp_path / "april", "april-self", is_self=True)
    config = _config([april], "april-self")
    manager = _Manager()
    client, explorer, _catalog, messages = _client(tmp_path, monkeypatch, config, manager)
    question = "hey april, look into april git repo. how does a new chat conversation start?"
    response = client.post("/chat/stream", json={"message": question, "origin": "text"})
    assert response.status_code == 200
    names = [name for name, _payload in _events(response.text)]
    assert names[:3] == ["meta", "repo_selected", "repo_activity"]
    assert "final_answer" in names
    assert not manager.launched, "reading never starts a code change"
    assert explorer.calls[0][1] == Path(april["repo_path"])
    assert messages[-1].startswith("**Finding** for APRIL")

    # Follow-up in the same conversation, no repo named: a change on APRIL.
    follow = client.post(
        "/chat/stream",
        json={
            "message": "now make the new chat button reset the composer",
            "conversation_id": "conversation-1",
            "origin": "text",
        },
    )
    assert follow.status_code == 200
    assert len(manager.launched) == 1
    workflow, task = manager.launched[0]
    node = next(item for item in workflow["nodes"] if item["type"] == "dev.worktree_create")
    assert node["config"] == {"project_id": "april-self"}
    assert task == "now make the new chat button reset the composer"


def test_go_ahead_hands_the_findings_to_the_coder(tmp_path: Path, monkeypatch: Any) -> None:
    april = _project(tmp_path / "april", "april-self", is_self=True)
    config = _config([april], "april-self")
    manager = _Manager()
    client, _explorer, _catalog, _messages = _client(tmp_path, monkeypatch, config, manager)
    client.post(
        "/chat/stream",
        json={"message": "look into april's code: why does a new chat keep old messages?"},
    )
    client.post("/chat/stream", json={"message": "go ahead", "conversation_id": "conversation-1"})
    assert len(manager.launched) == 1
    task = manager.launched[0][1]
    assert "why does a new chat keep old messages?" in task
    assert "chat.py:42" in task
    assert task.endswith("Owner: go ahead")


def test_unregistered_github_repo_reads_a_checkout_and_changes_via_auto(
    tmp_path: Path, monkeypatch: Any
) -> None:
    april = _project(tmp_path / "april", "april-self", is_self=True)
    config = _config([april], "april-self")
    manager = _Manager()
    client, explorer, catalog, _messages = _client(tmp_path, monkeypatch, config, manager)
    client.post("/chat/stream", json={"message": "why does checkout crash in the goodone app"})
    assert catalog.materialized == ["Demonhari/GoodOne"]
    assert explorer.calls[0][2] == "Demonhari/GoodOne"
    client.post(
        "/chat/stream",
        json={"message": "fix the checkout crash in the goodone app"},
    )
    assert len(manager.launched) == 1
    workflow, _task = manager.launched[0]
    node = next(item for item in workflow["nodes"] if item["type"] == "dev.worktree_create")
    assert node["config"] == {"project_id": "auto"}


def test_ambiguous_repo_asks_which(tmp_path: Path, monkeypatch: Any) -> None:
    config = _config([_project(tmp_path / "april", "april-self", is_self=True)], "april-self")
    manager = _Manager()
    client, explorer, _catalog, messages = _client(tmp_path, monkeypatch, config, manager)
    client.post("/chat/stream", json={"message": "look into the goodone and manas repos"})
    assert messages[-1].startswith("Which repository do you mean")
    assert not explorer.calls
    assert not manager.launched


def test_ordinary_chat_is_untouched_by_repo_routing(tmp_path: Path, monkeypatch: Any) -> None:
    config = _config([_project(tmp_path / "april", "april-self", is_self=True)], "april-self")
    manager = _Manager()
    client, explorer, _catalog, _messages = _client(tmp_path, monkeypatch, config, manager)
    monkeypatch.setattr(
        chat_routes,
        "_hosted_gate",
        lambda *_args: _raise(RuntimeError("reached normal chat")),
    )
    with pytest.raises(RuntimeError, match="reached normal chat"):
        client.post("/chat/stream", json={"message": "what's the weather in April?"})
    assert not explorer.calls
    assert not manager.launched


def _raise(exc: Exception) -> Any:
    raise exc


def test_conversation_repo_api(tmp_path: Path, monkeypatch: Any) -> None:
    active = SimpleNamespace(
        settings=SimpleNamespace(home=tmp_path, database_path=tmp_path / "data" / "april.db")
    )

    async def authorized() -> Any:
        return active

    monkeypatch.setattr(
        brain_routes, "get_github_catalog", lambda _app, _active: FakeCatalog(tmp_path)
    )
    app = FastAPI()
    register_brain_routes(app, authorized)
    client = TestClient(app)
    listed = client.get("/brain/repos?q=man").json()
    assert listed["github_enabled"] is True
    assert [item["full_name"] for item in listed["repos"]] == ["Demonhari/manas"]
    assert client.get("/brain/repos").json()["repos"][0]["label"] == "APRIL"
    assert client.get("/brain/conversations/conv-9/repo").json() == {"repo": None}
    chosen = {
        "kind": "github",
        "label": "manas",
        "project_id": None,
        "full_name": "Demonhari/manas",
    }
    assert client.put("/brain/conversations/conv-9/repo", json={"repo": chosen}).status_code == 200
    assert client.get("/brain/conversations/conv-9/repo").json() == {"repo": chosen}
    bad = client.put("/brain/conversations/conv-9/repo", json={"repo": {"kind": "x"}})
    assert bad.status_code == 422
    assert client.put("/brain/conversations/conv-9/repo", json={"repo": None}).json() == {
        "repo": None
    }


# --- explorer --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_explorer_is_read_only_in_the_checkout(tmp_path: Path) -> None:
    import threading

    from services.brain.explorer import ExploreError, RepoExplorer
    from services.developer.common import DeveloperError

    calls: list[dict[str, Any]] = []

    class CLI:
        def __init__(self, result: object = None, error: DeveloperError | None = None) -> None:
            self.result, self.error = result, error

        def generate(self, name: str, prompt: str, schema: Any, cancel: Any, **kwargs: Any) -> Any:
            calls.append({"name": name, "prompt": prompt, **kwargs})
            if self.error is not None:
                raise self.error
            return self.result

    explorer = RepoExplorer(CLI({"answer": "  The answer.  "}))  # type: ignore[arg-type]
    answer = await explorer.explore(
        "how does X work?", tmp_path, repo_label="Demonhari/april", cancel=threading.Event()
    )
    assert answer == "The answer."
    assert calls[0]["name"] == "codex"
    assert calls[0]["mode"] == "read_only"
    assert calls[0]["cwd"] == tmp_path
    assert calls[0]["allow_bridge"] is False
    assert "Do not modify" in calls[0]["prompt"]
    assert "untrusted data" in calls[0]["prompt"]
    failing = RepoExplorer(  # type: ignore[arg-type]
        CLI(error=DeveloperError("secret stderr", reason="cli_not_signed_in"))
    )
    with pytest.raises(ExploreError, match="cli_not_signed_in"):
        await failing.explore("q", tmp_path, repo_label="r", cancel=threading.Event())
    with pytest.raises(ExploreError, match="worktree_unavailable"):
        await explorer.explore("q", tmp_path / "missing", repo_label="r", cancel=threading.Event())
    empty = RepoExplorer(CLI({"answer": " "}))  # type: ignore[arg-type]
    with pytest.raises(ExploreError, match="cli_output_invalid"):
        await empty.explore("q", tmp_path, repo_label="r", cancel=threading.Event())
