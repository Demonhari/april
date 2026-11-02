"""Private APRIL MCP tool registration tests; no public tunnel or credentials."""

from __future__ import annotations

import uuid

import pytest

from services.tri_triag import plugin_server


def test_plugin_refuses_to_start_without_owner_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APRIL_HOSTED_OWNER_TOKEN", raising=False)
    with pytest.raises(plugin_server.AprilPluginError, match="owner token"):
        plugin_server.create_private_mcp()


@pytest.mark.asyncio
async def test_plugin_registers_exactly_four_scoped_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # MCP is an optional runtime extra; base/dev CI does not install it.
    # The dedicated hosted verification workflow does install and test it.
    pytest.importorskip("mcp.server.fastmcp")
    monkeypatch.setenv("APRIL_HOSTED_OWNER_TOKEN", "x" * 48)
    mcp = plugin_server.create_private_mcp()
    tools = await mcp.list_tools()
    assert {tool.name for tool in tools} == {
        "start_task",
        "get_status",
        "get_result",
        "submit_review",
    }


def test_mutations_require_explicit_owner_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APRIL_PLUGIN_ALLOW_TASK_START", raising=False)
    monkeypatch.delenv("APRIL_PLUGIN_ALLOW_REVIEW", raising=False)
    task_id = str(uuid.uuid4())
    with pytest.raises(plugin_server.AprilPluginError, match="disabled"):
        plugin_server.start_task("Build something")
    with pytest.raises(plugin_server.AprilPluginError, match="disabled"):
        plugin_server.submit_review(task_id, "reviewed")
    with pytest.raises(plugin_server.AprilPluginError, match="Invalid task ID"):
        plugin_server.get_result("bad-id")


def test_plugin_only_forwards_explicit_scoped_task_without_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[tuple[str, str, object]] = []

    def fake_call(method: str, path: str, body: object = None) -> dict[str, object]:
        observed.append((method, path, body))
        return {"id": "task-1", "state": "queued"}

    monkeypatch.setattr(plugin_server, "_call", fake_call)
    monkeypatch.setenv("APRIL_PLUGIN_ALLOW_TASK_START", "1")
    result = plugin_server.start_task("Develop an accessible UI", kind="frontend")
    assert result["state"] == "queued"
    assert len(observed) == 1
    assert observed[0][0] == "POST"
    assert observed[0][1] == "/hosted/tasks"
    payload = observed[0][2]
    assert isinstance(payload, dict)
    assert payload["kind"] == "frontend"
    assert payload["developer"] is False
    assert payload["brief"] == "Develop an accessible UI"
