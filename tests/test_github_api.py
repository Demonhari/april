from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routes import brain as brain_routes
from services.api.routes import github as github_routes
from services.api.routes.github import register_github_routes
from services.brain.config import default_config


class _Config:
    def __init__(self, value: dict[str, Any]) -> None:
        self.value = value

    def as_dict(self) -> dict[str, Any]:
        return self.value

    @property
    def projects(self) -> list[dict[str, Any]]:
        return self.value["projects"]


class _Store:
    def __init__(self) -> None:
        self.value = default_config().as_dict()
        self.saved = 0

    def load(self) -> _Config:
        return _Config(self.value)

    def save(self, value: dict[str, Any]) -> int:
        self.value = value
        self.saved += 1
        return self.saved


class _Client:
    available = True

    def status(self) -> dict[str, object]:
        return {"logged_in": True, "login": "hari", "host": "github.com"}

    def readme(self, _repo: str) -> str:
        return "Repository test data"


class _Catalog:
    client = _Client()

    def __init__(self) -> None:
        self.config = {"enabled": False, "excluded": []}
        self.data = [
            {
                "full_name": "hari/april",
                "owner": "hari",
                "name": "april",
                "private": True,
                "fork": False,
                "archived": False,
                "default_branch": "main",
                "pushed_at": "2026-11-17",
                "description": "APRIL",
            }
        ]
        self.sync_state = "idle"

    def settings(self) -> dict[str, Any]:
        return dict(self.config)

    def cached(self) -> dict[str, Any]:
        return {"repos": self.data, "synced_at": "2026-11-17"}

    def configure(self, **values: Any) -> dict[str, Any]:
        self.config.update(values)
        return self.settings()

    def sync(self) -> dict[str, Any]:
        return {"state": "success", "count": len(self.data), "synced_at": "2026-11-17"}

    def rows(self, *, include_hidden: bool = False) -> list[dict[str, Any]]:
        return list(self.data)

    def local_checkouts(self, _names: set[str]) -> dict[str, Path]:
        return {}

    def resolve_repos(self, _text: str) -> list[dict[str, Any]]:
        return self.data

    def materialize_checkout(self, row: dict[str, Any]) -> tuple[Path, str]:
        return Path("/tmp/april"), "local"


def test_github_routes_status_enable_sync_preview_exclusion_and_disable(
    tmp_path: Path, monkeypatch: Any
) -> None:
    active = SimpleNamespace(
        settings=SimpleNamespace(home=tmp_path, database_path=tmp_path / "april.db")
    )

    async def authorized() -> Any:
        return active

    app = FastAPI()
    catalog = _Catalog()
    store = _Store()
    monkeypatch.setattr(github_routes, "get_github_catalog", lambda *_args: catalog)
    monkeypatch.setattr(brain_routes, "_store", lambda *_args: store)
    monkeypatch.setattr(github_routes, "event", lambda *_args, **_kwargs: None)
    register_github_routes(app, authorized)
    client = TestClient(app)

    status = client.get("/github/status")
    assert status.status_code == 200
    assert status.json()["gh_found"] is True
    enabled = client.put("/github/enabled", json={"enabled": True})
    assert enabled.status_code == 200
    workflows = store.value["workflows"]
    assert {row["id"] for row in workflows} >= {"github-repos", "github-repos-voice"}
    client.put("/github/enabled", json={"enabled": True})
    assert sum(row["id"] == "github-repos" for row in store.value["workflows"]) == 1

    assert client.post("/github/sync").json()["count"] == 1
    repos = client.get("/github/repos?q=april").json()["repos"]
    assert repos[0]["full_name"] == "hari/april"
    assert client.put("/github/excluded", json={"full_names": ["hari/april"]}).status_code == 200
    preview = client.post("/github/preview", json={"text": "april repo"})
    assert preview.status_code == 200
    assert "UNTRUSTED REPOSITORY DATA" in preview.json()["preview"]

    store.value["workflows"].append(
        {
            "id": "auto-workflow",
            "enabled": True,
            "nodes": [{"type": "dev.worktree_create", "config": {"project_id": "auto"}}],
        }
    )
    assert client.put("/github/enabled", json={"enabled": False}).status_code == 200
    assert (
        next(row for row in store.value["workflows"] if row["id"] == "github-repos")["enabled"]
        is False
    )
    assert (
        next(row for row in store.value["workflows"] if row["id"] == "auto-workflow")["enabled"]
        is False
    )
