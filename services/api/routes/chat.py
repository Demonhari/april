from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Depends, FastAPI, Header
from fastapi.responses import StreamingResponse

from april_common.errors import AprilError
from services.api.dependencies import ApiContainer
from services.api.routes.brain import (
    SelfProjectError,
    _paid_authorized,
    _store,
    _workflow_preview_reason,
    default_self_test_commands,
    get_brain_run_manager,
    register_april_self_project,
)
from services.api.routes.github import get_github_catalog
from services.api.schemas import ChatRequest, ChatResponse
from services.brain.fix_intent import FixIntent, detect_fix_intent
from services.brain.graph import validate_workflow, workflow_matches
from services.brain.projects import april_repo_path
from services.brain.request_context import RequestContext
from services.brain.router import route_turn
from services.capabilities.navigation import resolve_navigation

FIX_CODE_OFF_REPLY = "Fix code is off. Use Settings → APRIL Brain → Workflows → Set up Fix code."


async def _hosted_gate(
    app: FastAPI,
    active: ApiContainer,
    _legacy_voice_lane: str | None = None,
) -> str | None:
    # Provider authorization is checked against APRIL Brain and the selected
    # lane's consent/cap at the hosted provider boundary. A Claude-only gate
    # here would block ChatGPT and configured fallbacks before routing.
    del app, active, _legacy_voice_lane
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
        brain_store = _store(app, active)
        brain_config = brain_store.load()
        role_rows = {name: role.as_dict(name) for name, role in brain_config.roles.items()}
        if request.origin == "text":
            fix_workflow = next(
                (row for row in brain_config.workflows if row.get("id") == "fix-code"),
                None,
            )
            workflow_nodes = fix_workflow.get("nodes") if fix_workflow is not None else None
            auto_project = bool(
                isinstance(workflow_nodes, list)
                and any(
                    isinstance(node, dict)
                    and node.get("type") == "dev.worktree_create"
                    and isinstance(node.get("config"), dict)
                    and node["config"].get("project_id") == "auto"
                    for node in workflow_nodes
                )
            )
            github_enabled = (
                get_github_catalog(app, active).settings().get("enabled") is True
                if auto_project
                else False
            )
            # Plain-language requests ("there's an issue in april, let april fix
            # april") reach Fix code too, not only messages starting with "fix".
            natural_fix: FixIntent | None = None
            self_registered = False
            if fix_workflow is not None and not workflow_matches(
                fix_workflow, request.message, "text"
            ):
                natural_fix = detect_fix_intent(request.message, brain_config.projects)
            if natural_fix is not None and natural_fix.is_self and natural_fix.project_id is None:
                try:
                    # Asking APRIL to fix itself is the owner's explicit request
                    # to register its own checkout; it is never added silently.
                    registered = register_april_self_project(
                        brain_store,
                        active,
                        test_commands=default_self_test_commands(april_repo_path()),
                        point_fix_code=False,
                    )
                except SelfProjectError:
                    return StreamingResponse(
                        _simple_reply_events(
                            active,
                            request,
                            request_id,
                            sse_event,
                            SELF_PROJECT_MISSING_REPLY,
                            ui_target="settings/brain",
                        ),
                        media_type="text/event-stream",
                    )
                self_registered = registered.get("existing") is not True
                brain_config = brain_store.load()
                fix_workflow = next(
                    (row for row in brain_config.workflows if row.get("id") == "fix-code"),
                    None,
                )
                natural_fix = FixIntent(is_self=True, project_id="april-self")
            if fix_workflow is not None and natural_fix is not None and natural_fix.project_id:
                fix_workflow = _with_fix_project(fix_workflow, natural_fix.project_id)
            if (
                fix_workflow is not None
                and (
                    natural_fix is not None
                    or workflow_matches(fix_workflow, request.message, "text")
                )
                and (
                    fix_workflow.get("enabled") is not True
                    or validate_workflow(
                        fix_workflow,
                        roles=role_rows,
                        paid_authorized=_paid_authorized(active),
                    )
                    or _workflow_preview_reason(
                        fix_workflow,
                        brain_config.projects,
                        github_enabled=github_enabled,
                    )
                )
            ):

                async def disabled_fix_code_events() -> AsyncIterator[str]:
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
                    await active.memory.add_message(
                        conversation_id, "assistant", FIX_CODE_OFF_REPLY
                    )
                    yield sse_event("final_answer", request_id, {"message": FIX_CODE_OFF_REPLY})
                    yield sse_event("done", request_id, {"conversation_id": conversation_id})

                return StreamingResponse(disabled_fix_code_events(), media_type="text/event-stream")
            if natural_fix is None:
                fix_workflow = route_turn(
                    brain_config.workflows,
                    request.message,
                    "text",
                    roles=role_rows,
                    paid_authorized=_paid_authorized(active),
                )
            if fix_workflow is not None and fix_workflow.get("id") == "fix-code":
                manager = get_brain_run_manager(app, active)
                run_id = manager.launch(
                    fix_workflow,
                    request.message,
                    projects=brain_config.projects,
                    roles=role_rows,
                    paid_authorized=_paid_authorized(active),
                )

                async def brain_run_events() -> AsyncIterator[str]:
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
                    previous = None
                    while True:
                        run = manager.get(run_id)
                        if run != previous:
                            yield sse_event("workflow_run", request_id, {"run": run})
                            previous = run
                        state = run.get("state")
                        # Self-healing may resume a failed attempt, so a final-looking
                        # state only ends the stream once the run task has finished.
                        if state in {
                            "committed",
                            "rejected",
                            "failed",
                            "cancelled",
                            "interrupted",
                            "needs_decision",
                        } and not manager.is_active(run_id):
                            run = manager.get(run_id)
                            if run != previous:
                                yield sse_event("workflow_run", request_id, {"run": run})
                            state = run.get("state")
                            break
                        await asyncio.sleep(0.5)
                    branch = run.get("branch")
                    if state == "committed":
                        message = _fix_code_committed_message(run, branch)
                    elif state == "rejected":
                        message = "Fix-code run rejected. The worktree is ready for cleanup."
                    elif state == "cancelled":
                        message = "Fix-code run cancelled."
                    elif state == "interrupted":
                        message = (
                            "Fix-code run was interrupted by an app restart. "
                            "Retry or cancel it from the run card."
                        )
                    else:
                        message = _fix_code_stop_message(run)
                    if self_registered:
                        message = (
                            "I added my own repository as the APRIL project for this fix. "
                            + message
                        )
                    await active.memory.add_message(conversation_id, "assistant", message)
                    yield sse_event("final_answer", request_id, {"message": message})
                    yield sse_event("done", request_id, {"conversation_id": conversation_id})

                return StreamingResponse(brain_run_events(), media_type="text/event-stream")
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


