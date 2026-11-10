"""Local-only, opt-in API for approval-gated development *proposals*.

Not reachable through APRIL's cloud controller or connected-device protocol.
This endpoint does not run generated code or allow model-initiated approvals.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from services.api.dependencies import ApiContainer
from services.developer.common import DeveloperError
from services.developer.review import review_file, review_summary
from services.developer.workflow import Workflow, public_task


class DevelopmentRequest(BaseModel):
    repo: str = Field(min_length=1, max_length=4096)
    brief: str = Field(min_length=10, max_length=12000)
    frontend: str = Field(default="frontend", min_length=1, max_length=512)
    backend: str = Field(default="backend", min_length=1, max_length=512)


class ApprovalRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    digest: str = Field(min_length=64, max_length=64)


class CancelRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64)


class ReviewDecisionRequest(BaseModel):
    decision: Literal["reviewed", "needs_changes", "rejected"]
    notes: str = Field(default="", max_length=3000)


def developer_preview_allowed(request: Request, active: ApiContainer) -> bool:
    """Mirror the existing developer-route boundary for safe capability discovery."""
    if (
        os.environ.get("APRIL_DEVELOPER_ENABLED") != "1"
        or active.settings.environment != "development"
        or active.settings.api.host not in {"127.0.0.1", "::1"}
        or active.settings.api.cors_enabled
        or os.environ.get("APRIL_CLOUD_CONFIG")
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or request.url.hostname not in {"127.0.0.1", "::1"}
    ):
        return False
    origin = request.headers.get("origin")
    if origin is not None and origin != str(request.base_url).rstrip("/"):
        return False
    return True


def _require_local(request: Request, active: ApiContainer) -> None:
    """A bearer token alone must never make this a remote code-execution tool."""
    if not developer_preview_allowed(request, active):
        raise HTTPException(status_code=403, detail="Local developer preview is disabled.")


def register_developer_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    app.state.developer_workflow = None

    def current(request: Request, active: ApiContainer) -> Workflow:
        _require_local(request, active)
        workflow: Workflow | None = app.state.developer_workflow
        if workflow is None:
            root = active.settings.resolve_path(Path("data/developer-preview"))
            workflow = Workflow(root)
            app.state.developer_workflow = workflow
        return workflow

    @app.get("/developer/status")
    async def developer_status(
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        return {
            "enabled": True,
            "mode": "proposal-only",
            "original_repository_writes": False,
            "automated_tests": False,
            "git_push": False,
            "deployment": False,
            "pending": len(flow.store.list()),
        }

    @app.post("/developer/providers")
    async def developer_providers(
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        return {
            name: await asyncio.to_thread(flow.providers.status, name)
            for name in ("claude", "codex")
        }

    @app.get("/developer/tasks")
    async def developer_tasks(
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        return {"tasks": [public_task(task) for task in flow.store.list()]}

    @app.get("/developer/tasks/{task_id}")
    async def developer_task(
        task_id: str,
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        try:
            return flow.store.get(task_id)
        except DeveloperError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/developer/tasks/{task_id}/review")
    async def developer_review(
        task_id: str,
        request: Request,
        file_path: str | None = Query(default=None, alias="file"),
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        """Read-only owner review; no code execution, approval, or source mutation."""
        flow = current(request, active)
        try:
            task = await asyncio.to_thread(flow.store.get, task_id)
            if file_path is not None:
                return await asyncio.to_thread(review_file, task, flow.home, file_path)
            report = await asyncio.to_thread(review_summary, task, flow.home)
            report["decision"] = await asyncio.to_thread(flow.store.get_review_decision, task_id)
            return report
        except DeveloperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/developer/tasks/{task_id}/review-feedback")
    async def developer_review_feedback(
        task_id: str,
        payload: ReviewDecisionRequest,
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        """Persist an owner's review note, without authorising code execution."""
        flow = current(request, active)
        try:
            return await asyncio.to_thread(
                flow.store.record_review_decision, task_id, payload.decision, payload.notes
            )
        except DeveloperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/developer/tasks")
    async def developer_create(
        payload: DevelopmentRequest,
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        try:
            return await asyncio.to_thread(
                flow.request,
                payload.repo,
                payload.brief,
                payload.frontend,
                payload.backend,
            )
        except DeveloperError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/developer/approve")
    async def developer_approve(
        payload: ApprovalRequest,
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        flow = current(request, active)
        try:
            return flow.approve(payload.id, payload.digest)
        except DeveloperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/developer/cancel")
    async def developer_cancel(
        payload: CancelRequest,
        request: Request,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, str]:
        flow = current(request, active)
        try:
            flow.cancel(payload.id)
        except DeveloperError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "cancellation_requested"}
