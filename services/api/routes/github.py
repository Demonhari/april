"""Owner-private GitHub CLI catalog endpoints."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

from fastapi import Body, Depends, FastAPI, HTTPException

from april_common.diagnostics import event
from services.api.dependencies import ApiContainer
from services.brain.github_catalog import GitHubCatalog, GitHubCatalogError
from services.brain.github_cli import GhError
from services.brain.github_context import GitHubContext
from services.brain.graph import github_workflows
from services.brain.projects import suggest_tests, validate_project


def get_github_catalog(app: FastAPI, active: ApiContainer) -> GitHubCatalog:
    catalog = getattr(app.state, "github_catalog", None)
    if catalog is None or getattr(app.state, "github_catalog_home", None) != active.settings.home:

        def project_rows() -> list[Mapping[str, Any]]:
            from services.api.routes.brain import _store

            return cast(list[Mapping[str, Any]], _store(app, active).load().projects)

        catalog = GitHubCatalog(active.settings.home, project_rows=project_rows)
        app.state.github_catalog = catalog
        app.state.github_catalog_home = active.settings.home
        if catalog.settings().get("enabled") is True:
            catalog.start_sync_loop()
    return catalog


def register_github_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    @app.get("/github/status")
    async def github_status(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        catalog = get_github_catalog(app, active)
        try:
            status = await asyncio.to_thread(catalog.client.status)
            code = None
        except GhError as exc:
            status = {"logged_in": False, "login": None, "host": "github.com"}
            code = exc.code
        cached = catalog.cached()
        cached_repos = cached.get("repos", [])
        return {
            "enabled": catalog.settings().get("enabled") is True,
            "gh_found": catalog.client.available,
            "logged_in": status.get("logged_in") is True,
            "login": status.get("login"),
            "repo_count": len(cached_repos) if isinstance(cached_repos, list) else 0,
            "synced_at": cached.get("synced_at"),
            "sync_state": catalog.sync_state,
            **({"error": code} if code else {}),
        }

    @app.put("/github/enabled")
    async def github_enabled(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        if not isinstance(raw, dict) or type(raw.get("enabled")) is not bool:
            raise HTTPException(422, "github_settings_invalid")
        catalog = get_github_catalog(app, active)
        from services.api.routes.brain import _store

        enabled = raw["enabled"]
        if enabled and not catalog.client.available:
            raise HTTPException(409, "gh_missing")
        if enabled:
            try:
                connection = await asyncio.to_thread(catalog.client.status)
            except GhError as exc:
                raise HTTPException(409, exc.code) from None
            if connection.get("logged_in") is not True:
                raise HTTPException(409, "gh_not_logged_in")
        store = _store(app, active)
        config = store.load().as_dict()
        workflows = config.get("workflows")
        if not isinstance(workflows, list):
            raise HTTPException(409, "brain_config_invalid")
        if enabled:
            present = {item.get("id") for item in workflows if isinstance(item, dict)}
            workflows.extend(item for item in github_workflows() if item["id"] not in present)
        else:
            for workflow in workflows:
                if not isinstance(workflow, dict):
                    continue
                if str(workflow.get("id", "")).startswith("github-"):
                    workflow["enabled"] = False
                for node in workflow.get("nodes", []):
                    config_node = node.get("config") if isinstance(node, dict) else None
                    if (
                        isinstance(node, dict)
                        and node.get("type") == "dev.worktree_create"
                        and isinstance(config_node, dict)
                        and config_node.get("project_id") == "auto"
                    ):
                        workflow["enabled"] = False
        catalog.configure(enabled=enabled)
        try:
            version = store.save(config)
        except Exception:
            catalog.configure(enabled=not enabled)
            raise HTTPException(409, "brain_config_invalid") from None
        if enabled:
            threading.Thread(target=_sync_quietly, args=(catalog,), daemon=True).start()
        return {"enabled": enabled, "version": version}

    @app.post("/github/sync")
    async def github_sync(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        catalog = get_github_catalog(app, active)
        if catalog.settings().get("enabled") is not True:
            return {"repos": [], "synced_at": catalog.cached().get("synced_at")}
        started = time.monotonic()
        try:
            result = await asyncio.to_thread(catalog.sync)
        except GitHubCatalogError as exc:
            event("github.sync", state="failed", count=0, ms=_ms(started))
            raise HTTPException(409, exc.code) from None
        result_count = result.get("count", 0)
        event(
            "github.sync",
            state="success",
            count=result_count if type(result_count) is int else 0,
            ms=_ms(started),
        )
        return result

    @app.get("/github/repos")
    async def github_repos(
        q: str = "", active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        if len(q) > 200:
            raise HTTPException(422, "github_query_invalid")
        catalog = get_github_catalog(app, active)
        if catalog.settings().get("enabled") is not True:
            return {"repos": [], "synced_at": catalog.cached().get("synced_at")}
        from services.api.routes.brain import _store

        rows = catalog.rows(include_hidden=True)
        settings = catalog.settings()
        excluded_value = settings.get("excluded")
        excluded = set(excluded_value) if isinstance(excluded_value, list) else set()
        if q.strip():
            folded = q.casefold()
            rows = [
                row
                for row in rows
                if folded in str(row.get("full_name", "")).casefold()
                or folded in str(row.get("name", "")).casefold()
            ]
        brain = _store(app, active).load()
        materialized: dict[str, object] = {}
        project_by_name: dict[str, dict[str, Any]] = {}
        for project in brain.projects:
            source = project.get("source")
            full_name = source.get("full_name") if isinstance(source, dict) else None
            if isinstance(full_name, str):
                materialized[full_name] = project.get("id")
                project_by_name[full_name] = project
        results: list[dict[str, Any]] = []
        local_paths = catalog.local_checkouts(
            {str(row.get("full_name")) for row in rows if isinstance(row.get("full_name"), str)}
        )
        for row in rows:
            full = row.get("full_name")
            if not isinstance(full, str):
                continue
            registered = project_by_name.get(full)
            local = (
                Path(str(registered.get("repo_path")))
                if isinstance(registered, dict)
                else local_paths.get(full.casefold())
            )
            results.append(
                {
                    **row,
                    "excluded": full in excluded,
                    "materialized_project_id": materialized.get(full),
                    "checkout": "local"
                    if local
                    else "managed"
                    if full in materialized
                    else "not_cloned",
                    "suggested_test_commands": suggest_tests(local) if local else [],
                }
            )
        return {"repos": results, "synced_at": catalog.cached().get("synced_at")}

    @app.put("/github/excluded")
    async def github_excluded(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        values = raw.get("full_names") if isinstance(raw, dict) else None
        if (
            not isinstance(values, list)
            or len(values) > 2000
            or not all(isinstance(item, str) for item in values)
        ):
            raise HTTPException(422, "github_settings_invalid")
        try:
            settings = get_github_catalog(app, active).configure(excluded=values)
        except GitHubCatalogError as exc:
            raise HTTPException(422, exc.code) from None
        return {"excluded": settings["excluded"]}

    @app.post("/github/preview")
    async def github_preview(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, str]:
        text = raw.get("text") if isinstance(raw, dict) else None
        if not isinstance(text, str) or len(text) > 2000:
            raise HTTPException(422, "github_preview_invalid")
        catalog = get_github_catalog(app, active)
        result = GitHubContext(catalog)(text, "auto")
        match_count = len(catalog.resolve_repos(text)) if catalog.settings().get("enabled") else 0
        event(
            "github.context",
            state="success"
            if catalog.client.available and catalog.settings().get("enabled")
            else "unavailable",
            kind="catalog" if not match_count else "single" if match_count == 1 else "multiple",
            size_bucket=_size_bucket(len(result)),
        )
        return {"preview": result}

    @app.post("/github/materialize")
    async def github_materialize(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        full_name = raw.get("full_name") if isinstance(raw, dict) else None
        catalog = get_github_catalog(app, active)
        from services.api.routes.brain import _store

        if catalog.settings().get("enabled") is not True:
            raise HTTPException(409, "github_disabled")
        excluded_value = catalog.settings().get("excluded")
        excluded = excluded_value if isinstance(excluded_value, list) else []
        if not isinstance(full_name, str) or full_name in excluded:
            event("github.materialize", state="failed", reason="repo_not_found")
            raise HTTPException(404, "repo_not_found")
        row = next(
            (
                item
                for item in catalog.rows(include_hidden=True)
                if item.get("full_name", "").casefold() == full_name.casefold()
            ),
            None,
        )
        if row is None:
            event("github.materialize", state="failed", reason="repo_not_found")
            raise HTTPException(404, "repo_not_found")
        store = _store(app, active)
        config = store.load().as_dict()
        projects = config.get("projects")
        if not isinstance(projects, list):
            raise HTTPException(409, "brain_config_invalid")
        existing = next(
            (
                item
                for item in projects
                if isinstance(item.get("source"), dict)
                and item["source"].get("full_name", "").casefold() == full_name.casefold()
            ),
            None,
        )
        if existing is not None:
            return {
                "project": existing,
                "suggested_test_commands": suggest_tests(Path(str(existing["repo_path"]))),
                "existing": True,
            }
        if len(projects) >= 100:
            event("github.materialize", state="failed", reason="project_limit_reached")
            raise HTTPException(409, "project_limit_reached")
        try:
            path, _kind = await asyncio.to_thread(catalog.materialize_checkout, row)
        except GitHubCatalogError as exc:
            event("github.materialize", state="failed", reason=exc.code)
            raise HTTPException(409, exc.code) from None
        owner, repo_name = full_name.split("/", 1)
        project = {
            "id": re.sub(r"[^a-z0-9_-]+", "-", f"gh-{owner}-{repo_name}".lower()).strip("-")[:64],
            "name": str(row.get("name") or repo_name)[:100],
            "repo_path": str(path),
            "base_branch": str(row.get("default_branch") or "main")[:128],
            "test_commands": [],
            "allow_push": False,
            "max_parallel_runs": 1,
            "is_self": False,
            "source": {"kind": "github", "full_name": full_name},
        }
        validation = validate_project(
            project,
            data_dir=active.settings.home / "data",
            installed_bundle=Path("/Applications/APRIL.app"),
        )
        if validation.errors or validation.project is None:
            event("github.materialize", state="failed", reason="project_invalid")
            raise HTTPException(422, "project_invalid")
        projects.append(validation.project)
        config["projects"] = projects
        try:
            version = store.save(config)
        except Exception:
            event("github.materialize", state="failed", reason="project_invalid")
            raise HTTPException(409, "project_invalid") from None
        event("github.materialize", state="success", reason="created")
        return {
            "version": version,
            "project": validation.project,
            "suggested_test_commands": suggest_tests(path),
            "existing": False,
        }


def _sync_quietly(catalog: GitHubCatalog) -> None:
    try:
        result = catalog.sync()
        result_count = result.get("count", 0)
        event(
            "github.sync",
            state="success",
            count=result_count if type(result_count) is int else 0,
            ms=0,
        )
    except GitHubCatalogError as exc:
        event("github.sync", state="failed", count=0, reason=exc.code, ms=0)


def _ms(started: float) -> int:
    return max(0, round((time.monotonic() - started) * 1000))


def _size_bucket(size: int) -> str:
    return (
        "0" if size == 0 else "1-1000" if size <= 1000 else "1001-5000" if size <= 5000 else "5001+"
    )
