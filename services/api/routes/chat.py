from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Depends, FastAPI, Header
from fastapi.responses import StreamingResponse

from april_common.credentials import CredentialKey, CredentialStoreError
from april_common.errors import AprilError
from services.api.dependencies import ApiContainer
from services.api.routes.connections import _store
from services.api.schemas import ChatRequest, ChatResponse
from services.brain.request_context import RequestContext
from services.capabilities.navigation import resolve_navigation
from services.tri_triag.paid_ledger import PaidUsageLedger


async def _hosted_gate(
    app: FastAPI,
    active: ApiContainer,
    voice_lane: str | None = None,
) -> str | None:
    if active.settings.runtime.backend != "hosted":
        return None
    # Subscription lanes are independently authenticated by TRI-TRIAG. They do
    # not require API billing consent or API spend caps.
    if voice_lane in {"openai_chatgpt_plan", "codex_cli"}:
        return None
    if os.environ.get("APRIL_PERSONAL_MAC_DESKTOP") == "1":
        preferred = await active.memory.get_scheduler_state("assistant.connection.chat_primary")
        if preferred == "claude_code_cli":
            # Only the explicit owner choice bypasses API billing gates.
            # The provider re-checks live CLI subscription authentication.
            verified = await active.memory.get_scheduler_state(
                "assistant.connection.verified.claude_code_cli"
            )
            return None if verified else "connection_required"
    try:
        if not _store(app, active).exists(CredentialKey.CLAUDE_API_KEY):
            return "connection_required"
    except CredentialStoreError:
        return "connection_required"
    policy = PaidUsageLedger(active.settings.home / "data" / "hosted" / "usage.db").policy()
    if not policy["allowed"]:
        return "paid_consent_required"
    if policy["daily_usd"] <= 0 or policy["monthly_usd"] <= 0:
        return "spend_cap_reached"
    if not await active.memory.get_scheduler_state("assistant.connection.verified.claude_api"):
        return "connection_required"
    return None


def register_chat_routes(
    app: FastAPI,
    authorized: Callable[..., Any],
    *,
    sse_event: Callable[[str, str, dict[str, Any]], str],
) -> None:
    @app.post("/chat")
    async def chat(
        request: ChatRequest,
        active: ApiContainer = Depends(authorized),
        x_request_id: str | None = Header(default=None),
    ) -> ChatResponse:
        request_id = x_request_id or str(uuid.uuid4())
        connection_error = await _hosted_gate(
            app,
            active,
            request.voice_brain if request.origin == "voice" else None,
        )
        if connection_error is not None:
            raise AprilError(
                code=connection_error,
                message="Hosted Claude connection or paid usage permission is unavailable.",
                status_code=409,
            )
        async with active.require_session_manager().interaction(request.conversation_id):
            result = await active.orchestrator.chat(
                request.message,
                conversation_id=request.conversation_id,
                request_id=request_id,
                project_id=request.project_id,
                repo_path=request.repo_path,
                mode=request.mode,
                request_context=RequestContext.from_origin(
                    request.origin,
                    active.settings,
                    request.voice_brain,
                ),
            )
        return ChatResponse(request_id=request_id, result=result)

    @app.post("/chat/stream")
    async def chat_stream(
        request: ChatRequest,
        active: ApiContainer = Depends(authorized),
        x_request_id: str | None = Header(default=None),
    ) -> StreamingResponse:
        request_id = x_request_id or str(uuid.uuid4())
        navigation = resolve_navigation(request.message)
        if navigation is not None:
            # Navigation is model-free UI state selection, not a tool approval.
            async def navigation_events() -> AsyncIterator[str]:
                conversation_id = (
                    request.conversation_id
                    or await active.memory.create_conversation(
                        project_id=request.project_id,
                    )
                )
                if request.conversation_id is not None:
                    await active.memory.ensure_conversation(
                        conversation_id,
                        project_id=request.project_id,
                    )
                await active.memory.add_message(conversation_id, "user", request.message)
                yield sse_event("meta", request_id, {"conversation_id": conversation_id})
                target = navigation.target
                message = "Opened " + target.replace("/", " ").replace("drawer ", "") + "."
                if navigation.project_name is not None:
                    projects = await active.memory.list_projects()
                    found = [
                        project
                        for project in projects
                        if project.name.casefold() == navigation.project_name
                        or project.path.rstrip("/").split("/")[-1].casefold()
                        == navigation.project_name
                    ]
                    if len(found) != 1:
                        message = (
                            "I could not uniquely find that project. "
                            "Open Projects and choose the intended project."
                        )
                        yield sse_event(
                            "action_failed",
                            request_id,
                            {
                                "capability": "projects.switch",
                                "reason": "project_not_found" if not found else "project_ambiguous",
                                "message": message,
                                "recovery": [],
                            },
                        )
                    else:
                        selected = found[0]
                        await active.memory.set_scheduler_state(
                            "assistant_ui.active_project.local-user", selected.id
                        )
                        active.approvals.audit.write(
                            {
                                "event_type": "active_project_changed",
                                "actor": "local-user",
                                "project_id": selected.id,
                            }
                        )
                        message = "Opened project " + selected.name + "."
                        yield sse_event(
                            "action_completed",
                            request_id,
                            {
                                "capability": "projects.switch",
                                "evidence": {"kind": "project", "id": selected.id},
                            },
                        )
                yield sse_event("ui_open", request_id, {"target": target})
                await active.memory.add_message(conversation_id, "assistant", message)
                yield sse_event("final_answer", request_id, {"message": message})
                yield sse_event("done", request_id, {"conversation_id": conversation_id})

            return StreamingResponse(navigation_events(), media_type="text/event-stream")
        connection_error = await _hosted_gate(
            app,
            active,
            request.voice_brain if request.origin == "voice" else None,
        )
        if connection_error is not None:

            async def connection_events() -> AsyncIterator[str]:
                yield sse_event(
                    "error",
                    request_id,
                    {
                        "code": connection_error,
                        "message": (
                            "Hosted Claude connection or paid usage permission is unavailable."
                        ),
                    },
                )

            return StreamingResponse(connection_events(), media_type="text/event-stream")
        interaction = active.require_session_manager().interaction(request.conversation_id)
        await interaction.__aenter__()

        async def events() -> AsyncIterator[str]:
            try:
                async for event_name, payload in active.orchestrator.stream_chat(
                    request.message,
                    conversation_id=request.conversation_id,
                    request_id=request_id,
                    project_id=request.project_id,
                    repo_path=request.repo_path,
                    mode=request.mode,
                    request_context=RequestContext.from_origin(
                        request.origin,
                        active.settings,
                        request.voice_brain,
                    ),
                ):
                    yield sse_event(event_name, request_id, payload)
            finally:
                await interaction.__aexit__(None, None, None)

        return StreamingResponse(events(), media_type="text/event-stream")
