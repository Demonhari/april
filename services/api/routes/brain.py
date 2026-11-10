"""Owner-authenticated APRIL Brain roles configuration endpoints."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from apps.desktop.diagnostics import event
from services.api.dependencies import ApiContainer
from services.api.routes.connections import _lane, _oauth
from services.brain.config import (
    ALLOWED_PROVIDERS,
    LOCKED_RULES,
    BrainConfigError,
    BrainConfigStore,
    permitted_model_slugs,
)
from services.brain.graph import NODE_PALETTE, planned_path, validate_workflow
from services.brain.router import route_turn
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

    @app.get("/brain/workflows")
    async def list_workflows(active: ApiContainer = Depends(authorized)) -> dict[str, object]:
        _, config = current_config(active)
        rows = []
        role_rows = {name: role.as_dict(name) for name, role in config.roles.items()}
        for workflow in config.workflows:
            errors = validate_workflow(
                workflow, roles=role_rows, paid_authorized=_paid_authorized(active)
            )
            rows.append(
                {
                    **workflow,
                    "status": _workflow_status(workflow, errors),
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
        return {
            **workflow,
            "status": _workflow_status(workflow, errors),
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
