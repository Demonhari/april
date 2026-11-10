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


def register_brain_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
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
        return {"version": version}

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
