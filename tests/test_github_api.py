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
from services.brain.github_catalog import GitHubCatalogError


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
        self.fail_save = False

    def load(self) -> _Config:
        return _Config(self.value)

    def save(self, value: dict[str, Any]) -> int:
        if self.fail_save:
            raise ValueError("test failure")
        self.value = value
        self.saved += 1
        return self.saved


class _Client:
    available = True

    def __init__(self) -> None:
        self.status_value: dict[str, object] = {
            "logged_in": True,
            "login": "hari",
            "host": "github.com",
        }

    def status(self) -> dict[str, object]:
        return dict(self.status_value)

    def readme(self, _repo: str) -> str:
        return "Repository test data"


class _Catalog:
    def __init__(self) -> None:
        self.client = _Client()
        self.config = {"enabled": False, "excluded": []}
        self.status_calls: list[bool] = []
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
        self.checkout_path = Path("/tmp/april")
        self.materialize_error: str | None = None

    def settings(self) -> dict[str, Any]:
        return dict(self.config)

    def cached(self) -> dict[str, Any]:
        return {"repos": self.data, "synced_at": "2026-11-17"}

    def status(self, *, refresh: bool = False) -> dict[str, object]:
        self.status_calls.append(refresh)
        return self.client.status()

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
        if self.materialize_error:
            raise GitHubCatalogError(self.materialize_error)
        return self.checkout_path, "local"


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
    client.get("/github/status")
    refreshed = client.get("/github/status?refresh=1")
    assert refreshed.status_code == 200
    assert catalog.status_calls == [False, False, True]
    catalog.client.status_value = {
        "logged_in": False,
        "login": None,
        "host": "github.com",
        "error": "gh_unreachable",
    }
    unavailable = client.get("/github/status?refresh=1").json()
    assert unavailable["logged_in"] is False
    assert unavailable["error"] == "gh_unreachable"
    catalog.client.status_value = {
        "logged_in": True,
        "login": "hari",
        "host": "github.com",
    }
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