_FIX_CODE_REASON_TEXT = {
    "project_run_active": (
        "another Fix-code run on this project is still open. Finish, reject or cancel it "
        "from its run card first"
    ),
    "cli_not_signed_in": "Codex or Claude Code is not signed in for APRIL",
    "cli_not_found": "the Codex or Claude Code CLI was not found by the APRIL app",
    "cli_cannot_sandbox": "the coding CLI could not enforce its sandbox",
    "cli_timeout": "the coding CLI timed out",
    "cli_failed": "the coding CLI exited with an error",
    "cli_output_invalid": "the coding CLI returned an unreadable answer",
    "rate_limited": "the provider rate-limited the request",
    "timeout": "a step took too long",
    "branch_exists": "an APRIL branch with the same name already exists",
    "worktree_create_failed": "git could not create the worktree",
    "validation_failed": "the Fix code workflow is invalid",
    "project_required": "no project is selected for Fix code",
    "internal_error": "APRIL hit an internal error",
}


_LAND_FAILED_TEXT = {
    "main_moved": "main moved while the run was working",
    "land_push_failed": "git could not push to main",
    "land_fetch_failed": "git could not fetch main",
}


def _fix_code_committed_message(run: dict[str, object], branch: object) -> str:
    """Final reply for a committed run, including auto-land on main."""
    if run.get("landed") is True:
        landed_branch = str(run.get("landed_branch") or "main")
        commit = run.get("landed_commit")
        short = f" ({str(commit)[:7]})" if isinstance(commit, str) and commit else ""
        return (
            f"APRIL fixed itself and landed the change on {landed_branch}{short}. "
            "Run ./update.sh to install it."
        )
    failed = run.get("land_failed")
    if isinstance(failed, str):
        detail = _LAND_FAILED_TEXT.get(failed, "landing on main failed")
        return (
            "Fix-code run committed on "
            + str(branch or "its APRIL branch")
            + f", but it was not landed on main: {detail}. Merge the branch yourself."
        )
    return (
        "Fix-code run committed on "
        + str(branch or "its APRIL branch")
        + ". Review the branch before merging."
    )


