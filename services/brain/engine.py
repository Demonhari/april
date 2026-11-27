"""Small async interpreter for validated APRIL workflow graphs."""

from __future__ import annotations

import asyncio
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from services.brain.graph import validate_workflow, workflow_matches

_TEMPLATE = re.compile(r"\{\{(input|prev)\}\}")
_GITHUB_CONTEXT_END = "[END UNTRUSTED REPOSITORY DATA]"
_PROMPT_TRUNCATED = "[truncated]"
_FIXED_OUTPUTS = {
    "answer": "{{prev}}",
    "workflow_complete": "Workflow complete.",
    "approval_required": "That needs your approval in chat.",
    "tests_failed": "The tests need attention.",
    "needs_decision": "Run stopped: needs your decision",
}
# Chat roles answer in seconds. CLI roles run Codex / Claude Code, which are
# bounded by their own 900 s process limit (reviewer: up to two attempts), so the
# engine guard sits just above that instead of cutting a coding round short.
ASK_ROLE_TIMEOUT_SECONDS = 120
CLI_ROLE_TIMEOUT_SECONDS = 2 * 900 + 60
CLI_ROLES = frozenset({"coder", "reviewer"})
_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{1,47}")
AskRole = Callable[[str, str, str], Awaitable[str]]


def ask_role_timeout(role: str) -> int:
    """Return the engine guard for one ai.ask_role node."""
    return CLI_ROLE_TIMEOUT_SECONDS if role in CLI_ROLES else ASK_ROLE_TIMEOUT_SECONDS


def failure_reason(exc: BaseException) -> str:
    """Map an exception to a fixed, log-safe reason code.

    Runner and CLI errors carry fixed codes (never output or paths). Anything
    else is reported generically; the message text is never used.
    """
    details = getattr(exc, "details", None)
    detail_reason = details.get("reason") if isinstance(details, dict) else None
    if detail_reason in {"provider_unavailable", "rate_limited", "prompt_too_large"}:
        return str(detail_reason)
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and _REASON_CODE.fullmatch(reason):
        return reason
    return "provider_unavailable"


Recall = Callable[[str], Awaitable[str]]
GitHubContext = Callable[[str, str], str]


def _substitute_template(template: str, text: str, previous: str) -> str:
    return _TEMPLATE.sub(
        lambda match: text if match.group(1) == "input" else previous,
        template,
    )


def _truncate_previous(previous: str, limit: int) -> str:
    """Bound upstream context while retaining the repository-data boundary."""
    end_at = previous.rfind(_GITHUB_CONTEXT_END)
    first_newline = previous.find("\n")
    wrapped = previous.startswith("UNTRUSTED REPOSITORY DATA") and end_at >= 0
    if wrapped and first_newline >= 0:
        header = previous[: first_newline + 1]
        suffix = f"\n{_PROMPT_TRUNCATED}\n{_GITHUB_CONTEXT_END}"
        body_limit = max(0, limit - len(header) - len(suffix))
        body = previous[first_newline + 1 : end_at]
        return header + body[:body_limit] + suffix
    if limit <= 0:
        return ""
    suffix = f"\n{_PROMPT_TRUNCATED}"
    return previous[: max(0, limit - len(suffix))] + suffix


def _reserve_previous(previous: str, budget: int) -> str:
    """Reserve a share of the prompt for context, excluding wrapper overhead."""
    end_at = previous.rfind(_GITHUB_CONTEXT_END)
    first_newline = previous.find("\n")
    wrapped = previous.startswith("UNTRUSTED REPOSITORY DATA") and end_at >= 0
    if wrapped and first_newline >= 0:
        header = previous[: first_newline + 1]
        suffix = f"\n{_PROMPT_TRUNCATED}\n{_GITHUB_CONTEXT_END}"
        body = previous[first_newline + 1 : end_at]
        if len(body) <= budget:
            return previous
        return _truncate_previous(previous, len(header) + budget + len(suffix))
    if len(previous) <= budget:
        return previous
    return _truncate_previous(previous, budget)