def test_github_materialize_route_registers_and_returns_suggestions(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _app, client, catalog, store = _route_fixture(tmp_path, monkeypatch)
    catalog.config["enabled"] = True
    catalog.checkout_path = tmp_path / "repo"
    monkeypatch.setattr(
        github_routes,
        "validate_project",
        lambda project, **_kwargs: SimpleNamespace(errors=[], project=project),
    )
    monkeypatch.setattr(github_routes, "suggest_tests", lambda path: [["make", "test"]])

    response = client.post("/github/materialize", json={"full_name": "hari/april"})
    assert response.status_code == 200
    result = response.json()
    assert result["existing"] is False
    assert result["project"]["source"] == {"kind": "github", "full_name": "hari/april"}
    assert result["project"]["allow_push"] is False
    assert result["suggested_test_commands"] == [["make", "test"]]
    assert store.value["projects"][-1]["id"] == "gh-hari-april"


def test_github_materialize_route_fixed_error_paths(tmp_path: Path, monkeypatch: Any) -> None:
    _app, client, catalog, store = _route_fixture(tmp_path, monkeypatch)
    catalog.config["enabled"] = True

    catalog.config["enabled"] = False
    assert client.post("/github/materialize", json={"full_name": "hari/april"}).status_code == 409
    catalog.config["enabled"] = True
    catalog.config["excluded"] = ["hari/april"]
    assert client.post("/github/materialize", json={"full_name": "hari/april"}).status_code == 404
    catalog.config["excluded"] = []
    catalog.data.clear()
    assert client.post("/github/materialize", json={"full_name": "missing/repo"}).status_code == 404
    catalog.data.append({"full_name": "hari/april", "name": "april", "archived": False})

    existing = {
        "id": "gh-hari-april",
        "name": "april",
        "repo_path": str(tmp_path / "existing"),
        "source": {"kind": "github", "full_name": "hari/april"},
    }
    store.value["projects"] = [existing]
    monkeypatch.setattr(github_routes, "suggest_tests", lambda _path: [])
    result = client.post("/github/materialize", json={"full_name": "hari/april"}).json()
    assert result["existing"] is True

    store.value["projects"] = [{"id": f"p-{index}"} for index in range(100)]
    assert client.post("/github/materialize", json={"full_name": "hari/april"}).status_code == 409
    store.value["projects"] = []
    catalog.materialize_error = "repo_archived"
    assert client.post("/github/materialize", json={"full_name": "hari/april"}).status_code == 409


def test_catalog_dependency_is_cached_per_profile_home(tmp_path: Path, monkeypatch: Any) -> None:
    instances: list[Any] = []

    class StubCatalog:
        def __init__(self, home: Path, *, project_rows: Any) -> None:
            self.home = home
            self.project_rows = project_rows
            self.started = False
            self.enabled = home == tmp_path
            instances.append(self)

        def settings(self) -> dict[str, bool]:
            return {"enabled": self.enabled}

        def start_sync_loop(self) -> None:
            self.started = True

    monkeypatch.setattr(github_routes, "GitHubCatalog", StubCatalog)
    monkeypatch.setattr(
        brain_routes,
        "_store",
        lambda *_args: SimpleNamespace(load=lambda: SimpleNamespace(projects=[{"id": "p"}])),
    )
    app = FastAPI()
    active = SimpleNamespace(settings=SimpleNamespace(home=tmp_path))
    first = github_routes.get_github_catalog(app, active)
    assert first.started is True
    assert first.project_rows() == [{"id": "p"}]
    assert github_routes.get_github_catalog(app, active) is first
    active.settings.home = tmp_path / "other-profile"
    second = github_routes.get_github_catalog(app, active)
    assert second is not first
    assert second.started is False
    assert len(instances) == 2


def test_github_route_validation_and_fixed_failure_responses(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _app, client, catalog, store = _route_fixture(tmp_path, monkeypatch)
    assert client.put("/github/enabled", json={}).status_code == 422
    catalog.client.available = False
    assert client.put("/github/enabled", json={"enabled": True}).status_code == 409
    catalog.client.available = True
    store.value["workflows"] = None
    assert client.put("/github/enabled", json={"enabled": False}).status_code == 409
    store.value = default_config().as_dict()
    store.fail_save = True
    assert client.put("/github/enabled", json={"enabled": False}).status_code == 409
    store.fail_save = False

    catalog.config["enabled"] = False
    assert client.post("/github/sync").status_code == 200
    assert client.get("/github/repos?q=" + "x" * 201).status_code == 422
    assert client.get("/github/repos").json()["repos"] == []
    assert client.put("/github/excluded", json={"full_names": "invalid"}).status_code == 422
    assert client.post("/github/preview", json={}).status_code == 422


def test_github_sync_failure_and_repo_rows_with_materialized_project(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _app, client, catalog, store = _route_fixture(tmp_path, monkeypatch)
    catalog.config["enabled"] = True
    catalog.data.append({})
    store.value["projects"] = [
        {
            "id": "gh-hari-april",
            "repo_path": str(tmp_path / "checkout"),
            "source": {"kind": "github", "full_name": "hari/april"},
        }
    ]
    response = client.get("/github/repos")
    assert response.status_code == 200
    assert response.json()["repos"][0]["checkout"] == "local"

    def fail_sync() -> dict[str, Any]:
        raise GitHubCatalogError("gh_unreachable")

    catalog.sync = fail_sync  # type: ignore[method-assign]
    assert client.post("/github/sync").status_code == 409
    github_routes._sync_quietly(catalog)


def _route_fixture(
    tmp_path: Path, monkeypatch: Any
) -> tuple[FastAPI, TestClient, _Catalog, _Store]:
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
    return app, TestClient(app), catalog, store
