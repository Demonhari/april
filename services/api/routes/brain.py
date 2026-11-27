"""Owner-authenticated APRIL Brain roles configuration endpoints."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from april_common.diagnostics import event
from services.api.dependencies import ApiContainer
from services.api.routes.connections import _lane, _oauth
from services.api.routes.github import get_github_catalog
from services.brain.config import (
    ALLOWED_PROVIDERS,
    LOCKED_RULES,
    BrainConfigError,
    BrainConfigStore,
    permitted_model_slugs,
)
from services.brain.conversation_repos import ConversationRepoStore
from services.brain.github_context import DISABLED_NOTICE, GitHubContext
from services.brain.graph import NODE_PALETTE, GraphValidationError, planned_path, validate_workflow
from services.brain.healing import HealingSettingsError
from services.brain.projects import (
    april_repo_path,
    is_git_repository,
    project_error_dicts,
    validate_project,
)
from services.brain.repo_intent import RepoRef
from services.brain.router import route_turn
from services.brain.runs import BrainRunManager
from services.brain.usage import UsageStore
from services.brain.worktree_folder import (
    WorktreeFolderError,
    WorktreeFolderStore,
    default_worktree_folder,
    validate_worktree_folder,
)
from services.developer.providers import Providers
from services.tri_triag.paid_ledger import PaidUsageLedger


def _paid_authorized(active: ApiContainer) -> bool:
    try:
        policy = PaidUsageLedger(active.settings.home / "data" / "hosted" / "usage.db").policy()
    except Exception:
        return False
    return bool(policy["allowed"] and policy["daily_usd"] > 0 and policy["monthly_usd"] > 0)


def _cached_models(app: FastAPI, active: ApiContainer) -> list[dict[str, str]]:
    try:
        account = _oauth(app, active)
        record = account.read()
        subject = record.get("subject") if record is not None else None
        if isinstance(subject, str) and subject:
            return account.cached_models(subject, now=time.monotonic()) or []
    except Exception:
        return []
    return []


def _store(app: FastAPI, active: ApiContainer) -> BrainConfigStore:
    models = _cached_models(app, active)
    return BrainConfigStore(
        active.settings.home,
        database_path=active.settings.database_path,
        paid_authorized=_paid_authorized(active),
        available_chatgpt_models=(permitted_model_slugs(models) if models else None),
    )


def get_brain_run_manager(app: FastAPI, active: ApiContainer) -> BrainRunManager:
    manager = getattr(app.state, "brain_run_manager", None)
    if manager is None:
        config = _store(app, active).load()
        github_catalog = get_github_catalog(app, active)
        if os.environ.get("APRIL_ENV") == "test":
            worktrees_dir = active.settings.home / "data" / "brain" / "worktrees"
        else:
            folder_store = WorktreeFolderStore(
                active.settings.home,
                verify_profile=os.environ.get("APRIL_PROFILE") == "verify",
            )
            worktrees_dir = folder_store.load()
            if worktrees_dir != default_worktree_folder(
                verify_profile=os.environ.get("APRIL_PROFILE") == "verify"
            ):
                try:
                    worktrees_dir = validate_worktree_folder(
                        str(worktrees_dir),
                        home=active.settings.home,
                        projects=config.projects,
                    )
                except WorktreeFolderError as exc:
                    raise HTTPException(409, exc.reason) from None

        def register_github_project(project: dict[str, Any]) -> dict[str, Any]:
            store = _store(app, active)
            payload = store.load().as_dict()
            rows = payload.get("projects")
            projects = list(rows) if isinstance(rows, list) else []
            same = next(
                (
                    item
                    for item in projects
                    if isinstance(item.get("source"), dict)
                    and item["source"].get("full_name") == project["source"]["full_name"]
                ),
                None,
            )
            if same is not None:
                return same
            if len(projects) >= 100:
                raise ValueError("project_limit_reached")
            validation = validate_project(
                project,
                data_dir=active.settings.home / "data",
                installed_bundle=Path("/Applications/APRIL.app"),
            )
            if validation.errors or validation.project is None:
                raise ValueError("project_invalid")
            projects.append(validation.project)
            payload["projects"] = projects
            errors = store.validate(payload)
            if errors:
                raise ValueError("project_invalid")
            store.save(payload)
            return validation.project

        github_context = GitHubContext(github_catalog)

        def run_github_context(text: str, mode: str = "auto") -> str:
            try:
                result = github_context(text, mode)
                state = "disabled" if result == DISABLED_NOTICE else "success"
                event(
                    "github.context",
                    state=state,
                    kind=mode if mode in {"auto", "catalog"} else "auto",
                    size_bucket=min(24, len(result) // 1000),
                )
                return result
            except Exception:
                event(
                    "github.context",
                    state="failed",
                    kind=mode if mode in {"auto", "catalog"} else "auto",
                    size_bucket=0,
                )
                raise

        manager = BrainRunManager(
            active.settings.home / "data",
            Providers(active.settings.home / "data" / "developer-preview" / "cli"),
            worktrees_dir=worktrees_dir,
            github_context=run_github_context,
            github_catalog=github_catalog,
            project_registrar=register_github_project,
        )
        app.state.brain_run_manager = manager
    return manager


def _workflow_status(workflow: dict[str, object], errors: list[Any]) -> str:
    if errors:
        return "invalid"
    nodes = workflow.get("nodes")
    if isinstance(nodes, list) and any(
        isinstance(node, dict)
        and isinstance(node.get("type"), str)
        and node["type"].startswith("dev.")
        for node in nodes
    ):
        return "preview"
    return "valid"


def _workflow_preview_reason(
    workflow: dict[str, object], projects: list[dict[str, object]], *, github_enabled: bool = False
) -> str | None:
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        return None
    registered = {project.get("id") for project in projects if isinstance(project, dict)}
    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "dev.worktree_create":
            continue
        config = node.get("config")
        project_id = config.get("project_id") if isinstance(config, dict) else None
        if project_id == "auto" and github_enabled:
            continue
        if project_id not in registered:
            return "add_project"
    return None


def get_conversation_repos(app: FastAPI, active: ApiContainer) -> ConversationRepoStore:
    """Per-profile store of the repository each conversation works in."""
    home = active.settings.home
    store = getattr(app.state, "conversation_repos", None)
    if store is None or getattr(app.state, "conversation_repos_home", None) != home:
        store = ConversationRepoStore(home / "data" / "brain" / "conversation_repos.json")
        app.state.conversation_repos = store
        app.state.conversation_repos_home = home
    return store


def list_repo_choices(
    projects: list[dict[str, Any]], catalog_rows: list[dict[str, Any]], query: str = ""
) -> list[dict[str, object]]:
    """APRIL first, then registered projects, then GitHub repositories."""
    needle = query.casefold().strip()
    choices: list[dict[str, object]] = []
    seen: set[str] = set()
    for row in projects:
        if row.get("is_scratch") is True or not isinstance(row.get("id"), str):
            continue
        source = row.get("source")
        full_name = (
            str(source["full_name"])
            if isinstance(source, dict) and isinstance(source.get("full_name"), str)
            else None
        )
        is_self = row.get("is_self") is True
        ref = RepoRef(
            "self" if is_self else "project",
            "APRIL" if is_self else str(row.get("name") or row["id"]),
            str(row["id"]),
            full_name,
        )
        choices.append({**ref.as_dict(), "local": True, "description": "Registered project"})
        if full_name:
            seen.add(full_name.casefold())
    self_listed = any(item["kind"] == "self" for item in choices)
    self_name = april_repo_path().name.casefold()
    for row in catalog_rows:
        full_name = row.get("full_name")
        if not isinstance(full_name, str) or full_name.casefold() in seen:
            continue
        name = str(row.get("name") or full_name.split("/", 1)[-1])
        if name.casefold() == self_name:
            # APRIL's own repository is "APRIL itself", never a stranger repo.
            if not self_listed:
                choices.append(
                    {
                        **RepoRef("self", "APRIL", None, full_name).as_dict(),
                        "local": False,
                        "description": "APRIL itself",
                    }
                )
                self_listed = True
            continue
        choices.append(
            {
                **RepoRef("github", name, None, full_name).as_dict(),
                "local": False,
                "description": str(row.get("description") or "")[:200],
                "pushed_at": row.get("pushed_at"),
            }
        )
    if needle:
        choices = [
            item
            for item in choices
            if needle in str(item.get("label", "")).casefold()
            or needle in str(item.get("full_name") or "").casefold()
        ]
    choices.sort(key=lambda item: (item["kind"] != "self", item["kind"] != "project"))
    return choices[:200]


class SelfProjectError(RuntimeError):
    """The APRIL checkout cannot be registered as the self project."""

    def __init__(self, reason: str, errors: list[dict[str, str]] | None = None) -> None:
        self.reason = reason
        self.errors = errors or []
        super().__init__(reason)


def default_self_test_commands(repo: Path) -> list[list[str]]:
    """Fast checks for an APRIL self-fix: desktop JS plus the Brain suites."""
    commands = [["make", "desktop-js"]]
    python = repo / ".venv" / "bin" / "python"
    if python.is_file():
        commands.append(
            [
                str(python),
                "-m",
                "pytest",
                "-q",
                "tests/test_brain_graph.py",
                "tests/test_web_assets_manifest.py",
                "tests/test_brain_api.py",
            ]
        )
    return commands


def register_april_self_project(
    store: BrainConfigStore,
    active: ApiContainer,
    *,
    test_commands: list[list[str]] | None = None,
    point_fix_code: bool = True,
) -> dict[str, object]:
    """Add the APRIL checkout as the self project and point Fix code at it.

    Called only on an explicit owner request: the Projects button, or a chat
    message in which the owner asks APRIL to fix itself.
    """
    project_path = april_repo_path()
    if not project_path.is_dir() or not is_git_repository(project_path):
        raise SelfProjectError("project_not_git")
    project = {
        "id": "april-self",
        "name": "APRIL",
        "repo_path": str(project_path.resolve()),
        "base_branch": "main",
        "test_commands": list(test_commands or []),
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": True,
    }
    config = store.load().as_dict()
    projects_raw = config.get("projects")
    projects = list(projects_raw) if isinstance(projects_raw, list) else []
    if any(item.get("id") == "april-self" for item in projects):
        return {"version": config["version"], "project": project, "existing": True}
    validation = validate_project(
        project,
        data_dir=active.settings.home / "data",
        installed_bundle=Path("/Applications/APRIL.app"),
    )
    if validation.errors:
        raise SelfProjectError("project_invalid", project_error_dicts(validation))
    assert validation.project is not None
    projects.append(validation.project)
    config["projects"] = projects
    workflows = config["workflows"]
    if isinstance(workflows, list):
        for workflow in workflows:
            if not isinstance(workflow, dict) or workflow.get("id") != "fix-code":
                continue
            nodes = workflow.get("nodes")
            if isinstance(nodes, list):
                for node in nodes:
                    if isinstance(node, dict) and node.get("type") == "dev.worktree_create":
                        current = node.get("config")
                        selected = current.get("project_id") if isinstance(current, dict) else None
                        # From chat, keep an owner-chosen Fix code project; fill an empty one.
                        if point_fix_code or not selected:
                            node["config"] = {"project_id": "april-self"}
    version = store.save(config)
    return {"version": version, "project": validation.project, "existing": False}


def register_brain_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    def current_config(active: ApiContainer) -> tuple[BrainConfigStore, Any]:
        store = _store(app, active)
        return store, store.load()

    @app.get("/brain")
    async def get_brain(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        store = _store(app, active)
        config = store.load()
        providers = sorted({lane for lanes in ALLOWED_PROVIDERS.values() for lane in lanes})
        statuses: dict[str, object] = {}
        for provider in providers:
            statuses[provider] = await _lane(app, active, provider)
        return {
            "config": config.as_dict(),
            "status": config.status,
            "errors": [{"code": error.code, "path": error.field or "$"} for error in config.errors],
            "last_good_version": config.last_good_version,
            "allowed_providers": {role: list(lanes) for role, lanes in ALLOWED_PROVIDERS.items()},
            "connection_status": statuses,
            "chatgpt_models": _cached_models(app, active),
            "locked_rules": list(LOCKED_RULES),
            "notice": store.consume_notice(),
        }

    @app.put("/brain")
    async def put_brain(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        store = _store(app, active)
        disabled: list[str] = []
        if (
            isinstance(raw, dict)
            and isinstance(raw.get("roles"), dict)
            and isinstance(raw.get("workflows"), list)
        ):
            current = store.load().as_dict()
            if raw.get("roles") != current.get("roles"):
                raw = dict(raw)
                workflows = [
                    dict(workflow) if isinstance(workflow, dict) else workflow
                    for workflow in raw["workflows"]
                ]
                raw["workflows"] = workflows
                roles = raw["roles"]
                for workflow in workflows:
                    if not isinstance(workflow, dict) or workflow.get("enabled") is not True:
                        continue
                    graph_errors = validate_workflow(
                        workflow, roles=roles, paid_authorized=_paid_authorized(active)
                    )
                    if graph_errors:
                        workflow["enabled"] = False
                        disabled.append(str(workflow.get("id", ""))[:64])
        errors = store.validate(raw)
        if errors:
            event("brain.save", state="failed", reason=errors[0].code)
            return JSONResponse(
                status_code=422,
                content={"errors": [error.as_dict() for error in errors]},
            )
        try:
            version = store.save(raw)
        except BrainConfigError as exc:
            reason = exc.errors[0].code if exc.errors else "schema_invalid"
            event("brain.save", state="failed", reason=reason)
            return JSONResponse(
                status_code=422,
                content={"errors": [error.as_dict() for error in exc.errors]},
            )
        except OSError as exc:
            del exc
            event("brain.save", state="failed", reason="storage_failed")
            raise HTTPException(500, "brain_storage_failed") from None
        event("brain.save", state="success", version=version)
        return {"version": version, "disabled_workflows": disabled}

    @app.post("/brain/reset")
    async def reset_brain(active: ApiContainer = Depends(authorized)) -> dict[str, int]:
        try:
            version = _store(app, active).reset()
        except OSError as exc:
            del exc
            event("brain.save", state="failed", reason="storage_failed")
            raise HTTPException(500, "brain_storage_failed") from None
        event("brain.save", state="success", version=version)
        return {"version": version}

    @app.get("/brain/history")
    async def brain_history(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        return {"history": _store(app, active).history()}

    @app.post("/brain/restore/{version}")
    async def restore_brain(version: int, active: ApiContainer = Depends(authorized)) -> object:
        try:
            saved_version = _store(app, active).restore(version)
        except FileNotFoundError as exc:
            del exc
            raise HTTPException(404, "brain_version_not_found") from None
        except (ValueError, BrainConfigError) as exc:
            del exc
            raise HTTPException(422, "brain_version_invalid") from None
        except OSError as exc:
            del exc
            event("brain.save", state="failed", reason="storage_failed")
            raise HTTPException(500, "brain_storage_failed") from None
        event("brain.save", state="success", version=saved_version)
        return {"version": saved_version}

    @app.get("/brain/nodes")
    async def brain_nodes(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        del active
        return {"nodes": list(NODE_PALETTE)}

    @app.get("/brain/projects")
    async def list_brain_projects(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        config = _store(app, active).load()
        suggestion_path = april_repo_path()
        suggested = suggestion_path.is_dir() and is_git_repository(suggestion_path)
        return {
            "projects": config.projects,
            "april_repo_available": suggested,
            "april_repo_added": any(project.get("is_self") is True for project in config.projects),
        }

    @app.get("/brain/worktree-folder")
    async def get_worktree_folder(active: ApiContainer = Depends(authorized)) -> dict[str, str]:
        store = WorktreeFolderStore(
            active.settings.home,
            verify_profile=os.environ.get("APRIL_PROFILE") == "verify",
        )
        folder = store.load()
        if os.environ.get("APRIL_ENV") == "test" and not store.path.exists():
            folder = active.settings.home / "data" / "brain" / "worktrees"
        return {"path": str(folder)}

    @app.put("/brain/worktree-folder")
    async def save_worktree_folder(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, str]:
        if os.environ.get("APRIL_PROFILE") == "verify":
            raise HTTPException(403, "worktree_folder_verify_locked")
        if not isinstance(raw, dict):
            raise HTTPException(422, "worktree_folder_invalid")
        try:
            config = _store(app, active).load()
            folder = validate_worktree_folder(
                raw.get("path"), home=active.settings.home, projects=config.projects
            )
            WorktreeFolderStore(active.settings.home).save(folder)
        except WorktreeFolderError as exc:
            raise HTTPException(422, exc.reason) from None
        manager = getattr(app.state, "brain_run_manager", None)
        if manager is not None:
            manager.runner.worktrees_dir = folder
            manager.runner.run_cache_dir = folder.parent / "runs"
        return {"path": str(folder)}

    @app.get("/brain/usage")
    async def brain_usage(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        config = _store(app, active).load()
        summary = UsageStore(active.settings.home / "data" / "brain" / "usage.json").summary()
        provider_rows = summary.get("providers")
        reviewer = (
            provider_rows.get(config.roles["reviewer"].provider, {})
            if isinstance(provider_rows, dict)
            else {}
        )
        return {
            **summary,
            "reviewer_provider": config.roles["reviewer"].provider,
            "reviewer_daily_limit": config.roles["reviewer"].daily_limit or 0,
            "reviewer_calls": reviewer.get("reviewer_calls", 0)
            if isinstance(reviewer, dict)
            else 0,
            "notice": (
                "ChatGPT and Claude plan limits are set by OpenAI/Anthropic; "
                "APRIL only counts its own calls."
            ),
        }

    @app.post("/brain/projects")
    async def add_brain_project(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        store = _store(app, active)
        submitted = dict(raw) if isinstance(raw, dict) else raw
        if isinstance(submitted, dict):
            submitted["is_self"] = False
        validation = validate_project(
            submitted,
            data_dir=active.settings.home / "data",
            installed_bundle=Path("/Applications/APRIL.app"),
            allow_scratch=os.environ.get("APRIL_PROFILE") == "verify",
        )
        if validation.errors:
            return JSONResponse(
                status_code=422, content={"errors": project_error_dicts(validation)}
            )
        assert validation.project is not None
        config = store.load().as_dict()
        projects_raw = config.get("projects")
        projects = list(projects_raw) if isinstance(projects_raw, list) else []
        duplicate = next(
            (
                project
                for project in projects
                if project.get("id") == validation.project["id"]
                or project.get("repo_path") == validation.project["repo_path"]
            ),
            None,
        )
        if duplicate is not None:
            return JSONResponse(
                status_code=409,
                content={
                    "code": "already_a_project",
                    "existing_id": duplicate.get("id"),
                },
            )
        projects.append(validation.project)
        config["projects"] = projects
        errors = store.validate(config)
        if errors:
            return JSONResponse(
                status_code=422, content={"errors": [error.as_dict() for error in errors]}
            )
        version = store.save(config)
        return {"version": version, "project": validation.project}

    @app.post("/brain/projects/april")
    async def add_april_project(active: ApiContainer = Depends(authorized)) -> object:
        try:
            result = register_april_self_project(_store(app, active), active)
        except SelfProjectError as exc:
            if exc.errors:
                return JSONResponse(status_code=422, content={"errors": exc.errors})
            raise HTTPException(404, exc.reason) from None
        return result

    @app.put("/brain/projects/{project_id}")
    async def update_brain_project(
        project_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        if not isinstance(raw, dict) or raw.get("id") != project_id:
            raise HTTPException(422, "project_invalid")
        store = _store(app, active)
        config = store.load().as_dict()
        projects_raw = config.get("projects")
        projects = list(projects_raw) if isinstance(projects_raw, list) else []
        current = next((item for item in projects if item.get("id") == project_id), None)
        if current is None:
            raise HTTPException(404, "project_not_found")
        normalized = dict(raw)
        # Project identity is server-owned. Self-projects can edit their other
        # fields, but callers cannot change or forge the is_self flag.
        normalized["is_self"] = current.get("is_self") is True
        validation = validate_project(
            normalized,
            data_dir=active.settings.home / "data",
            installed_bundle=Path("/Applications/APRIL.app"),
            allow_scratch=os.environ.get("APRIL_PROFILE") == "verify",
        )
        if validation.errors:
            return JSONResponse(
                status_code=422, content={"errors": project_error_dicts(validation)}
            )
        assert validation.project is not None
        duplicate = next(
            (
                item
                for item in projects
                if item.get("id") != project_id
                and item.get("repo_path") == validation.project["repo_path"]
            ),
            None,
        )
        if duplicate is not None:
            return JSONResponse(
                status_code=409,
                content={"code": "already_a_project", "existing_id": duplicate.get("id")},
            )
        config["projects"] = [
            validation.project if item.get("id") == project_id else item for item in projects
        ]
        return {"version": store.save(config)}

    @app.delete("/brain/projects/{project_id}")
    async def delete_brain_project(
        project_id: str, active: ApiContainer = Depends(authorized)
    ) -> object:
        store = _store(app, active)
        config = store.load().as_dict()
        projects_raw = config.get("projects")
        projects = list(projects_raw) if isinstance(projects_raw, list) else []
        if not any(item.get("id") == project_id for item in projects):
            raise HTTPException(404, "project_not_found")
        workflows = config.get("workflows")
        referenced = [
            workflow.get("id")
            for workflow in (workflows if isinstance(workflows, list) else [])
            if isinstance(workflow, dict)
            and workflow.get("enabled") is True
            and any(
                isinstance(node, dict)
                and node.get("type") == "dev.worktree_create"
                and isinstance(node.get("config"), dict)
                and node["config"].get("project_id") == project_id
                for node in workflow.get("nodes", [])
            )
        ]
        if referenced:
            return JSONResponse(
                status_code=409,
                content={"code": "project_in_use", "workflow_ids": referenced},
            )
        config["projects"] = [item for item in projects if item.get("id") != project_id]
        return {"version": store.save(config)}

    @app.get("/brain/repos")
    async def list_brain_repos(
        q: str = "", active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        config = _store(app, active).load()
        catalog = get_github_catalog(app, active)
        github_on = catalog.settings().get("enabled") is True
        return {
            "github_enabled": github_on,
            "repos": list_repo_choices(
                config.projects, catalog.rows() if github_on else [], q[:100]
            ),
        }

    @app.get("/brain/conversations/{conversation_id}/repo")
    async def get_conversation_repo(
        conversation_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        repo = get_conversation_repos(app, active).get(conversation_id)
        return {"repo": repo.as_dict() if repo else None}

    @app.put("/brain/conversations/{conversation_id}/repo")
    async def put_conversation_repo(
        conversation_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        value = raw.get("repo") if isinstance(raw, dict) else None
        repo = RepoRef.from_dict(value) if value is not None else None
        if value is not None and repo is None:
            raise HTTPException(422, "repo_invalid")
        get_conversation_repos(app, active).set(conversation_id, repo)
        return {"repo": repo.as_dict() if repo else None}

    @app.get("/brain/healing")
    async def get_brain_healing(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        manager = get_brain_run_manager(app, active)
        return {"settings": manager.healing_store.load().as_dict()}

    @app.put("/brain/healing")
    async def put_brain_healing(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        manager = get_brain_run_manager(app, active)
        try:
            saved = manager.healing_store.save(raw)
        except HealingSettingsError as exc:
            raise HTTPException(422, exc.reason) from None
        event("brain.save", state="success")
        return {"settings": saved.as_dict()}

    @app.get("/brain/runs")
    async def list_brain_runs(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        return {"runs": get_brain_run_manager(app, active).list()}

    @app.get("/brain/runs/{run_id}")
    async def get_brain_run(
        run_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        try:
            return get_brain_run_manager(app, active).get(run_id, include_diff=True)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None

    @app.post("/brain/runs/{run_id}/approve")
    async def approve_brain_run(
        run_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        confirm = isinstance(raw, dict) and raw.get("confirm") is True
        manager = get_brain_run_manager(app, active)
        try:
            approved = manager.approve(run_id, confirm=confirm)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        if not approved:
            raise HTTPException(409, "run_not_awaiting_approval")
        return {"approved": True}

    @app.post("/brain/runs/{run_id}/approve-despite-failures")
    async def approve_despite_failures(
        run_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        confirm = isinstance(raw, dict) and raw.get("confirm") is True
        store = _store(app, active)
        config = store.load()
        manager = get_brain_run_manager(app, active)
        try:
            run = manager.runner.get_run(run_id)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        workflow = next(
            (item for item in config.workflows if item.get("id") == run.get("workflow_id")),
            None,
        )
        if workflow is None:
            raise HTTPException(409, "workflow_unavailable")
        roles = {name: role.as_dict(name) for name, role in config.roles.items()}
        if not manager.approve_despite_failures(
            run_id,
            confirm=confirm,
            workflow=workflow,
            projects=config.projects,
            roles=roles,
            paid_authorized=_paid_authorized(active),
        ):
            raise HTTPException(409, "run_not_awaiting_decision")
        return {"approved": True}

    @app.post("/brain/runs/{run_id}/verify-approve")
    async def verify_approve_brain_run(
        run_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        if os.environ.get("APRIL_PROFILE") != "verify":
            raise HTTPException(404, "run_not_found")
        config = _store(app, active).load()
        manager = get_brain_run_manager(app, active)
        try:
            run = manager.get(run_id)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        project_id = run.get("project_id")
        scratch = next(
            (
                project
                for project in config.projects
                if project.get("id") == project_id and project.get("is_scratch") is True
            ),
            None,
        )
        if scratch is None:
            raise HTTPException(403, "verify_scratch_required")
        if not manager.approve(run_id, confirm=True):
            raise HTTPException(409, "run_not_awaiting_approval")
        return {"approved": True}

    @app.post("/brain/runs/{run_id}/reject")
    async def reject_brain_run(
        run_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        config = _store(app, active).load()
        manager = get_brain_run_manager(app, active)
        try:
            rejected = manager.reject(run_id, config.projects)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        if not rejected:
            raise HTTPException(409, "run_not_awaiting_approval")
        return {"rejected": True}

    @app.post("/brain/runs/{run_id}/review-choice")
    async def choose_brain_run_review(
        run_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        choice = raw.get("choice") if isinstance(raw, dict) else None
        if not isinstance(choice, str) or choice not in {"skip_review", "wait", "use_fallback"}:
            raise HTTPException(422, "review_choice_invalid")
        manager = get_brain_run_manager(app, active)
        try:
            accepted = manager.choose_review(run_id, choice)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        if not accepted:
            raise HTTPException(409, "review_choice_unavailable")
        return {"accepted": True}

    @app.post("/brain/runs/{run_id}/cancel")
    async def cancel_brain_run(
        run_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        manager = get_brain_run_manager(app, active)
        cancelled = manager.cancel(run_id)
        if not cancelled:
            raise HTTPException(409, "run_not_active")
        return {"cancelled": True}

    @app.post("/brain/runs/{run_id}/retry")
    async def retry_brain_run(
        run_id: str,
        raw: object = Body(default={}),
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, bool]:
        notes = raw.get("notes") if isinstance(raw, dict) else None
        if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
            raise HTTPException(422, "retry_notes_invalid")
        store = _store(app, active)
        config = store.load()
        manager = get_brain_run_manager(app, active)
        try:
            old_run = manager.runner.get_run(run_id)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        workflow_id = old_run.get("workflow_id")
        workflow = next((row for row in config.workflows if row.get("id") == workflow_id), None)
        if workflow is None:
            raise HTTPException(409, "workflow_unavailable")
        roles = {name: role.as_dict(name) for name, role in config.roles.items()}
        if validate_workflow(workflow, roles=roles, paid_authorized=_paid_authorized(active)):
            raise HTTPException(409, "workflow_invalid")
        retried = manager.retry(
            run_id,
            workflow,
            projects=config.projects,
            roles=roles,
            paid_authorized=_paid_authorized(active),
            notes=notes,
        )
        if not retried:
            raise HTTPException(409, "run_not_retryable")
        return {"retried": True}

    @app.post("/brain/runs/{run_id}/cleanup")
    async def cleanup_brain_run(
        run_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, bool]:
        config = _store(app, active).load()
        try:
            cleaned = get_brain_run_manager(app, active).cleanup(run_id, config.projects)
        except Exception as exc:
            del exc
            raise HTTPException(404, "run_not_found") from None
        if not cleaned:
            raise HTTPException(409, "run_cleanup_unavailable")
        return {"cleaned": True}

    @app.get("/brain/workflows")
    async def list_workflows(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        _, config = current_config(active)
        github_enabled = get_github_catalog(app, active).settings().get("enabled") is True
        rows = []
        role_rows = {name: role.as_dict(name) for name, role in config.roles.items()}
        for workflow in config.workflows:
            errors = validate_workflow(
                workflow, roles=role_rows, paid_authorized=_paid_authorized(active)
            )
            if not github_enabled and (
                str(workflow.get("id", "")).startswith("github-")
                or any(
                    isinstance(node, dict)
                    and node.get("type") == "dev.worktree_create"
                    and isinstance(node.get("config"), dict)
                    and node["config"].get("project_id") == "auto"
                    for node in workflow.get("nodes", [])
                )
            ):
                errors.append(GraphValidationError("github_connection_required"))
            rows.append(
                {
                    **workflow,
                    "status": _workflow_status(workflow, errors),
                    "preview_reason": _workflow_preview_reason(
                        workflow, config.projects, github_enabled=github_enabled
                    ),
                    "errors": [error.as_dict() for error in errors],
                }
            )
        return {"workflows": rows}

    @app.post("/brain/workflows")
    async def create_workflow(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        store, config = current_config(active)
        if not isinstance(raw, dict):
            raise HTTPException(422, "workflow_invalid")
        workflows = [*config.workflows, raw]
        payload = config.as_dict()
        payload["workflows"] = workflows
        errors = store.validate(payload)
        if errors:
            return JSONResponse(
                status_code=422, content={"errors": [error.as_dict() for error in errors]}
            )
        return {"version": store.save(payload)}

    @app.get("/brain/workflows/{workflow_id}")
    async def get_workflow(
        workflow_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        _, config = current_config(active)
        workflow = next((row for row in config.workflows if row.get("id") == workflow_id), None)
        if workflow is None:
            raise HTTPException(404, "workflow_not_found")
        role_rows = {name: role.as_dict(name) for name, role in config.roles.items()}
        errors = validate_workflow(
            workflow, roles=role_rows, paid_authorized=_paid_authorized(active)
        )
        github_enabled = get_github_catalog(app, active).settings().get("enabled") is True
        if not github_enabled and (
            str(workflow_id).startswith("github-")
            or any(
                isinstance(node, dict)
                and node.get("type") == "dev.worktree_create"
                and isinstance(node.get("config"), dict)
                and node["config"].get("project_id") == "auto"
                for node in workflow.get("nodes", [])
            )
        ):
            errors.append(GraphValidationError("github_connection_required"))
        return {
            **workflow,
            "status": _workflow_status(workflow, errors),
            "preview_reason": _workflow_preview_reason(
                workflow, config.projects, github_enabled=github_enabled
            ),
            "errors": [error.as_dict() for error in errors],
        }

    @app.put("/brain/workflows/{workflow_id}")
    async def update_workflow(
        workflow_id: str, raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        store, config = current_config(active)
        if not isinstance(raw, dict) or raw.get("id") != workflow_id:
            raise HTTPException(422, "workflow_invalid")
        workflows = [raw if row.get("id") == workflow_id else row for row in config.workflows]
        if all(row.get("id") != workflow_id for row in config.workflows):
            raise HTTPException(404, "workflow_not_found")
        payload = config.as_dict()
        payload["workflows"] = workflows
        errors = store.validate(payload)
        if errors:
            return JSONResponse(
                status_code=422, content={"errors": [error.as_dict() for error in errors]}
            )
        return {"version": store.save(payload)}

    @app.delete("/brain/workflows/{workflow_id}")
    async def delete_workflow(
        workflow_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, int]:
        store, config = current_config(active)
        workflows = [row for row in config.workflows if row.get("id") != workflow_id]
        if len(workflows) == len(config.workflows):
            raise HTTPException(404, "workflow_not_found")
        payload = config.as_dict()
        payload["workflows"] = workflows
        return {"version": store.save(payload)}

    @app.post("/brain/workflows/{workflow_id}/validate")
    async def validate_one_workflow(
        workflow_id: str, active: ApiContainer = Depends(authorized)
    ) -> dict[str, object]:
        _, config = current_config(active)
        workflow = next((row for row in config.workflows if row.get("id") == workflow_id), None)
        if workflow is None:
            raise HTTPException(404, "workflow_not_found")
        role_rows = {name: role.as_dict(name) for name, role in config.roles.items()}
        errors = validate_workflow(
            workflow, roles=role_rows, paid_authorized=_paid_authorized(active)
        )
        return {"valid": not errors, "errors": [error.as_dict() for error in errors]}

    @app.post("/brain/dryrun")
    async def dry_run(
        raw: object = Body(...), active: ApiContainer = Depends(authorized)
    ) -> object:
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("text"), str)
            or raw.get("origin") not in {"voice", "text"}
        ):
            raise HTTPException(422, "dryrun_invalid")
        _, config = current_config(active)
        role_rows = {name: role.as_dict(name) for name, role in config.roles.items()}
        workflow = route_turn(
            config.workflows,
            raw["text"],
            raw["origin"],
            roles=role_rows,
            paid_authorized=_paid_authorized(active),
        )
        if workflow is None:
            origin_id = "voice-chat" if raw["origin"] == "voice" else "text-chat"
            workflow = next((row for row in config.workflows if row.get("id") == origin_id), None)
        if workflow is None:
            return JSONResponse(status_code=409, content={"error": "default_workflow_missing"})
        roles_resolved: dict[str, object] = {}
        nodes = workflow.get("nodes", [])
        for node in nodes if isinstance(nodes, list) else []:
            if isinstance(node, dict) and node.get("type") == "ai.ask_role":
                node_config = node.get("config")
                role_name = node_config.get("role") if isinstance(node_config, dict) else None
                if isinstance(role_name, str):
                    role = config.roles.get(role_name)
                    if role:
                        roles_resolved[role_name] = {
                            "provider": role.provider,
                            "model": role.model,
                        }
        errors = validate_workflow(
            workflow, roles=role_rows, paid_authorized=_paid_authorized(active)
        )
        return {
            "workflow_id": workflow["id"],
            "path": planned_path(workflow),
            "resolved_roles": roles_resolved,
            "validation": [error.as_dict() for error in errors],
            "would_call_models": False,
        }
