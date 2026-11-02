"""Private APRIL MCP tools for ChatGPT Work / an authenticated secure tunnel.

This server is intentionally bound to 127.0.0.1 and MUST NOT be published
directly on the public internet. Public publishing needs OAuth 2.1 or verified
mTLS and a separate security review. No ChatGPT browser scraping is involved.

Install the optional `mcp` package, start the local hosted API first, then
run `python -m services.tri_triag.plugin_server`. The MCP Inspector can verify
tool discovery and calls before an owner connects a private ChatGPT plugin.
"""

from __future__ import annotations

import os
from typing import Any

import httpx


class AprilPluginError(RuntimeError):
    pass


def _backend() -> tuple[str, str]:
    token = os.environ.get("APRIL_HOSTED_OWNER_TOKEN", "")
    if len(token) < 32:
        raise AprilPluginError("APRIL owner token is missing.")
    port = int(os.environ.get("APRIL_HOSTED_PORT", "8792"))
    if not 1024 <= port <= 65535:
        raise AprilPluginError("Invalid APRIL hosted port.")
    return f"http://127.0.0.1:{port}", token


def _call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    base, token = _backend()
    if method not in {"GET", "POST"} or not path.startswith("/hosted/"):
        raise AprilPluginError("Invalid APRIL plugin operation.")
    with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client:
        try:
            response = client.request(
                method,
                base + path,
                headers={"Authorization": "Bearer " + token},
                json=body,
            )
        except httpx.HTTPError as exc:
            raise AprilPluginError("Local APRIL Core is unavailable.") from exc
        if response.status_code >= 400:
            raise AprilPluginError(
                "APRIL refused this request (HTTP " + str(response.status_code) + ")."
            )
        if len(response.content) > 220000:
            raise AprilPluginError("APRIL plugin response exceeded the limit.")
        result = response.json()
        if not isinstance(result, dict):
            raise AprilPluginError("APRIL returned an unexpected response.")
        return result


def start_task(brief: str, kind: str = "chat", ask_second_opinion: bool = False) -> dict[str, Any]:
    """Submit an explicitly requested APRIL task (no shell or code modification)."""
    if os.environ.get("APRIL_PLUGIN_ALLOW_TASK_START") != "1":
        raise AprilPluginError("Task creation from ChatGPT is disabled by the owner.")
    if kind not in {"chat", "research", "frontend", "backend", "fullstack"}:
        raise AprilPluginError("Unsupported task type.")
    if not isinstance(brief, str) or not 1 <= len(brief) <= 12000:
        raise AprilPluginError("Task brief exceeds the limit.")
    return _call(
        "POST",
        "/hosted/tasks",
        {
            "kind": kind,
            "brief": brief,
            "developer": False,
            "ask_second_opinion": ask_second_opinion,
            "use_free_helper": os.getenv("APRIL_PLUGIN_FREE_HELPER") == "1",
        },
    )


def get_status(task_id: str) -> dict[str, Any]:
    """Read the current state and recorded evidence of a specific APRIL task."""
    import uuid

    try:
        uuid.UUID(task_id)
    except (ValueError, TypeError) as exc:
        raise AprilPluginError("Invalid task ID.") from exc
    task = _call("GET", "/hosted/tasks/" + task_id)
    return {
        "id": task["id"],
        "kind": task["kind"],
        "state": task["state"],
        "error": task.get("error"),
        "trace": task.get("trace", []),
    }


def get_result(task_id: str) -> dict[str, Any]:
    """Read the generated response; nothing is represented as executed code."""
    import uuid

    try:
        uuid.UUID(task_id)
    except (ValueError, TypeError) as exc:
        raise AprilPluginError("Invalid task ID.") from exc
    task = _call("GET", "/hosted/tasks/" + task_id)
    return {
        "id": task["id"],
        "state": task["state"],
        "output": task.get("output"),
        "error": task.get("error"),
    }


def submit_review(task_id: str, decision: str, notes: str = "") -> dict[str, Any]:
    """Store an owner review note. This is NOT permission to execute changes."""
    import uuid

    try:
        uuid.UUID(task_id)
    except (ValueError, TypeError) as exc:
        raise AprilPluginError("Invalid task ID.") from exc
    if decision not in {"reviewed", "needs_changes", "rejected"}:
        raise AprilPluginError("Invalid review decision.")
    if len(notes) > 2000:
        raise AprilPluginError("Review notes exceed limit.")
    if os.environ.get("APRIL_PLUGIN_ALLOW_REVIEW") != "1":
        raise AprilPluginError("ChatGPT review notes are disabled by the owner.")
    return _call(
        "POST",
        "/hosted/tasks/" + task_id + "/review",
        {"decision": decision, "notes": notes},
    )


def create_private_mcp() -> Any:
    """Construct scoped MCP tools for isolated discovery and authorization tests."""
    # Fail closed before importing optional dependencies or advertising tools.
    _backend()
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP(
        "april-personal",
        instructions=(
            "APRIL exposes personal task records. Only start a task on an "
            "explicit user request. Use get_status before get_result. "
            "Review notes are not approvals to execute code, spend money or deploy."
        ),
        host="127.0.0.1",
        port=int(os.environ.get("APRIL_MCP_PORT", "8793")),
    )
    mcp.tool()(start_task)
    mcp.tool()(get_status)
    mcp.tool()(get_result)
    mcp.tool()(submit_review)
    return mcp


def main() -> None:
    create_private_mcp().run(transport="streamable-http")


if __name__ == "__main__":
    main()
