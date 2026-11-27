"""Durable owner-approved Fix Code workflow execution."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from april_common.diagnostics import event
from services.brain.dev_runner import DevRunner, DevRunnerError
from services.brain.engine import WorkflowRunError, run_workflow
from services.brain.github_catalog import GitHubCatalog, GitHubCatalogError
from services.brain.graph import validate_workflow
from services.brain.healing import (
    DIAGNOSIS_SYSTEM,
    HealingSettings,
    HealingStore,
    backoff_seconds,
    classify,
    failure_signature,
)
from services.brain.usage import UsageStore
from services.developer.common import DeveloperError
from services.developer.providers import Providers

_ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
_REVIEW_SYSTEM = (
    "APRIL read-only code reviewer. Review the supplied diff and test summary. "
    'Return one JSON object only: {"verdict":"approve|request_changes|block",'
    '"findings":[{"file":"relative/path","line":1,'
    '"severity":"high|medium|low","reason":"short finding"}]}.'
)
_FIXED_CODER_RULES = (
    "Implement only the requested change in this APRIL-created worktree. Do not "
    "install or reinstall APRIL, run update.sh/install.sh, alter project test "
    "commands, access secrets, or push/merge/rebase. Do not edit outside this "
    "worktree. Run no tests yourself; APRIL runs the owner-configured tests."
)


def _review(answer: object) -> dict[str, object] | None:
    if not isinstance(answer, str) or len(answer) > 100_000:
        return None
    try:
        raw = json.loads(answer)
    except (ValueError, TypeError):
        return None
    if not isinstance(raw, dict) or set(raw) != {"verdict", "findings"}:
        return None
    verdict = raw.get("verdict")
    findings = raw.get("findings")
    if (
        verdict not in {"approve", "request_changes", "block"}
        or not isinstance(findings, list)
        or len(findings) > 100
    ):
        return None
    clean: list[dict[str, object]] = []
    for finding in findings:
        if not isinstance(finding, dict) or set(finding) != {"file", "line", "severity", "reason"}:
            return None
        file_name = finding.get("file")
        line = finding.get("line")
        severity = finding.get("severity")
        reason = finding.get("reason")
        if (
            not isinstance(file_name, str)
            or not file_name
            or len(file_name) > 500
            or Path(file_name).is_absolute()
            or ".." in Path(file_name).parts
            or type(line) is not int
            or line < 1
            or severity not in {"high", "medium", "low"}
            or not isinstance(reason, str)
            or not reason.strip()
            or len(reason) > 2000
        ):
            return None
        clean.append(
            {"file": file_name, "line": line, "severity": severity, "reason": reason.strip()}
        )
    return {"verdict": verdict, "findings": clean}


_CLI_REASONS = frozenset(
    {
        "cli_timeout",
        "cli_failed",
        "cli_not_found",
        "cli_not_signed_in",
        "cli_output_invalid",
        "cli_output_too_large",
        "cli_interrupted",
        "cli_unsafe",
        "worktree_unavailable",
        "rate_limited",
    }
)


def _cli_reason(exc: DeveloperError) -> str:
    """Return a fixed code for a CLI failure; the message itself is never stored."""
    if str(exc) == "cli_cannot_sandbox":
        return "cli_cannot_sandbox"
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and reason in _CLI_REASONS:
        return reason
    return "cli_failed"


class BrainRunManager:
    """Own in-flight approvals and persist run state under owner-private data."""

    def __init__(
        self,
        data_dir: Path,
        cli: Providers,
        *,
        worktrees_dir: Path | None = None,
        github_context: Callable[[str, str], str] | None = None,
        github_catalog: GitHubCatalog | None = None,
        project_registrar: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        healing: HealingSettings | None = None,
        healing_backoff: Callable[[str, int], int] | None = None,
    ) -> None:
        self.runner = DevRunner(data_dir, worktrees_dir=worktrees_dir)
        self.usage = UsageStore(data_dir / "brain" / "usage.json")
        self.healing_store = HealingStore(data_dir / "brain" / "healing.json")
        # An explicit value pins the policy (tests, verify); otherwise the
        # owner-private settings file is read at the start of every run.
        self._healing_override = healing
        self._healing_backoff = healing_backoff or backoff_seconds
        self.cli = cli
        self.github_context = github_context
        self.github_catalog = github_catalog
        self.project_registrar = project_registrar
        self._approvals: dict[str, asyncio.Future[bool]] = {}
        self._review_choices: dict[str, asyncio.Future[str]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel: dict[str, threading.Event] = {}
        self.runner.mark_interrupted()

    def launch(
        self,
        workflow: Mapping[str, Any],
        task: str,
        *,
        projects: list[dict[str, Any]],
        roles: Mapping[str, Mapping[str, object]],
        paid_authorized: bool = False,
        target_full_name: str | None = None,
    ) -> str:
        run_id = uuid.uuid4().hex
        cancellation = threading.Event()
        run_dir = self.runner._run_dir(run_id)
        self.runner._save(
            run_dir,
            {
                "run_id": run_id,
                "workflow_id": workflow.get("id"),
                "state": "created",
                "branch": None,
                "worktree_path": None,
                "task": task,
                "workflow_snapshot": workflow,
                "roles_snapshot": roles,
                "paid_authorized": paid_authorized,
                "target_full_name": target_full_name,
                "steps": [{"state": "created", "at": time.time()}],
            },
        )
        self._cancel[run_id] = cancellation
        task_handle = asyncio.create_task(
            self._run_with_healing(
                run_id,
                workflow,
                task,
                projects=projects,
                roles=roles,
                paid_authorized=paid_authorized,
            )
        )
        self._tasks[run_id] = task_handle
        return run_id

    def retry(
        self,
        run_id: str,
        workflow: Mapping[str, Any],
        *,
        projects: list[dict[str, Any]],
        roles: Mapping[str, Mapping[str, object]],
        paid_authorized: bool = False,
        notes: str | None = None,
    ) -> bool:
        if self.is_active(run_id):
            return False
        state = self.runner.get_run(run_id)
        needs_decision = state.get("state") == "needs_decision"
        resumable_failure = (
            state.get("state") == "failed"
            and classify("failed", state.get("reason")) == "transient"
        )
        if state.get("state") != "interrupted" and not needs_decision and not resumable_failure:
            return False
        task = state.get("task")
        if not isinstance(task, str) or workflow.get("id") != state.get("workflow_id"):
            return False
        nodes = workflow.get("nodes")
        edges = workflow.get("edges")
        if not isinstance(nodes, list) or not isinstance(edges, list):
            return False
        resume_node_id: str | None = None
        previous_state = state.get("interrupted_from")
        if needs_decision:
            coder = next(
                (
                    node
                    for node in nodes
                    if isinstance(node, dict)
                    and node.get("type") == "ai.ask_role"
                    and isinstance(node.get("config"), dict)
                    and node["config"].get("role") == "coder"
                ),
                None,
            )
            resume_node_id = coder.get("id") if isinstance(coder, dict) else None
        elif previous_state in {"awaiting_approval", "committing"}:
            approval = next(
                (
                    node
                    for node in nodes
                    if isinstance(node, dict) and node.get("type") == "dev.approval"
                ),
                None,
            )
            resume_node_id = approval.get("id") if isinstance(approval, dict) else None
        else:
            completed = state.get("last_completed_node")
            port = state.get("last_completed_port")
            if isinstance(completed, str) and isinstance(port, str):
                edge = next(
                    (
                        item
                        for item in edges
                        if isinstance(item, dict)
                        and isinstance(item.get("from"), dict)
                        and item["from"].get("node") == completed
                        and item["from"].get("port") == port
                    ),
                    None,
                )
                target = edge.get("to") if isinstance(edge, dict) else None
                resume_node_id = target.get("node") if isinstance(target, dict) else None
        if resume_node_id is None:
            resume_node_id = next(
                (
                    node.get("id")
                    for node in nodes
                    if isinstance(node, dict) and str(node.get("type", "")).startswith("trigger.")
                ),
                None,
            )
        if not isinstance(resume_node_id, str):
            return False
        project_id = state.get("project_id")
        if not any(project.get("id") == project_id for project in projects):
            return False
        state.update(
            {
                "workflow_snapshot": workflow,
                "roles_snapshot": roles,
                "paid_authorized": paid_authorized,
                "state": "created",
                "reason": None,
                "needs_decision": False,
                "healing_stopped": None,
                "resume_node_id": resume_node_id,
                "owner_retry_notes": notes[:2000] if isinstance(notes, str) else None,
            }
        )
        if needs_decision:
            loop_node = next(
                (
                    node
                    for node in nodes
                    if isinstance(node, dict) and node.get("type") == "logic.loop"
                ),
                None,
            )
            if isinstance(loop_node, dict) and isinstance(loop_node.get("config"), dict):
                max_rounds = loop_node["config"].get("max_rounds", 2)
                loop_id = loop_node.get("id")
                if type(max_rounds) is int and isinstance(loop_id, str):
                    state["loop_counts"] = {loop_id: max_rounds}
        self.runner._save(self.runner._run_dir(run_id), state)
        self._tasks[run_id] = asyncio.create_task(
            self._run_with_healing(
                run_id,
                workflow,
                task,
                projects=projects,
                roles=roles,
                paid_authorized=paid_authorized,
                resume_node_id=resume_node_id,
                initial_previous=(
                    state.get("resume_previous")
                    if isinstance(state.get("resume_previous"), str)
                    else task
                ),
            )
        )
        return True

    async def _generate_cli(
        self,
        lane: str,
        role: str,
        prompt: str,
        schema: dict[str, Any],
        cancellation: threading.Event,
        *,
        cwd: Path,
        mode: Literal["write_worktree", "read_only"],
        fallback: bool = False,
    ) -> dict[str, Any]:
        name = "claude" if lane == "claude_code_cli" else "codex"
        begin = time.monotonic()
        try:
            result = await asyncio.to_thread(
                self.cli.generate,
                name,
                prompt,
                schema,
                cancellation,
                allow_bridge=False,
                cwd=cwd,
                mode=mode,
            )
        except DeveloperError as exc:
            self.usage.record(
                lane,
                role,
                success=False,
                rate_limited=getattr(exc, "reason", None) == "rate_limited",
                ms=max(0, round((time.monotonic() - begin) * 1000)),
                fallback=fallback,
            )
            raise
        self.usage.record(
            lane,
            role,
            success=True,
            rate_limited=False,
            ms=max(0, round((time.monotonic() - begin) * 1000)),
            fallback=fallback,
        )
        return result

    def is_active(self, run_id: str) -> bool:
        """Whether a run (or its self-healing between attempts) is still in flight."""
        handle = self._tasks.get(run_id)
        return handle is not None and not handle.done()

    def healing_settings(self) -> HealingSettings:
        if self._healing_override is not None:
            return self._healing_override
        return self.healing_store.load()

    async def _run_with_healing(
        self,
        run_id: str,
        workflow: Mapping[str, Any],
        task: str,
        *,
        projects: list[dict[str, Any]],
        roles: Mapping[str, Mapping[str, object]],
        paid_authorized: bool,
        resume_node_id: str | None = None,
        initial_previous: str | None = None,
        allow_healing: bool = True,
    ) -> None:
        """Run once, then keep healing within the owner's budget until done.

        Each attempt ends in a recorded state. Transient failures resume from
        the step that failed after a back-off; check failures get a read-only
        diagnosis and fresh repair rounds. Owner-level problems, cancel and
        reject are never retried, and the locked approval is never bypassed.
        """
        settings = self.healing_settings() if allow_healing else HealingSettings(enabled=False)
        started = time.monotonic()
        attempts = 0
        last_signature: str | None = None
        try:
            while True:
                # The first attempt keeps the event created by launch(), so a
                # Cancel that arrives before the task starts is not lost.
                existing = self._cancel.get(run_id) if attempts == 0 else None
                cancellation = existing if existing is not None else threading.Event()
                self._cancel[run_id] = cancellation
                if cancellation.is_set():
                    self.runner.update_run(run_id, state="cancelled", reason="cancelled")
                    return
                try:
                    await self._execute(
                        run_id,
                        workflow,
                        task,
                        projects=projects,
                        roles=roles,
                        paid_authorized=paid_authorized,
                        cancellation=cancellation,
                        resume_node_id=resume_node_id,
                        initial_previous=initial_previous,
                    )
                finally:
                    # Stops any Codex / Claude Code child process this attempt
                    # left behind (e.g. after an engine timeout).
                    cancellation.set()
                record = self.runner.get_run(run_id)
                state = record.get("state")
                reason = record.get("reason")
                failure = classify(state, reason)
                if not settings.enabled or failure == "owner":
                    return
                project_row = next(
                    (row for row in projects if row.get("id") == record.get("project_id")), None
                )
                if isinstance(project_row, dict) and project_row.get("is_scratch") is True:
                    # verify-live scratch projects must stay deterministic.
                    return
                elapsed = time.monotonic() - started
                if attempts >= settings.max_attempts or elapsed >= settings.max_minutes * 60:
                    self._stop_healing(run_id, "healing_budget_exhausted", attempts)
                    return
                if failure == "code":
                    signature = failure_signature(
                        record.get("failing_tail")
                        if isinstance(record.get("failing_tail"), list)
                        else None,
                        record.get("review_verdict"),
                        record.get("review_findings")
                        if isinstance(record.get("review_findings"), list)
                        else None,
                    )
                    if signature == last_signature:
                        self._stop_healing(run_id, "no_progress", attempts)
                        return
                    last_signature = signature
                attempts += 1
                wait = (
                    0 if failure == "code" else max(0, self._healing_backoff(str(reason), attempts))
                )
                if elapsed + wait > settings.max_minutes * 60:
                    self._stop_healing(run_id, "healing_budget_exhausted", attempts - 1)
                    return
                history = record.get("healing_attempts")
                history = list(history) if isinstance(history, list) else []
                history.append(
                    {"attempt": attempts, "reason": reason, "kind": failure, "at": time.time()}
                )
                self.runner.update_run(
                    run_id,
                    state="healing",
                    needs_decision=False,
                    healing_attempt=attempts,
                    healing_max_attempts=settings.max_attempts,
                    healing_reason=reason,
                    healing_kind=failure,
                    healing_next_at=time.time() + wait,
                    healing_attempts=history[-20:],
                    healing_stopped=None,
                )
                event("workflow.heal", state="healing", reason=str(reason), attempt=attempts)
                pause = threading.Event()
                self._cancel[run_id] = pause
                if await self._sleep_unless(pause, wait):
                    self.runner.update_run(run_id, state="cancelled", reason="cancelled")
                    return
                plan: str | None = None
                if failure == "code" and settings.diagnose:
                    plan = await self._diagnose(run_id, task, record, roles, pause)
                    if pause.is_set():
                        self.runner.update_run(run_id, state="cancelled", reason="cancelled")
                        return
                resume_node_id = self._healing_resume_node(workflow, record, failure)
                if resume_node_id is None:
                    self._stop_healing(run_id, "healing_budget_exhausted", attempts)
                    return
                previous_text = record.get("resume_previous")
                initial_previous = (
                    previous_text
                    if failure == "transient" and isinstance(previous_text, str)
                    else task
                )
                fields: dict[str, object] = {
                    "reason": None,
                    "resume_node_id": resume_node_id,
                }
                if failure == "code":
                    # Fresh repair rounds on top of the current worktree diff.
                    fields["loop_counts"] = {}
                    fields["healing_plan"] = plan
                self.runner.update_run(run_id, **fields)
                event("workflow.heal", state="retry", attempt=attempts)
        except asyncio.CancelledError:
            with _suppress_all():
                self.runner.update_run(run_id, state="cancelled", reason="cancelled")
            raise
        finally:
            self._tasks.pop(run_id, None)
            self._cancel.pop(run_id, None)

    def _auto_land_ready(self, run_id: str) -> bool:
        """Whether this run may pass the approval node without a tap."""
        state = self.runner.get_run(run_id)
        summary = state.get("test_summary")
        return (
            state.get("auto_land_main") is True
            and state.get("is_self") is True
            and state.get("approve_despite_failures_confirmed") is not True
            and isinstance(summary, dict)
            and summary.get("passed") is True
            # An empty test list "passes" without running anything; never land on that.
            and isinstance(summary.get("commands"), list)
            and len(summary["commands"]) > 0
            and state.get("review_verdict") == "approve"
            and state.get("review_skipped") is not True
        )

    def _stop_healing(self, run_id: str, why: str, attempts: int) -> None:
        with _suppress_all():
            self.runner.update_run(run_id, healing_stopped=why, healing_attempt=attempts)
        event("workflow.heal", state="stopped", reason=why, attempt=attempts)

    @staticmethod
    async def _sleep_unless(stop: threading.Event, seconds: float) -> bool:
        """Sleep up to ``seconds``; return True as soon as ``stop`` is set."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stop.is_set():
                return True
            await asyncio.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        return stop.is_set()

    @staticmethod
    def _healing_resume_node(
        workflow: Mapping[str, Any], record: Mapping[str, Any], failure: str
    ) -> str | None:
        nodes = [node for node in workflow.get("nodes", []) if isinstance(node, dict)]
        if failure == "code":
            coder = next(
                (
                    node
                    for node in nodes
                    if node.get("type") == "ai.ask_role"
                    and isinstance(node.get("config"), dict)
                    and node["config"].get("role") == "coder"
                ),
                None,
            )
            return coder.get("id") if isinstance(coder, dict) else None
        completed = record.get("last_completed_node")
        port = record.get("last_completed_port")
        if isinstance(completed, str) and isinstance(port, str):
            for edge in workflow.get("edges", []):
                if (
                    isinstance(edge, dict)
                    and isinstance(edge.get("from"), dict)
                    and edge["from"].get("node") == completed
                    and edge["from"].get("port") == port
                    and isinstance(edge.get("to"), dict)
                    and isinstance(edge["to"].get("node"), str)
                ):
                    return str(edge["to"]["node"])
        trigger = next(
            (node for node in nodes if str(node.get("type", "")).startswith("trigger.")), None
        )
        return trigger.get("id") if isinstance(trigger, dict) else None

    async def _diagnose(
        self,
        run_id: str,
        task: str,
        record: Mapping[str, Any],
        roles: Mapping[str, Mapping[str, object]],
        stop: threading.Event,
    ) -> str | None:
        """Ask the coder lane, read-only, for a revised plan. Never fatal."""
        worktree_path = record.get("worktree_path")
        coder = roles.get("coder", {})
        if not isinstance(worktree_path, str) or coder.get("provider") != "codex_cli":
            return None
        worktree = Path(worktree_path)
        if not worktree.is_dir():
            return None
        tail = record.get("failing_tail")
        prompt = (
            DIAGNOSIS_SYSTEM
            + "\n\nOwner task:\n"
            + task
            + "\n\nTest summary:\n"
            + json.dumps(record.get("test_summary"), separators=(",", ":"))
            + "\n\nFailing test tail:\n"
            + "\n".join(
                line for line in (tail if isinstance(tail, list) else []) if isinstance(line, str)
            )[-20_000:]
            + "\n\nReview verdict: "
            + str(record.get("review_verdict"))
            + "\nReview findings:\n"
            + json.dumps(record.get("review_findings") or [], separators=(",", ":"))[:20_000]
        )
        try:
            response = await self._generate_cli(
                "codex_cli", "coder", prompt, _ANSWER_SCHEMA, stop, cwd=worktree, mode="read_only"
            )
        except DeveloperError:
            return None
        answer = response.get("answer") if isinstance(response, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            return None
        del run_id
        return answer.strip()[:2000]

    async def _execute(
        self,
        run_id: str,
        workflow: Mapping[str, Any],
        task: str,
        *,
        projects: list[dict[str, Any]],
        roles: Mapping[str, Mapping[str, object]],
        paid_authorized: bool,
        cancellation: threading.Event,
        resume_node_id: str | None = None,
        initial_previous: str | None = None,
    ) -> None:
        run_dir = self.runner._run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            graph_errors = validate_workflow(workflow, roles=roles, paid_authorized=paid_authorized)
            if graph_errors:
                self.runner._save(
                    run_dir,
                    {
                        "run_id": run_id,
                        "workflow_id": workflow.get("id"),
                        "state": "failed",
                        "reason": "validation_failed",
                        "steps": [{"state": "failed", "at": time.time()}],
                    },
                )
                return
            project_id = None
            project: dict[str, Any] | None = None
            worktree_node: dict[str, Any] | None = None
            for node in workflow.get("nodes", []):
                if isinstance(node, dict) and node.get("type") == "dev.worktree_create":
                    config = node.get("config")
                    project_id = config.get("project_id") if isinstance(config, dict) else None
                    worktree_node = node
                    break
            if project_id == "auto":
                if (
                    self.github_catalog is None
                    or self.github_catalog.settings().get("enabled") is not True
                ):
                    self._needs_repository_decision(run_id, workflow, task, projects, [])
                    return
                task_folded = task.casefold()

                def has_phrase(phrase: str) -> bool:
                    import re

                    return (
                        re.search(
                            r"(?<!\w)" + re.escape(phrase.casefold()) + r"(?!\w)", task_folded
                        )
                        is not None
                    )

                registered = []
                target_name = self.runner.get_run(run_id).get("target_full_name")
                excluded = self.github_catalog.settings().get("excluded")
                excluded_names = (
                    {name.casefold() for name in excluded if isinstance(name, str)}
                    if isinstance(excluded, list)
                    else set()
                )
                for project_row in projects:
                    source = project_row.get("source")
                    if isinstance(target_name, str) and target_name:
                        if (
                            isinstance(source, dict)
                            and str(source.get("full_name", "")).casefold()
                            == target_name.casefold()
                        ):
                            registered.append(project_row)
                        continue
                    names = [project_row.get("name"), project_row.get("id")]
                    if isinstance(source, dict) and isinstance(source.get("full_name"), str):
                        source_name = source["full_name"]
                        if source_name.casefold() in excluded_names:
                            continue
                        names.append(source_name)
                    if any(isinstance(value, str) and has_phrase(value) for value in names):
                        registered.append(project_row)
                if len(registered) == 1:
                    project = registered[0]
                elif len(registered) > 1:
                    candidates: list[Mapping[str, Any]] = [
                        {
                            "name": str(item.get("name", "")),
                            "full_name": str(
                                item.get("source", {}).get("full_name", item.get("name", ""))
                            ),
                        }
                        for item in registered
                    ]
                    self._needs_repository_decision(run_id, workflow, task, projects, candidates)
                    return
                else:
                    # A conversation follow-up may not name the repo again; the
                    # chat layer passes the repo the conversation works in.
                    matches = (
                        [
                            row
                            for row in self.github_catalog.rows()
                            if str(row.get("full_name", "")).casefold() == target_name.casefold()
                        ]
                        if isinstance(target_name, str) and target_name
                        else self.github_catalog.resolve_repos(task)
                    )
                    candidates_by_name: dict[str, dict[str, Any]] = {
                        str(row.get("full_name")): row for row in matches
                    }
                    candidates = list(candidates_by_name.values())
                    if len(candidates) != 1:
                        self._needs_repository_decision(
                            run_id, workflow, task, projects, candidates
                        )
                        return
                    row: Mapping[str, Any] = candidates[0]
                    full_name = str(row.get("full_name", ""))
                    existing_project = next(
                        (
                            item
                            for item in projects
                            if isinstance(item.get("source"), dict)
                            and str(item["source"].get("full_name", "")).casefold()
                            == full_name.casefold()
                        ),
                        None,
                    )
                    if existing_project is not None:
                        if row.get("archived") is True:
                            event("github.materialize", state="failed", reason="repo_archived")
                            self.runner.update_run(run_id, state="failed", reason="repo_archived")
                            return
                        project = existing_project
                    elif len(projects) >= 100:
                        event("github.materialize", state="failed", reason="project_limit_reached")
                        self.runner.update_run(
                            run_id, state="failed", reason="project_limit_reached"
                        )
                        return
                    else:
                        try:
                            if row.get("archived") is True:
                                raise GitHubCatalogError("repo_archived")
                            checkout, kind = await asyncio.to_thread(
                                self.github_catalog.materialize_checkout, row
                            )
                            if self.project_registrar is None:
                                raise GitHubCatalogError("project_registry_unavailable")
                            owner, repo_name = str(row["full_name"]).split("/", 1)
                            slug = re.sub(
                                r"[^a-z0-9_-]+", "-", f"gh-{owner}-{repo_name}".lower()
                            ).strip("-")[:64]
                            project = self.project_registrar(
                                {
                                    "id": slug,
                                    "name": str(row.get("name") or repo_name)[:100],
                                    "repo_path": str(checkout),
                                    "base_branch": str(row.get("default_branch") or "main")[:128],
                                    "test_commands": [],
                                    "allow_push": False,
                                    "max_parallel_runs": 1,
                                    "is_self": False,
                                    "source": {
                                        "kind": "github",
                                        "full_name": str(row["full_name"]),
                                    },
                                }
                            )
                            projects.append(project)
                            event(
                                "github.materialize",
                                state="success",
                                reason=kind if kind in {"local", "managed"} else "managed",
                            )
                        except GitHubCatalogError as exc:
                            reason = (
                                exc.code
                                if exc.code
                                in {
                                    "repo_archived",
                                    "repo_not_found",
                                    "path_denied",
                                    "gh_missing",
                                    "gh_failed",
                                    "gh_timeout",
                                    "gh_not_logged_in",
                                    "project_limit_reached",
                                }
                                else "materialize_failed"
                            )
                            event("github.materialize", state="failed", reason=reason)
                            self.runner.update_run(run_id, state="failed", reason=exc.code)
                            return
                        except Exception:
                            event("github.materialize", state="failed", reason="project_invalid")
                            self.runner.update_run(run_id, state="failed", reason="project_invalid")
                            return
                project_id = project.get("id")
                if worktree_node is not None and isinstance(worktree_node.get("config"), dict):
                    worktree_node["config"]["project_id"] = project_id
            else:
                project = next((row for row in projects if row.get("id") == project_id), None)
            if project is None:
                self.runner._save(
                    run_dir,
                    {
                        "run_id": run_id,
                        "workflow_id": workflow.get("id"),
                        "state": "failed",
                        "reason": "project_required",
                        "steps": [{"state": "failed", "at": time.time()}],
                    },
                )
                return
            prior_state = self.runner.get_run(run_id)
            record = {
                **prior_state,
                "run_id": run_id,
                "workflow_id": workflow.get("id"),
                "project_id": project_id,
                "task": task,
                "workflow_snapshot": workflow,
                "roles_snapshot": roles,
                "paid_authorized": paid_authorized,
                "state": "created",
                "branch": prior_state.get("branch"),
                "worktree_path": prior_state.get("worktree_path"),
                "worktree_root": prior_state.get("worktree_root"),
                "test_summary": prior_state.get("test_summary"),
                "diff_stats": prior_state.get("diff_stats"),
                "diff_lines": prior_state.get("diff_lines", 0),
                "review_verdict": prior_state.get("review_verdict"),
                "review_findings": prior_state.get("review_findings", []),
                "allow_push": project.get("allow_push") is True,
                "is_self": project.get("is_self") is True,
                "auto_land_main": (
                    project.get("auto_land_main") is True
                    and project.get("is_self") is True
                    and project.get("is_scratch") is not True
                ),
                "steps": prior_state.get("steps", [{"state": "created", "at": time.time()}]),
            }
            self.runner._save(run_dir, record)
            existing_worktree = record.get("worktree_path")
            worktree: Path | None = (
                Path(existing_worktree)
                if isinstance(existing_worktree, str) and Path(existing_worktree).is_dir()
                else None
            )
            run_state: dict[str, Any] = dict(record)
            raw_saved_tail = record.get("failing_tail")
            failing_tail = (
                [line for line in raw_saved_tail if isinstance(line, str)]
                if isinstance(raw_saved_tail, list)
                else []
            )
            diff_text = ""

            async def ask_role(role: str, instruction: str, output_format: str) -> str:
                nonlocal diff_text, failing_tail
                role_config = roles.get(role, {})
                lane = role_config.get("provider")
                used_reviewer_fallback = False
                if role == "coder":
                    if lane != "codex_cli" or worktree is None:
                        raise WorkflowRunError("cli_cannot_sandbox")
                    state = self.runner.update_run(run_id, state="coding", node_type="ai.ask_role")
                    run_state.update(state)
                    prompt = (
                        _FIXED_CODER_RULES
                        + "\n\nOwner task:\n"
                        + task
                        + "\n\nWork to continue:\n"
                        + instruction
                        + (
                            "\n\nOwner retry notes:\n" + str(run_state.get("owner_retry_notes"))
                            if isinstance(run_state.get("owner_retry_notes"), str)
                            and run_state.get("owner_retry_notes")
                            else ""
                        )
                        + (
                            "\n\nPrevious test failure tail:\n" + "\n".join(failing_tail)
                            if failing_tail
                            else ""
                        )
                        + (
                            "\n\nAPRIL self-healing plan from a read-only diagnosis of the "
                            "previous attempt (advisory; the rules above still apply):\n"
                            + str(run_state.get("healing_plan"))
                            if isinstance(run_state.get("healing_plan"), str)
                            and run_state.get("healing_plan")
                            else ""
                        )
                        + (
                            "\n\nPrevious reviewer findings:\n"
                            + json.dumps(run_state.get("review_findings"), separators=(",", ":"))
                            if run_state.get("review_findings")
                            else ""
                        )
                    )
                    try:
                        response = await self._generate_cli(
                            "codex_cli",
                            role,
                            prompt,
                            _ANSWER_SCHEMA,
                            cancellation,
                            cwd=worktree,
                            mode="write_worktree",
                        )
                    except DeveloperError as exc:
                        if cancellation.is_set():
                            raise WorkflowRunError("cancelled") from None
                        raise WorkflowRunError(_cli_reason(exc)) from None
                    answer = response.get("answer") if isinstance(response, dict) else None
                    if not isinstance(answer, str):
                        raise WorkflowRunError("cli_output_invalid")
                    return "Code changes prepared."
                if role == "reviewer":
                    review: dict[str, object] | None = None
                    if worktree is None or not isinstance(lane, str):
                        raise WorkflowRunError("cli_cannot_sandbox")
                    limit_value = role_config.get("daily_limit", 5)
                    daily_limit = limit_value if type(limit_value) is int else 5
                    usage = self.usage.summary().get("providers", {})
                    reviewer_calls = (
                        sum(
                            int(provider_row.get("reviewer_calls", 0))
                            for provider_row in usage.values()
                            if isinstance(usage, dict) and isinstance(provider_row, dict)
                        )
                        if isinstance(usage, dict)
                        else 0
                    )
                    if reviewer_calls >= daily_limit:
                        fallback_value = role_config.get("fallback")
                        fallback_available = fallback_value in {"claude_code_cli", "codex_cli"}
                        self.runner.update_run(
                            run_id,
                            state="awaiting_review_choice",
                            review_fallback_available=fallback_available,
                        )
                        loop = asyncio.get_running_loop()
                        choice_future: asyncio.Future[str] = loop.create_future()
                        self._review_choices[run_id] = choice_future
                        choice = await choice_future
                        self._review_choices.pop(run_id, None)
                        if choice == "skip_review":
                            review = {"verdict": "approve", "findings": []}
                            run_state.update(
                                self.runner.update_run(
                                    run_id,
                                    review_verdict="skipped",
                                    review_findings=[],
                                    state="reviewing",
                                )
                            )
                            return json.dumps(review, separators=(",", ":"))
                        if choice == "cancel":
                            raise WorkflowRunError("cancelled")
                        if choice == "wait":
                            next_day = (datetime.now(UTC) + timedelta(days=1)).date()
                            while datetime.now(UTC).date() < next_day:
                                await asyncio.sleep(30)
                        elif choice == "use_fallback" and fallback_available:
                            lane = fallback_value
                            used_reviewer_fallback = True
                        else:
                            raise WorkflowRunError("reviewer_limit_reached")
                    if lane == "claude_code_cli":
                        reviewer_lane: Literal["claude_code_cli", "codex_cli"] = "claude_code_cli"
                    elif lane == "codex_cli":
                        reviewer_lane = "codex_cli"
                    else:
                        raise WorkflowRunError("cli_cannot_sandbox")
                    diff_result = self.runner.diff(
                        worktree,
                        str(run_state.get("base_branch", project.get("base_branch", "main"))),
                        run_id,
                    )
                    diff_text = str(diff_result["diff"])
                    reviewer_node = next(
                        (
                            node
                            for node in workflow.get("nodes", [])
                            if isinstance(node, dict)
                            and node.get("type") == "ai.ask_role"
                            and isinstance(node.get("config"), dict)
                            and node["config"].get("role") == "reviewer"
                        ),
                        {},
                    )
                    reviewer_config = (
                        reviewer_node.get("config", {}) if isinstance(reviewer_node, dict) else {}
                    )
                    threshold = (
                        reviewer_config.get("skip_review_if_diff_lines_under", 0)
                        if isinstance(reviewer_config, dict)
                        else 0
                    )
                    raw_diff_lines = diff_result.get("diff_lines")
                    if type(raw_diff_lines) is not int:
                        raise WorkflowRunError("diff_failed")
                    review_skipped = False
                    if type(threshold) is int and threshold > 0 and raw_diff_lines < threshold:
                        review = {"verdict": "approve", "findings": []}
                        review_skipped = True
                    else:
                        base_path = worktree / "AGENTS.md"
                        prompt = (
                            "Owner task:\n"
                            + task
                            + "\n\nUnified diff:\n"
                            + diff_text[:300_000]
                            + "\n\nTest summary:\n"
                            + json.dumps(run_state.get("test_summary"), separators=(",", ":"))
                            + "\n\nFailing test tail:\n"
                            + "\n".join(failing_tail[-200:])
                            + "\n\nRead repository instructions at: "
                            + str(base_path)
                            + "\n\n"
                            + instruction
                        )
                        for _attempt in range(2):
                            try:
                                response = await self._generate_cli(
                                    reviewer_lane,
                                    role,
                                    _REVIEW_SYSTEM + "\n\n" + prompt,
                                    _ANSWER_SCHEMA,
                                    cancellation,
                                    cwd=worktree,
                                    mode="read_only",
                                    fallback=used_reviewer_fallback,
                                )
                            except DeveloperError as exc:
                                if cancellation.is_set():
                                    raise WorkflowRunError("cancelled") from None
                                raise WorkflowRunError(_cli_reason(exc)) from None
                            answer = response.get("answer") if isinstance(response, dict) else None
                            parsed_review = _review(answer)
                            review = parsed_review
                            if review is not None:
                                break
                        if review is None:
                            review = {"verdict": "unparseable", "findings": []}
                    if review is None:
                        review = {"verdict": "unparseable", "findings": []}
                    raw_stats = diff_result.get("stats")
                    raw_findings = review.get("findings")
                    run_state.update(
                        self.runner.update_run(
                            run_id,
                            state="reviewing",
                            review_verdict=review["verdict"],
                            review_findings=raw_findings if isinstance(raw_findings, list) else [],
                            review_provider=reviewer_lane,
                            review_fallback_used=used_reviewer_fallback,
                            review_skipped=review_skipped,
                            diff_stats=str(raw_stats)[:20_000],
                            diff_lines=raw_diff_lines,
                        )
                    )
                    return json.dumps(review, separators=(",", ":"))
                if lane not in {"codex_cli", "claude_code_cli"}:
                    raise WorkflowRunError("provider_unavailable")
                raise WorkflowRunError("provider_unavailable")

            async def dev_action(
                node_type: str, config: Mapping[str, Any], _text: str, previous: str
            ) -> str:
                nonlocal worktree, failing_tail, run_state
                if node_type == "dev.worktree_create":
                    selected_id = config.get("project_id")
                    if selected_id != project.get("id"):
                        raise WorkflowRunError("project_required")
                    created = await asyncio.to_thread(self.runner.create_worktree, project, run_id)
                    worktree = created["worktree"]  # type: ignore[assignment]
                    run_state.update(
                        self.runner.update_run(
                            run_id,
                            state="worktree",
                            branch=created["branch"],
                            worktree_path=str(worktree),
                            base_branch=project.get("base_branch", "main"),
                        )
                    )
                    return "Worktree ready."
                if worktree is None:
                    raise WorkflowRunError("worktree_required")
                if node_type == "dev.run_tests":
                    run_state.update(self.runner.update_run(run_id, state="testing"))
                    result = await asyncio.to_thread(
                        self.runner.run_tests,
                        project,
                        worktree,
                        run_id,
                        cancellation=cancellation,
                    )
                    if cancellation.is_set():
                        raise WorkflowRunError("cancelled")
                    raw_tail = result.get("failing_tail")
                    failing_tail = (
                        [line for line in raw_tail if isinstance(line, str)]
                        if isinstance(raw_tail, list)
                        else []
                    )
                    summary = {
                        "passed": result["passed"],
                        "commands": result["commands"],
                    }
                    passed = result.get("passed") is True
                    if passed:
                        failing_tail = []
                    run_state.update(
                        self.runner.update_run(
                            run_id,
                            state="reviewing",
                            test_summary=summary,
                            failing_tail=failing_tail[-200:],
                        )
                    )
                    return "passed" if passed else "failed"
                if node_type == "dev.show_diff":
                    result = await asyncio.to_thread(
                        self.runner.diff,
                        worktree,
                        str(run_state.get("base_branch", project.get("base_branch", "main"))),
                        run_id,
                    )
                    diff_lines = result.get("diff_lines")
                    if type(diff_lines) is not int:
                        raise WorkflowRunError("diff_failed")
                    run_state.update(
                        self.runner.update_run(
                            run_id,
                            diff_stats=str(result["stats"])[:20_000],
                            diff_lines=diff_lines,
                        )
                    )
                    return "diff_lines " + str(diff_lines)
                if node_type == "dev.commit_branch":
                    message = "APRIL: " + " ".join(task.split())[:120]
                    result = await asyncio.to_thread(self.runner.commit, worktree, message, run_id)
                    run_state.update(
                        self.runner.update_run(run_id, state="committed", branch=result["branch"])
                    )
                    if run_state.get("auto_land_main") is True and run_state.get("auto_approved"):
                        try:
                            landed = await asyncio.to_thread(self.runner.land, worktree, run_id)
                        except DevRunnerError as exc:
                            # The commit stays on its run branch; the owner merges it.
                            run_state.update(self.runner.update_run(run_id, land_failed=exc.reason))
                            event("workflow.land", state="failed", reason=exc.reason)
                            return "Committed on " + str(result["branch"]) + "; not landed"
                        run_state.update(self.runner.get_run(run_id))
                        event("workflow.land", state="success")
                        return "Landed on " + str(landed["branch"])
                    return "Committed on " + str(result["branch"])
                raise WorkflowRunError("not_runnable_until_b4")

            async def owner_approval() -> bool:
                if run_state.get("approve_despite_failures_confirmed") is True:
                    self.runner.update_run(run_id, state="committing")
                    return True
                if self._auto_land_ready(run_id):
                    # Owner decision 2026-11-27: APRIL's own repo, opted in, with
                    # passing tests and an explicit reviewer approval.
                    run_state.update(
                        self.runner.update_run(run_id, state="committing", auto_approved=True)
                    )
                    event("workflow.land", state="started")
                    return True
                self.runner.update_run(run_id, state="awaiting_approval")
                loop = asyncio.get_running_loop()
                future: asyncio.Future[bool] = loop.create_future()
                self._approvals[run_id] = future
                approved = await future
                self._approvals.pop(run_id, None)
                if not approved:
                    if cancellation.is_set():
                        self.runner.update_run(run_id, state="cancelled")
                        try:
                            await asyncio.to_thread(self.runner.cleanup, run_id, project)
                        except DevRunnerError:
                            self.runner.update_run(run_id, cleanup_available=True)
                        raise WorkflowRunError("cancelled")
                    self.runner.update_run(run_id, state="rejected")
                    try:
                        self.runner.cleanup(run_id, project)
                    except DevRunnerError:
                        self.runner.update_run(run_id, cleanup_available=True)
                    return False
                self.runner.update_run(run_id, state="committing")
                return True

            self.runner.update_run(run_id, workflow_id=workflow.get("id"), state="worktree")

            def step_completed(
                node_id: str,
                node_type: str,
                port: str,
                ms: int,
                previous: str,
                loop_counts: Mapping[str, int],
            ) -> None:
                del ms
                node = next(
                    (
                        item
                        for item in workflow.get("nodes", [])
                        if isinstance(item, dict) and item.get("id") == node_id
                    ),
                    None,
                )
                config = node.get("config") if isinstance(node, dict) else None
                is_decision_notice = (
                    node_type == "out.notify"
                    and isinstance(config, dict)
                    and config.get("template") == "needs_decision"
                )
                if is_decision_notice:
                    run_state.update(
                        self.runner.update_run(
                            run_id,
                            state="needs_decision",
                            reason="checks_not_approved",
                            needs_decision=True,
                        )
                    )
                    return
                run_state.update(
                    self.runner.update_run(
                        run_id,
                        last_completed_node=node_id,
                        last_completed_node_type=node_type,
                        last_completed_port=port,
                        resume_previous=previous,
                        loop_counts=dict(loop_counts),
                    )
                )

            await run_workflow(
                workflow,
                task,
                "text",
                roles=roles,
                ask_role=ask_role,
                github_context=self.github_context,
                dev_action=dev_action,
                approval=owner_approval,
                paid_authorized=paid_authorized,
                emit=event,
                resume_node_id=resume_node_id,
                initial_previous=initial_previous,
                initial_loop_counts=(
                    record.get("loop_counts")
                    if isinstance(record.get("loop_counts"), dict)
                    else None
                ),
                on_step=step_completed,
            )
            final = self.runner.get_run(run_id)
            if final.get("state") not in {"committed", "rejected", "cancelled", "needs_decision"}:
                self.runner.update_run(run_id, state="committed")
        except asyncio.CancelledError:
            with _suppress_all():
                self.runner.update_run(run_id, state="cancelled")
            raise
        except (DevRunnerError, WorkflowRunError, DeveloperError) as exc:
            if cancellation.is_set():
                reason = "cancelled"
            elif isinstance(exc, DeveloperError):
                reason = _cli_reason(exc)
            else:
                reason = str(exc.reason)
            self._record_failure(run_id, reason)
        except Exception:
            # A defect must never leave a run stuck in a working state, where it
            # would block every later run on the same project.
            self._record_failure(run_id, "cancelled" if cancellation.is_set() else "internal_error")

    def _record_failure(self, run_id: str, reason: str) -> None:
        fields: dict[str, object] = {
            "state": (
                "cancelled"
                if reason == "cancelled"
                else "rejected"
                if reason == "rejected"
                else "failed"
            ),
            "reason": reason,
        }
        with _suppress_all():
            if reason == "project_run_active":
                project_id = self.runner.get_run(run_id).get("project_id")
                blocking = self.runner.active_run_for_project(project_id, exclude=run_id)
                if blocking is not None:
                    fields["blocking_run_id"] = blocking
        with _suppress_all():
            self.runner.update_run(run_id, **fields)

    def _needs_repository_decision(
        self,
        run_id: str,
        workflow: Mapping[str, Any],
        task: str,
        projects: list[dict[str, Any]],
        candidates: Sequence[Mapping[str, Any]],
    ) -> None:
        del projects
        names: list[str] = []
        for item in candidates[:5]:
            full_name = item.get("name") or item.get("full_name")
            if isinstance(full_name, str) and full_name not in names:
                names.append(full_name)
        self.runner.update_run(
            run_id,
            state="needs_decision",
            reason="repository_ambiguous",
            decision_message="Which repository? Say e.g. 'fix … in <repo name>'.",
            candidate_repositories=names,
            workflow_id=workflow.get("id"),
            task=task,
        )

    def approve(self, run_id: str, *, confirm: bool) -> bool:
        state = self.runner.get_run(run_id)
        if confirm is not True or state.get("state") != "awaiting_approval":
            return False
        summary = state.get("test_summary")
        if isinstance(summary, dict) and summary.get("passed") is not True:
            return False
        if state.get("review_verdict") not in {None, "approve", "skipped"}:
            return False
        future = self._approvals.get(run_id)
        if future is None or future.done():
            return False
        future.set_result(True)
        return True

    def approve_despite_failures(
        self,
        run_id: str,
        *,
        confirm: bool,
        workflow: Mapping[str, Any],
        projects: list[dict[str, Any]],
        roles: Mapping[str, Mapping[str, object]],
        paid_authorized: bool = False,
    ) -> bool:
        """Resume at the locked approval node after a separate confirmed owner action."""
        if self.is_active(run_id):
            return False
        state = self.runner.get_run(run_id)
        if not confirm or state.get("state") != "needs_decision":
            return False
        errors = validate_workflow(workflow, roles=roles, paid_authorized=paid_authorized)
        if errors:
            return False
        task = state.get("task")
        project_id = state.get("project_id")
        project = next((row for row in projects if row.get("id") == project_id), None)
        approval = next(
            (
                node
                for node in workflow.get("nodes", [])
                if isinstance(node, dict) and node.get("type") == "dev.approval"
            ),
            None,
        )
        if not isinstance(task, str) or project is None or not isinstance(approval, dict):
            return False
        approval_id = approval.get("id")
        if not isinstance(approval_id, str):
            return False
        state.update(
            {
                "workflow_snapshot": workflow,
                "roles_snapshot": roles,
                "paid_authorized": paid_authorized,
                "state": "created",
                "reason": None,
                "approve_despite_failures_confirmed": True,
                "resume_node_id": approval_id,
            }
        )
        self.runner._save(self.runner._run_dir(run_id), state)
        self._tasks[run_id] = asyncio.create_task(
            self._run_with_healing(
                run_id,
                workflow,
                task,
                projects=projects,
                roles=roles,
                paid_authorized=paid_authorized,
                resume_node_id=approval_id,
                initial_previous="Owner confirmed approval despite failed checks.",
                allow_healing=False,
            )
        )
        return True

    def choose_review(self, run_id: str, choice: str) -> bool:
        if choice not in {"skip_review", "wait", "use_fallback"}:
            return False
        if self.runner.get_run(run_id).get("state") != "awaiting_review_choice":
            return False
        future = self._review_choices.get(run_id)
        if future is None or future.done():
            return False
        future.set_result(choice)
        return True

    def reject(self, run_id: str, projects: list[dict[str, Any]] | None = None) -> bool:
        state = self.runner.get_run(run_id)
        if state.get("state") == "needs_decision" and not self.is_active(run_id):
            self.runner.update_run(run_id, state="rejected")
            try:
                self.cleanup(run_id, projects or [])
            except DevRunnerError:
                self.runner.update_run(run_id, cleanup_available=True)
            return True
        if state.get("state") == "interrupted":
            self.runner.update_run(run_id, state="rejected")
            try:
                self.cleanup(run_id, projects or [])
            except DevRunnerError:
                self.runner.update_run(run_id, cleanup_available=True)
            return True
        if state.get("state") != "awaiting_approval":
            return False
        future = self._approvals.get(run_id)
        if future is None or future.done():
            return False
        future.set_result(False)
        return True

    def cancel(self, run_id: str) -> bool:
        cancellation = self._cancel.get(run_id)
        if cancellation is None:
            state = self.runner.get_run(run_id)
            if state.get("state") != "interrupted":
                return False
            self.runner.update_run(run_id, state="cancelled", cleanup_available=True)
            return True
        cancellation.set()
        future = self._approvals.get(run_id)
        if future is not None and not future.done():
            future.set_result(False)
        review_future = self._review_choices.get(run_id)
        if review_future is not None and not review_future.done():
            review_future.set_result("cancel")
        return True

    def cleanup(self, run_id: str, projects: list[dict[str, Any]]) -> bool:
        state = self.runner.get_run(run_id)
        if state.get("state") not in {"rejected", "cancelled", "failed", "interrupted"}:
            return False
        project_id = state.get("project_id")
        project = next((row for row in projects if row.get("id") == project_id), None)
        if project is None:
            return False
        self.runner.cleanup(run_id, project)
        self.runner.update_run(run_id, cleanup_available=False)
        return True

    def get(self, run_id: str, *, include_diff: bool = False) -> dict[str, object]:
        state = self.runner.get_run(run_id)
        result = {
            key: value
            for key, value in state.items()
            if key
            not in {
                "task",
                "prompt",
                "diff",
                "failing_tail",
                "workflow_snapshot",
                "roles_snapshot",
                "resume_previous",
                "loop_counts",
            }
        }
        active = self.is_active(run_id)
        result["active"] = active
        result["retryable"] = not active and (
            state.get("state") in {"interrupted", "needs_decision"}
            or (
                state.get("state") == "failed"
                and classify("failed", state.get("reason")) == "transient"
            )
        )
        if include_diff:
            diff_path = self.runner._run_dir(run_id) / "diff.patch"
            try:
                result["diff"] = diff_path.read_text(encoding="utf-8")[:500_000]
            except (OSError, UnicodeError):
                result["diff"] = ""
        return result

    def list(self) -> list[dict[str, object]]:
        return [
            self.get(str(item["run_id"]))
            for item in self.runner.list_runs()
            if isinstance(item.get("run_id"), str)
        ]


class _suppress_all:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_args: object) -> bool:
        return True
