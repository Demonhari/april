"""Networkless workflow selection and execution tests."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from services.brain.config import default_config
from services.brain.engine import WorkflowRunError, run_workflow
from services.brain.graph import default_workflows
from services.brain.router import route_turn


def _roles() -> dict[str, dict[str, object]]:
    return {name: role.as_dict(name) for name, role in default_config().roles.items()}


def test_router_priority_phrase_rules_origin_and_default_workflows() -> None:
    workflows = deepcopy(default_workflows())
    custom = {
        "id": "custom",
        "name": "Custom",
        "enabled": True,
        "priority": 120,
        "nodes": [
            {
                "id": "p",
                "type": "trigger.phrase",
                "config": {"phrases": ["please review"], "match": "contains", "origin": "text"},
                "position": {"x": 0, "y": 0},
            },
            {
                "id": "s",
                "type": "out.show",
                "config": {"template": "workflow_complete"},
                "position": {"x": 200, "y": 0},
            },
        ],
        "edges": [
            {"id": "e", "from": {"node": "p", "port": "out"}, "to": {"node": "s", "port": "in"}}
        ],
    }
    workflows.append(custom)
    lower_priority = deepcopy(custom)
    lower_priority["id"] = "lower"
    lower_priority["priority"] = 110
    workflows.append(lower_priority)
    assert route_turn(workflows, "please review this", "text", roles=_roles())["id"] == "custom"
    assert (
        route_turn(workflows, "please review this", "voice", roles=_roles())["id"] == "voice-chat"
    )
    assert route_turn(workflows, "What's next?", "text", roles=_roles())["id"] == "text-chat"
    assert route_turn(workflows, "question", "voice", roles=_roles())["id"] == "voice-chat"

    assert (
        route_turn(workflows, "think harder about this", "text", roles=_roles())["id"]
        == "deep-think"
    )
    assert route_turn(workflows, "think harderly", "text", roles=_roles())["id"] == "text-chat"
    assert route_turn(workflows, "fix the failing test", "text", roles=_roles())["id"] == "text-chat"
    fix = next(item for item in workflows if item["id"] == "fix-code")
    fix["enabled"] = True
    assert route_turn(workflows, "fix the failing test", "text", roles=_roles())["id"] == "fix-code"
    assert route_turn(workflows, "fixation", "text", roles=_roles())["id"] == "text-chat"


@pytest.mark.asyncio
async def test_engine_happy_path_and_redacted_events() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    sentinel = "PRIVATE_INPUT_SENTINEL"

    def emit(name: str, **fields: object) -> None:
        events.append((name, fields))

    async def ask(_role: str, _instruction: str, _format: str) -> str:
        return "Answer sentinel is private too"

    answer = await run_workflow(
        default_workflows()[1], sentinel, "text", roles=_roles(), ask_role=ask, emit=emit
    )
    assert answer == "Answer sentinel is private too"
    assert sentinel not in repr(events)
    assert "Answer sentinel" not in repr(events)
    assert events[0][1]["state"] == "started"
    assert any(fields["state"] == "finished" for _, fields in events)


@pytest.mark.asyncio
async def test_engine_revalidates_and_dev_nodes_fail_closed() -> None:
    async def ask(_role: str, _instruction: str, _format: str) -> str:
        return "ok"

    invalid = deepcopy(default_workflows()[0])
    invalid["edges"] = []
    with pytest.raises(WorkflowRunError, match="validation_failed"):
        await run_workflow(invalid, "x", "voice", roles=_roles(), ask_role=ask)
    preview = deepcopy(default_workflows()[-1])
    preview["enabled"] = True
    with pytest.raises(WorkflowRunError, match="not_runnable_until_b4"):
        await run_workflow(
            preview,
            "fix",
            "text",
            roles=_roles(),
            ask_role=ask,
            paid_authorized=True,
        )


@pytest.mark.asyncio
async def test_engine_timeout_and_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.brain.engine as engine

    original = engine.asyncio.wait_for

    async def timeout(_awaitable: object, *, timeout: float) -> str:
        close = getattr(_awaitable, "close", None)
        if callable(close):
            close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(engine.asyncio, "wait_for", timeout)
    with pytest.raises(WorkflowRunError, match="timeout"):
        await engine.run_workflow(
            default_workflows()[1],
            "x",
            "text",
            roles=_roles(),
            ask_role=lambda *_: asyncio.sleep(0),
        )
    monkeypatch.setattr(engine.asyncio, "wait_for", original)
    entered = asyncio.Event()

    async def blocked(_role: str, _instruction: str, _format: str) -> str:
        entered.set()
        await asyncio.Event().wait()
        return "unreachable"

    task = asyncio.create_task(
        engine.run_workflow(default_workflows()[1], "x", "text", roles=_roles(), ask_role=blocked)
    )
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