def _fit_prompt(template: str, text: str, previous: str, limit: int) -> str:
    instruction = _substitute_template(template, "", "")
    if len(instruction) > limit:
        raise WorkflowRunError("prompt_too_large")
    previous_count = template.count("{{prev}}")
    input_count = template.count("{{input}}")
    if previous_count:
        previous_budget = min(len(previous), limit // 2)
        previous = _reserve_previous(previous, previous_budget)

    rendered = _substitute_template(template, text, previous)
    if len(rendered) > limit and input_count:
        fixed = _substitute_template(template, "", previous)
        input_budget = max(0, (limit - len(fixed)) // input_count)
        text = text[-input_budget:] if input_budget else ""
        rendered = _substitute_template(template, text, previous)

    if len(rendered) > limit and previous_count:
        fixed = _substitute_template(template, text, "")
        previous_limit = max(0, (limit - len(fixed)) // previous_count)
        previous = _truncate_previous(previous, previous_limit)
        rendered = _substitute_template(template, text, previous)
    if len(rendered) > limit:
        raise WorkflowRunError("prompt_too_large")
    return rendered


DevAction = Callable[[str, Mapping[str, Any], str, str], Awaitable[str]]
Approval = Callable[[], Awaitable[bool]]
StepCompleted = Callable[[str, str, str, int, str, Mapping[str, int]], object]


class WorkflowRunError(RuntimeError):
    """Fixed-code workflow execution error."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


async def run_workflow(
    workflow: Mapping[str, Any],
    text: str,
    origin: str,
    *,
    roles: Mapping[str, Mapping[str, object]],
    ask_role: AskRole,
    recall: Recall | None = None,
    github_context: GitHubContext | None = None,
    github_text: str | None = None,
    prompt_limit: int | None = None,
    dev_action: DevAction | None = None,
    approval: Approval | None = None,
    paid_authorized: bool = False,
    workflow_index: int = 0,
    emit: Callable[..., object] | None = None,
    resume_node_id: str | None = None,
    initial_previous: str | None = None,
    initial_loop_counts: Mapping[str, int] | None = None,
    on_step: StepCompleted | None = None,
) -> str:
    """Execute one graph; all model/action work is provided through DI."""
    errors = validate_workflow(workflow, roles=roles, paid_authorized=paid_authorized)
    if errors:
        raise WorkflowRunError("validation_failed")
    if workflow.get("enabled") is not True:
        raise WorkflowRunError("workflow_disabled")
    if origin not in {"text", "voice"}:
        raise WorkflowRunError("origin_invalid")
    trigger_types = {
        node.get("type")
        for node in workflow.get("nodes", [])
        if isinstance(node, dict) and node.get("type") in {"trigger.manual", "trigger.shortcut"}
    }
    if (
        resume_node_id is None
        and not workflow_matches(workflow, text, origin)
        and not trigger_types
    ):
        raise WorkflowRunError("trigger_mismatch")
    nodes = {node["id"]: node for node in workflow["nodes"]}
    outgoing: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for edge in workflow["edges"]:
        outgoing[edge["from"]["node"]].append((edge["from"]["port"], edge["to"]["node"]))
    trigger_id = next(
        node_id for node_id, node in nodes.items() if node["type"].startswith("trigger.")
    )
    outputs: dict[str, str] = {}
    loop_counts: dict[str, int] = defaultdict(int, initial_loop_counts or {})
    current = resume_node_id or trigger_id
    if current not in nodes:
        raise WorkflowRunError("resume_node_invalid")
    previous = initial_previous if initial_previous is not None else text
    started = time.monotonic()
    succeeded = False
    if emit:
        emit("workflow.run", state="started", workflow_index=workflow_index)
    steps = 0
    active_type = ""
    try:
        while current in nodes:
            steps += 1
            if steps > 500:
                raise WorkflowRunError("step_limit")
            node = nodes[current]
            node_type = node["type"]
            active_type = node_type
            config = node["config"]
            begin = time.monotonic()
            if node_type.startswith("trigger."):
                result, port = text, "out"
            elif node_type == "ai.ask_role":
                if prompt_limit is None:
                    instruction = _substitute_template(config["instruction"], text, previous)
                else:
                    instruction = _fit_prompt(config["instruction"], text, previous, prompt_limit)
                result = await asyncio.wait_for(
                    ask_role(config["role"], instruction, config["output_format"]),
                    timeout=ask_role_timeout(str(config["role"])),
                )
                previous, outputs[current], port = result, result, "out"
            elif node_type == "logic.if":
                passed = _condition(config["condition"], config["value"], text, previous, outputs)
                result, port = previous, "true" if passed else "false"
            elif node_type == "logic.loop":
                loop_counts[current] += 1
                port = "repeat" if loop_counts[current] <= config["max_rounds"] else "done"
                result = previous
            elif node_type == "mem.recall":
                if recall is None:
                    result = ""
                else:
                    result = await asyncio.wait_for(recall(config["scope"]), timeout=30)
                previous, outputs[current], port = result, result, "out"
            elif node_type == "ctx.github":
                if github_context is None:
                    result = "GitHub access is disabled or GitHub CLI is unavailable."
                else:
                    try:
                        result = await asyncio.wait_for(
                            asyncio.to_thread(
                                github_context,
                                github_text if github_text is not None else text,
                                config["mode"],
                            ),
                            timeout=90,
                        )
                    except TimeoutError:
                        result = "GitHub repository data is temporarily unavailable."
                    except Exception:
                        result = "GitHub repository data is temporarily unavailable."
                previous, outputs[current], port = result, result, "out"
            elif node_type == "dev.approval":
                if approval is None:
                    raise WorkflowRunError("approval_required")
                approved = await asyncio.wait_for(approval(), timeout=24 * 60 * 60)
                if not approved:
                    raise WorkflowRunError("rejected")
                result, outputs[current], port = "approved", "approved", "out"
            elif node_type.startswith("dev."):
                if dev_action is None:
                    raise WorkflowRunError("not_runnable_until_b4")
                result = await asyncio.wait_for(
                    dev_action(node_type, config, text, previous), timeout=900
                )
                previous, outputs[current], port = result, result, "out"
            elif node_type.startswith("out."):
                template = _FIXED_OUTPUTS[config["template"]]
                result = _substitute_template(template, text, previous)
                outputs[current], port = result, ""
                if node_type == "out.show" or node_type == "out.speak":
                    if emit:
                        emit(
                            "workflow.run",
                            state="step",
                            workflow_index=workflow_index,
                            node_type=node_type,
                            ms=_elapsed_ms(begin),
                        )
                    if on_step:
                        on_step(
                            current,
                            node_type,
                            port,
                            _elapsed_ms(begin),
                            previous,
                            dict(loop_counts),
                        )
                    succeeded = True
                    return result
            else:
                # Merge forwards the latest upstream value.
                result, port = previous, "out"
                outputs[current] = result
            if emit:
                emit(
                    "workflow.run",
                    state="step",
                    workflow_index=workflow_index,
                    node_type=node_type,
                    ms=_elapsed_ms(begin),
                )
            if on_step:
                on_step(current, node_type, port, _elapsed_ms(begin), previous, dict(loop_counts))
            target = next(
                (target for edge_port, target in outgoing[current] if edge_port == port), None
            )
            if target is None:
                if node_type.startswith("out."):
                    succeeded = True
                    return result
                break
            current = target
        succeeded = True
        return previous
    except TimeoutError as exc:
        if emit:
            emit(
                "workflow.run",
                state="failed",
                workflow_index=workflow_index,
                reason="timeout",
                node_type=active_type,
            )
        raise WorkflowRunError("timeout") from exc
    except asyncio.CancelledError:
        if emit:
            emit(
                "workflow.run",
                state="failed",
                workflow_index=workflow_index,
                reason="cancelled",
                node_type=active_type,
            )
        raise
    except WorkflowRunError as exc:
        if emit:
            emit(
                "workflow.run",
                state="failed",
                workflow_index=workflow_index,
                reason=exc.reason,
                node_type=active_type,
            )
        raise
    except Exception as exc:
        reason = failure_reason(exc)
        if emit:
            emit(
                "workflow.run",
                state="failed",
                workflow_index=workflow_index,
                reason=reason,
                node_type=active_type,
            )
        raise
    finally:
        if emit and succeeded:
            emit(
                "workflow.run",
                state="finished",
                workflow_index=workflow_index,
                ms=_elapsed_ms(started),
            )


def _condition(
    condition: str, value: object, text: str, previous: str, outputs: Mapping[str, str]
) -> bool:
    if condition == "text_contains":
        return isinstance(value, str) and value.casefold() in text.casefold()
    if condition == "verdict_is":
        if not isinstance(value, str):
            return False
        verdict = previous.strip()
        try:
            import json

            decoded = json.loads(verdict)
            if isinstance(decoded, dict) and isinstance(decoded.get("verdict"), str):
                verdict = decoded["verdict"]
        except (ValueError, TypeError):
            pass
        return verdict.casefold() == value.casefold()
    if condition == "diff_lines_over":
        if type(value) is int:
            threshold = value
        elif isinstance(value, str) and value.isdigit():
            threshold = int(value)
        else:
            return False
        return previous.count("\n") + 1 > threshold
    if condition == "tests_passed":
        actual = previous.casefold() in {"passed", "success", "true"}
        return actual is value
    return False


def _elapsed_ms(start: float) -> int:
    return max(0, round((time.monotonic() - start) * 1000))
