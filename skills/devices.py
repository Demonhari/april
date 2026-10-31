from __future__ import annotations

import json
from typing import Any

from skills.schemas import ToolDefinition, ToolResult


def device_tool_definitions() -> list[ToolDefinition]:
    # Imports stay inside execution so local mode needs no cryptography/cloud services.
    async def execute(name: str, args: dict[str, Any]) -> ToolResult:
        try:
            from services.cloud.config import load_cloud_config
            from services.cloud.protocol import Action
            from services.cloud.store import ControlStore

            cfg = load_cloud_config()
            store = ControlStore(cfg.database)
            data: dict[str, Any]
            if name == "list_connected_devices":
                data = {"devices": store.devices()}
            elif name == "request_device_action":
                action = Action.model_validate(args)
                data = store.propose(action, "april-agent-proposal", cfg.max_task_seconds)
                data["message"] = (
                    "PROPOSED ONLY. Owner must approve the exact action in the phone a"
                    "pp. Not executed."
                )
            else:
                data = {"tasks": store.tasks(str(args["task_id"]))}
            return ToolResult(
                ok=True,
                stdout=json.dumps(data),
                data=data,
                risk_level="safe_write" if name == "request_device_action" else "read_only",
                permission_level=2 if name == "request_device_action" else 1,
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                stderr="Device operation unavailable: " + type(exc).__name__,
                risk_level="read_only",
                permission_level=1,
            )

    def definition(name: str, description: str, write: bool = False) -> ToolDefinition:
        async def call(args: dict[str, Any]) -> ToolResult:
            return await execute(name, args)

        return ToolDefinition(
            name=name,
            description=description,
            permission_level=2 if write else 1,
            risk_level="safe_write" if write else "read_only",
            allowed_agents={
                "general_agent",
                "system_action_agent",
                "coding_agent",
                "reading_agent",
            },
            executor=call,
        )

    return [
        definition(
            "list_connected_devices",
            "List registered devices, exact IDs, granted capabilities and last-seen state.",
        ),
        definition(
            "request_device_action",
            (
                "Queue, NEVER execute, a remote action for owner approval. Args: d"
                "evice_id, capability, arguments. Capabilities: system.info {}; fi"
                "les.list {path}; files.read {path}; files.write_text {path,text,e"
                "xpected_sha256}; apps.open {app_id}. Paths are relative to the de"
                "vice workspace. File writes are NEW-FILE creation only; expected_"
                "sha256 must be absent. Overwriting is not supported. Never infer "
                "execution success from a proposal."
            ),
            True,
        ),
        definition(
            "get_device_task",
            (
                "Read evidence for a previously proposed task. Args: task_id. Only"
                " succeeded with recorded evidence means completed."
            ),
        ),
    ]
