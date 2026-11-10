"""Typed capability discovery and explicitly scoped action invocation.

The catalog is not permission authority. All executable tools go through
ToolExecutionService and April's existing L0-L5 policy. Voice never approves.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer
from services.api.routes.developer import developer_preview_allowed
from services.capabilities.registry import (
    capability_inventory,
    navigation_target,
    public_capabilities,
)

_ALLOWED = frozenset({
    "reminders.create", "reminders.cancel", "projects.switch",
})
_UI_NAV = frozenset({
    "settings.open", "connections.open", "usage.open", "system.status",
    "system.activity", "conversations.open", "projects.open",
    "approvals.open", "reminders.open", "memory.open", "work.open",
})
_ACTIVE_PROJECT_KEY = "assistant_ui.active_project.local-user"


class ActionInvocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capability: str = Field(min_length=1, max_length=100)
    params: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str | None = None
    project_id: str | None = None
    origin: Literal["ui", "text", "voice"] = "ui"


def _due_at(value: object) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 80:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.utcoffset() is None:
            return None
    except (ValueError, OverflowError):
        return None
    return date.isoformat()


def _fail(reason: str, message: str, *, recover: bool = False) -> dict[str, Any]:
    recovery: list[dict[str, object]] = []
    if recover:
        recovery.append({
            "capability": "connections.open",
            "label": "Open connections",
            "params": {},
        })
    return {
        "status": "failed", "reason": reason,
        "message": message, "recovery": recovery,
    }


def hosted_speech_available(app: FastAPI) -> bool:
    """Advertise transcription only when a real hosted STT lane is configured.

    The speech route uses this same Cloudflare client as its optional fallback.
    Probing this constructor does not open a microphone or make AI requests.
    """
    if getattr(app.state, "assistant_speech_provider", None) is not None:
        return True
    try:
        from services.april_runtime.cloudflare_backend import CloudflareClient

        CloudflareClient.configured()
    except Exception:
        # Fail closed for missing credentials, billing restrictions or config.
        return False
    return True


def register_capability_routes(
    app: FastAPI,
    authorized: Callable[..., Any],
) -> None:
    @app.get("/capabilities")
    async def capabilities(request: Request, active: ApiContainer = Depends(authorized)) -> dict[str, Any]:
        return public_capabilities(features={
            "chat_origin": True,
            "conversations": True,
            "active_project": True,
            "work": True, "events": True, "connections": True,
            "usage": True, "hosted_readiness": True,
            "developer_preview": developer_preview_allowed(request, active),
            "speech": {
                "transcribe": hosted_speech_available(app),
                "speak": False,
            },
        })

    @app.post("/actions/invoke")
    async def invoke_action(
        payload: ActionInvocation,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        known = {row["id"]: row for row in capability_inventory()}
        if payload.capability not in known:
            raise HTTPException(404, "unknown_capability")
        capability = payload.capability
        if capability == "approvals.approve" or (
            payload.origin == "voice" and known[capability]["confirmation"] == "exact_approval"
        ):
            raise HTTPException(
                403, "exact_approval_requires_authenticated_button"
            )
        if capability in _UI_NAV:
            return {
                "status": "completed",
                "result": {"target": navigation_target(capability)},
                "evidence": {"kind": "ui_navigation"},
            }
        if capability == "projects.switch":
            project_id = payload.params.get("project_id")
            if project_id is not None:
                if not isinstance(project_id, str) or not 1 <= len(project_id) <= 128:
                    raise HTTPException(400, "invalid_project_id")
                project = await active.memory.get_project(project_id)
                if project is None:
                    raise HTTPException(404, "project_not_found")
            await active.memory.set_scheduler_state(_ACTIVE_PROJECT_KEY, project_id or "")
            active.approvals.audit.write({
                "event_type": "active_project_changed",
                "actor": "local-user",
                "project_id": project_id,
            })
            return {
                "status": "completed",
                "result": {"project_id": project_id},
                "evidence": {"kind": "project", "id": project_id},
            }

        if capability not in _ALLOWED:
            return _fail(
                "backend_missing",
                "This action is available through its legacy screen or awaits backend wiring.",
            )

        tool = "create_reminder" if capability == "reminders.create" else "cancel_reminder"
        if tool == "create_reminder":
            content = payload.params.get("content")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 500:
                return {
                    "status": "needs_input", "param": "content",
                    "question": "What should I remind you about?",
                }
            due_at = _due_at(payload.params.get("due_at"))
            if due_at is None:
                return {
                    "status": "needs_input", "param": "due_at",
                    "question": "When should I remind you? Please choose a date and time.",
                }
            args: dict[str, Any] = {"content": content.strip(), "due_at": due_at}
        else:
            reminder_id = payload.params.get("id") or payload.params.get("reminder_id")
            if not isinstance(reminder_id, str) or not 1 <= len(reminder_id) <= 128:
                return {
                    "status": "needs_input", "param": "reminder_id",
                    "question": "Which reminder should I cancel?",
                }
            args = {"reminder_id": reminder_id}
        context = await active.tool_executor.context(
            request_id=str(uuid.uuid4()), actor="local-user",
            agent_id="general_agent", source="api",
            conversation_id=payload.conversation_id, project_id=payload.project_id,
        )
        outcome = await active.tool_executor.request_or_execute(
            tool=tool, args=args, context=context,
        )
        if outcome.approval is not None:
            return {
                "status": "pending_approval",
                "approval": outcome.approval.model_dump(mode="json"),
            }
        if outcome.result is None or not outcome.result.ok:
            return _fail("tool_failed", "The requested reminder action did not complete.")
        data = outcome.result.model_dump(mode="json")
        return {
            "status": "completed", "result": data.get("data") or {},
            "evidence": {
                "kind": "reminder", "id": data.get("stdout") or args.get("reminder_id"),
            },
        }