def _fix_code_stop_message(run: dict[str, object]) -> str:
    """Plain final reply for a stopped Fix-code run; fixed codes only."""
    stopped = run.get("healing_stopped")
    attempts = run.get("healing_attempt")
    tries = (
        f" after {attempts} self-healing attempt{'s' if attempts != 1 else ''}"
        if type(attempts) is int and attempts > 0
        else ""
    )
    if run.get("state") == "needs_decision":
        if stopped == "no_progress":
            return (
                "Self-healing stopped" + tries + ": the last attempt failed the same way. "
                "The run needs your decision on its card."
            )
        if stopped == "healing_budget_exhausted":
            return (
                "Self-healing used its budget"
                + tries
                + ". The run needs your decision on its card."
            )
        return "Fix-code run needs your decision. Check the run card."
    reason = run.get("reason")
    detail = _FIX_CODE_REASON_TEXT.get(str(reason)) if isinstance(reason, str) else None
    if detail is None:
        return "Fix-code run stopped safely" + tries + ". Check the run card for the failed step."
    return "Fix-code run stopped safely" + tries + ": " + detail + "."


SELF_PROJECT_MISSING_REPLY = (
    "I can't work on my own code yet: my git checkout isn't at ~/Documents/my_git/april. "
    "Clone it there, or add it under APRIL Brain → Projects, then ask me again."
)


def _with_fix_project(workflow: dict[str, Any], project_id: str) -> dict[str, Any]:
    """Copy the Fix code graph with its worktree pointed at ``project_id``."""
    import copy

    selected = copy.deepcopy(workflow)
    nodes = selected.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if isinstance(node, dict) and node.get("type") == "dev.worktree_create":
                node["config"] = {"project_id": project_id}
    return selected


async def _simple_reply_events(
    active: Any,
    request: Any,
    request_id: str,
    sse_event: Callable[[str, str, dict[str, Any]], str],
    message: str,
    *,
    ui_target: str | None = None,
) -> AsyncIterator[str]:
    """Fixed reply for a turn that needs the owner, with an optional UI jump."""
    conversation_id = request.conversation_id or await active.memory.create_conversation(
        project_id=request.project_id,
    )
    if request.conversation_id is not None:
        await active.memory.ensure_conversation(conversation_id, project_id=request.project_id)
    await active.memory.add_message(conversation_id, "user", request.message)
    yield sse_event("meta", request_id, {"conversation_id": conversation_id})
    if ui_target is not None:
        yield sse_event("ui_open", request_id, {"target": ui_target})
    await active.memory.add_message(conversation_id, "assistant", message)
    yield sse_event("final_answer", request_id, {"message": message})
    yield sse_event("done", request_id, {"conversation_id": conversation_id})
