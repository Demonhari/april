"""Networkless tests for the owner-authenticated APRIL Brain API."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.desktop.diagnostics import LiveDiagnostics
from services.api.routes import brain as brain_routes
from services.api.routes.brain import register_brain_routes
from services.brain import projects as project_service
from services.brain.config import BrainConfigStore, default_config
from services.brain.usage import UsageStore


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


def test_projectless_fix_code_is_valid_disabled_preview(tmp_path: Path, monkeypatch: Any) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    rows = client.get("/brain/workflows").json()["workflows"]
    fix_code = next(row for row in rows if row["id"] == "fix-code")
    assert fix_code["enabled"] is False
    assert fix_code["status"] == "preview"
    assert fix_code["preview_reason"] == "add_project"
    assert fix_code["errors"] == []


def test_owner_profile_cannot_use_verify_auto_approval_route(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    client, _events = _client(tmp_path, monkeypatch)
    response = client.post("/brain/runs/example/verify-approve")
    assert response.status_code == 404
    assert response.json()["detail"] == "run_not_found"


def test_worktree_folder_api_validates_and_persists_owner_choice(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    client, _events = _client(tmp_path / "profile", monkeypatch)
    folder = tmp_path / "Caches" / "APRIL-worktrees"
    folder.mkdir(parents=True)
    saved = client.put("/brain/worktree-folder", json={"path": str(folder)})
    assert saved.status_code == 200
    assert saved.json()["path"] == str(folder.resolve())
    assert client.get("/brain/worktree-folder").json()["path"] == str(folder.resolve())
    invalid = client.put(
        "/brain/worktree-folder", json={"path": str(tmp_path / "profile" / "data")}
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"] == "worktree_folder_profile_data"


def test_verify_profile_cannot_change_worktree_folder(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    client, _events = _client(tmp_path / "profile", monkeypatch)
    folder = tmp_path / "outside"
    folder.mkdir()
    response = client.put("/brain/worktree-folder", json={"path": str(folder)})
    assert response.status_code == 403
    assert response.json()["detail"] == "worktree_folder_verify_locked"


def test_verify_auto_approval_requires_verify_profile_and_scratch_project(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    monkeypatch.setenv("APRIL_PROFILE", "verify")

    class FakeManager:
        approved: list[str] = []
        project_id = "scratch"

        def get(self, _run_id: str) -> dict[str, str]:
            return {"project_id": self.project_id}

        def approve(self, run_id: str, *, confirm: bool) -> bool:
            assert confirm is True
            self.approved.append(run_id)
            return True

    manager = FakeManager()
    config = SimpleNamespace(projects=[{"id": "scratch", "is_scratch": True}])
    monkeypatch.setattr(brain_routes, "_store", lambda *_args: SimpleNamespace(load=lambda: config))
    monkeypatch.setattr(brain_routes, "get_brain_run_manager", lambda *_args: manager)
    accepted = client.post("/brain/runs/example/verify-approve")
    assert accepted.status_code == 200
    assert manager.approved == ["example"]

    manager.project_id = "ordinary"
    rejected = client.post("/brain/runs/ordinary/verify-approve")
    assert rejected.status_code == 403
    assert manager.approved == ["example"]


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
    config_after_reset = client.get("/brain").json()["config"]
    assert {key: value for key, value in config_after_reset.items() if key != "version"} == {
        key: value for key, value in default_config().as_dict().items() if key != "version"
    }
    restored = client.post(f"/brain/restore/{saved_version}")
    assert restored.status_code == 200
    assert {
        key: value
        for key, value in client.get("/brain").json()["config"].items()
        if key != "version"
    } == {key: value for key, value in raw.items() if key != "version"}


def test_workflow_crud_validation_and_dryrun_never_calls_provider(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    workflow = {
        "id": "manual-show",
        "name": "Manual",
        "enabled": True,
        "priority": 20,
        "nodes": [
            {"id": "trigger", "type": "trigger.manual", "config": {}, "position": {"x": 0, "y": 0}},
            {
                "id": "show",
                "type": "out.show",
                "config": {"template": "workflow_complete"},
                "position": {"x": 200, "y": 0},
            },
        ],
        "edges": [
            {
                "id": "e",
                "from": {"node": "trigger", "port": "out"},
                "to": {"node": "show", "port": "in"},
            }
        ],
    }
    assert client.post("/brain/workflows", json=workflow).status_code == 200
    assert client.get("/brain/workflows/manual-show").json()["status"] == "valid"
    assert client.post("/brain/workflows/manual-show/validate").json()["valid"] is True
    result = client.post("/brain/dryrun", json={"text": "question", "origin": "text"})
    assert result.status_code == 200
    assert result.json()["workflow_id"] == "text-chat"
    assert result.json()["would_call_models"] is False
    assert client.put("/brain/workflows/manual-show", json=workflow).status_code == 200
    assert client.delete("/brain/workflows/manual-show").status_code == 200


def test_role_change_disables_invalid_voice_workflow(tmp_path: Path, monkeypatch: Any) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    raw = default_config().as_dict()
    raw["roles"]["reviewer"]["provider"] = "openai_chatgpt_plan"
    raw["workflows"].append(
        {
            "id": "review-by-voice",
            "name": "Voice review",
            "enabled": True,
            "priority": 5,
            "nodes": [
                {
                    "id": "voice",
                    "type": "trigger.voice_turn",
                    "config": {},
                    "position": {"x": 0, "y": 0},
                },
                {
                    "id": "review",
                    "type": "ai.ask_role",
                    "config": {
                        "role": "reviewer",
                        "instruction": "Review {{input}}",
                        "output_format": "text",
                    },
                    "position": {"x": 150, "y": 0},
                },
                {
                    "id": "speak",
                    "type": "out.speak",
                    "config": {"template": "answer"},
                    "position": {"x": 300, "y": 0},
                },
            ],
            "edges": [
                {
                    "id": "a",
                    "from": {"node": "voice", "port": "out"},
                    "to": {"node": "review", "port": "in"},
                },
                {
                    "id": "b",
                    "from": {"node": "review", "port": "out"},
                    "to": {"node": "speak", "port": "in"},
                },
            ],
        }
    )
    assert client.put("/brain", json=raw).status_code == 200
    changed = client.get("/brain").json()["config"]
    changed["roles"]["reviewer"]["provider"] = "codex_cli"
    saved = client.put("/brain", json=changed)
    assert saved.status_code == 200
    assert saved.json()["disabled_workflows"] == ["review-by-voice"]
    workflow = client.get("/brain/workflows/review-by-voice").json()
    assert workflow["enabled"] is False and workflow["status"] == "invalid"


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


def test_projects_crud_and_usage_are_owner_private_and_owner_selected(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    repo = tmp_path / "sample"
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(repo)],
        check=True,
        capture_output=True,
    )
    project = {
        "id": "sample", "name": "Sample", "repo_path": str(repo),
        "base_branch": "main", "test_commands": [["make", "typecheck"]],
        "allow_push": False, "max_parallel_runs": 1, "is_self": False,
    }
    added = client.post("/brain/projects", json=project)
    assert added.status_code == 200
    assert client.get("/brain/projects").json()["projects"] == [project]
    duplicate_path = client.post("/brain/projects", json={**project, "id": "sample-copy"})
    assert duplicate_path.status_code == 409
    assert duplicate_path.json() == {"code": "already_a_project", "existing_id": "sample"}
    invalid = client.put("/brain/projects/sample", json={**project, "name": "", "test_commands": "make test"})
    assert invalid.status_code == 422
    assert {row["field"] for row in invalid.json()["errors"]} == {"name", "test_commands"}

    edited = {**project, "name": "Sample repository"}
    assert client.put("/brain/projects/sample", json=edited).status_code == 200
    assert client.get("/brain/projects").json()["projects"][0]["name"] == "Sample repository"
    assert client.delete("/brain/projects/sample").status_code == 200
    assert client.get("/brain/projects").json()["projects"] == []

    usage_path = tmp_path / "data" / "brain" / "usage.json"
    UsageStore(usage_path).record(
        "claude_code_cli", "reviewer", success=True, rate_limited=False, ms=250
    )
    usage = client.get("/brain/usage").json()
    assert usage["reviewer_provider"] == "claude_code_cli"
    assert usage["reviewer_calls"] == 1
    assert usage["providers"]["claude_code_cli"]["avg_ms"] == 250
    assert "APRIL only counts its own calls" in usage["notice"]


def test_self_project_fields_are_editable_but_identity_is_server_owned(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    repo = tmp_path / "april"
    subprocess.run(["/usr/bin/git", "init", "--initial-branch=main", str(repo)], check=True, capture_output=True)
    monkeypatch.setattr(brain_routes, "april_repo_path", lambda: repo)
    monkeypatch.setattr(project_service, "april_repo_path", lambda: repo)
    added = client.post("/brain/projects/april", json={})
    assert added.status_code == 200
    saved = client.get("/brain/projects").json()["projects"][0]
    edited = {**saved, "name": "APRIL Self Project", "base_branch": "work", "test_commands": [["make", "desktop-js"]], "allow_push": False, "is_self": False}
    assert client.put("/brain/projects/april-self", json=edited).status_code == 200
    actual = client.get("/brain/projects").json()["projects"][0]
    assert actual["name"] == "APRIL Self Project"
    assert actual["base_branch"] == "work"
    assert actual["test_commands"] == [["make", "desktop-js"]]
    assert actual["is_self"] is True


def test_invalid_brain_get_returns_repair_status_and_restore_reset_work(
    tmp_path: Path, monkeypatch: Any
) -> None:
    client, _events = _client(tmp_path, monkeypatch)
    store = BrainConfigStore(tmp_path)
    good = store.load().as_dict()
    invalid = json.loads(json.dumps(good))
    invalid["roles"]["everyday"]["provider"] = "codex_cli"
    store.path.write_text(json.dumps(invalid), encoding="utf-8")
    store.path.chmod(0o600)

    response = client.get("/brain")
    assert response.status_code == 200
    repair = response.json()
    assert repair["status"] == "needs_repair"
    assert {
        (error["code"], error["path"]) for error in repair["errors"]
    } == {
        ("provider_not_allowed", "roles.everyday.provider"),
        ("voice_never_cli", "workflows.0"),
    }
    assert repair["last_good_version"] == 1
    assert repair["config"]["roles"]["everyday"]["provider"] == "openai_chatgpt_plan"

    restored = client.post(f"/brain/restore/{repair['last_good_version']}")
    assert restored.status_code == 200
    assert client.get("/brain").json()["status"] == "ok"

    store.path.write_text(json.dumps(invalid), encoding="utf-8")
    store.path.chmod(0o600)
    reset = client.post("/brain/reset", json={})
    assert reset.status_code == 200
    assert client.get("/brain").json()["status"] == "ok"
