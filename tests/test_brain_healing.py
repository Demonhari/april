"""Bounded self-healing for Fix Code runs: networkless, fake CLIs only."""

from __future__ import annotations

import asyncio
import json
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from services.api.routes.chat import _fix_code_stop_message
from services.brain.dev_runner import DevRunner
from services.brain.engine import (
    ASK_ROLE_TIMEOUT_SECONDS,
    CLI_ROLE_TIMEOUT_SECONDS,
    ask_role_timeout,
    failure_reason,
)
from services.brain.healing import (
    HealingSettings,
    HealingSettingsError,
    HealingStore,
    backoff_seconds,
    classify,
    failure_signature,
    validate_settings,
)
from services.brain.runs import BrainRunManager, _cli_reason
from services.developer.common import DeveloperError
from tests.test_brain_runs import FakeCLI, _failing_test_project, _repo, _roles, _workflow

FAST = {"healing_backoff": lambda _reason, _attempt: 0}


def _project(repo: Path, **extra: object) -> dict[str, object]:
    return {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
        **extra,
    }


async def _settle(manager: BrainRunManager, run_id: str, *states: str) -> dict[str, object]:
    """Wait until the run task (including healing) has finished or reached a state."""
    for _ in range(800):
        run = manager.get(run_id)
        if run.get("state") in states and (
            run.get("state") == "awaiting_approval" or not manager.is_active(run_id)
        ):
            return run
        await asyncio.sleep(0.025)
    raise AssertionError(f"run did not settle in {states}: {manager.get(run_id)}")


class FlakyCoderCLI(FakeCLI):
    """The coder fails with fixed reasons first, then succeeds."""

    def __init__(self, failures: list[str]) -> None:
        super().__init__()
        self.failures = list(failures)

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
        **kwargs: Any,
    ) -> dict[str, object]:
        if name == "codex" and kwargs.get("mode") == "write_worktree" and self.failures:
            reason = self.failures.pop(0)
            self.calls.append((name, kwargs["cwd"], "failed"))
            raise DeveloperError("private provider text sentinel", reason=reason)
        return super().generate(name, prompt, schema, cancelled, **kwargs)


# --- policy -----------------------------------------------------------------


def test_policy_classifies_only_fixed_codes() -> None:
    assert classify("failed", "cli_timeout") == "transient"
    assert classify("failed", "rate_limited") == "transient"
    assert classify("needs_decision", "checks_not_approved") == "code"
    for owner in ("project_run_active", "cli_not_signed_in", "cli_cannot_sandbox", "x"):
        assert classify("failed", owner) == "owner"
    assert classify("cancelled", "cancelled") == "owner"
    assert classify("rejected", "rejected") == "owner"
    assert classify("needs_decision", "repository_ambiguous") == "owner"
    assert backoff_seconds("rate_limited", 2) == 600
    assert backoff_seconds("cli_failed", 3) == 60
    same = failure_signature(["E  assert 1 == 2"], "approve", [])
    assert same == failure_signature(["E  assert 1 == 2"], "approve", [])
    assert same != failure_signature(["E  assert 1 == 3"], "approve", [])


def test_settings_validation_and_private_store(tmp_path: Path) -> None:
    assert validate_settings({}) == HealingSettings()
    for bad, code in (
        ({"max_attempts": 7}, "healing_attempts_invalid"),
        ({"max_attempts": True}, "healing_attempts_invalid"),
        ({"max_minutes": 5}, "healing_minutes_invalid"),
        ({"enabled": "yes"}, "healing_settings_invalid"),
        ({"surprise": 1}, "healing_settings_invalid"),
        ([], "healing_settings_invalid"),
    ):
        with pytest.raises(HealingSettingsError, match=code):
            validate_settings(bad)
    store = HealingStore(tmp_path / "brain" / "healing.json")
    assert store.load() == HealingSettings()
    saved = store.save({"enabled": True, "max_attempts": 5, "max_minutes": 120})
    assert saved.max_attempts == 5
    assert store.load() == saved
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    store.path.chmod(0o644)
    assert store.load() == HealingSettings(), "a widened file is ignored, not trusted"


def test_engine_timeouts_and_reason_passthrough() -> None:
    assert ask_role_timeout("everyday") == ASK_ROLE_TIMEOUT_SECONDS == 120
    assert ask_role_timeout("coder") == ask_role_timeout("reviewer") == CLI_ROLE_TIMEOUT_SECONDS
    assert CLI_ROLE_TIMEOUT_SECONDS > 900, "the CLI's own 900 s limit must fire first"

    class Coded(RuntimeError):
        reason = "project_run_active"

    class Unsafe(RuntimeError):
        reason = "/Users/private/path"

    assert failure_reason(Coded()) == "project_run_active"
    assert failure_reason(Unsafe()) == "provider_unavailable"
    assert failure_reason(KeyError("x")) == "provider_unavailable"
    assert _cli_reason(DeveloperError("secret", reason="cli_timeout")) == "cli_timeout"
    assert _cli_reason(DeveloperError("cli_cannot_sandbox")) == "cli_cannot_sandbox"
    assert _cli_reason(DeveloperError("secret")) == "cli_failed"


# --- runs --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_transient_coder_failure_resumes_at_the_coder_and_reaches_approval(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    cli = FlakyCoderCLI(["cli_timeout"])
    manager = BrainRunManager(tmp_path / "data", cli, **FAST)  # type: ignore[arg-type]
    run_id = manager.launch(_workflow(), "fix sample", projects=[_project(repo)], roles=_roles())
    run = await _settle(manager, run_id, "awaiting_approval")
    assert run["state"] == "awaiting_approval"
    assert run["healing_attempt"] == 1
    attempts = run["healing_attempts"]
    assert isinstance(attempts, list)
    assert attempts[0]["reason"] == "cli_timeout"
    assert attempts[0]["kind"] == "transient"
    # Same worktree and branch: the run resumed, it did not start over.
    worktrees = {call[1] for call in cli.calls if call[0] == "codex"}
    assert len(worktrees) == 1
    assert cli.coder_calls == 1
    record = (tmp_path / "data" / "brain" / "runs" / run_id / "run.json").read_text("utf-8")
    assert "private provider text sentinel" not in record
    manager.cancel(run_id)
    await _settle(manager, run_id, "rejected", "cancelled")


@pytest.mark.asyncio
async def test_check_failures_get_a_diagnosis_then_stop_when_nothing_changes(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    project = _failing_test_project(repo)
    cli = FakeCLI(review='{"answer":"unused"}')
    manager = BrainRunManager(tmp_path / "data", cli, **FAST)  # type: ignore[arg-type]
    run_id = manager.launch(_workflow(), "fix rounds", projects=[project], roles=_roles())
    run = await _settle(manager, run_id, "needs_decision")
    assert run["state"] == "needs_decision"
    assert run["healing_stopped"] == "no_progress"
    assert run["healing_attempt"] == 1
    diagnoses = [call for call in cli.calls if call[0] == "codex" and call[2] == "read_only"]
    assert len(diagnoses) == 1, "one read-only diagnosis before the healing attempt"
    # The base loop ran 3 coder rounds, healing gave 3 fresh rounds with the plan.
    assert cli.coder_calls == 6
    assert any("APRIL self-healing plan" in prompt for prompt in cli.prompts)
    assert manager.reject(run_id, [project]) is True


@pytest.mark.asyncio
async def test_budget_stops_healing_and_a_failed_transient_run_can_be_retried(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    cli = FlakyCoderCLI(["cli_failed", "cli_failed", "cli_failed"])
    manager = BrainRunManager(
        tmp_path / "data",
        cli,  # type: ignore[arg-type]
        healing=HealingSettings(max_attempts=1),
        **FAST,
    )
    workflow = _workflow()
    project = _project(repo)
    run_id = manager.launch(workflow, "fix sample", projects=[project], roles=_roles())
    run = await _settle(manager, run_id, "failed")
    assert run["state"] == "failed"
    assert run["reason"] == "cli_failed"
    assert run["healing_stopped"] == "healing_budget_exhausted"
    assert run["healing_attempt"] == 1
    assert manager.retry(run_id, workflow, projects=[project], roles=_roles()) is True
    run = await _settle(manager, run_id, "awaiting_approval")
    assert run["state"] == "awaiting_approval"
    manager.cancel(run_id)
    await _settle(manager, run_id, "rejected", "cancelled")


@pytest.mark.asyncio
async def test_owner_level_failures_and_scratch_projects_are_never_healed(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    cli = FlakyCoderCLI(["cli_not_signed_in"])
    manager = BrainRunManager(tmp_path / "data", cli, **FAST)  # type: ignore[arg-type]
    run_id = manager.launch(_workflow(), "fix sample", projects=[_project(repo)], roles=_roles())
    run = await _settle(manager, run_id, "failed")
    assert run["reason"] == "cli_not_signed_in"
    assert "healing_attempt" not in run

    scratch_repo = _repo(tmp_path / "scratch")
    scratch = _failing_test_project(scratch_repo)
    scratch["is_scratch"] = True
    cli2 = FakeCLI()
    manager2 = BrainRunManager(tmp_path / "data2", cli2, **FAST)  # type: ignore[arg-type]
    run2 = manager2.launch(_workflow(), "fix rounds", projects=[scratch], roles=_roles())
    settled = await _settle(manager2, run2, "needs_decision")
    assert settled.get("healing_attempt") is None
    assert cli2.coder_calls == 3


@pytest.mark.asyncio
async def test_cancel_during_backoff_stops_without_another_attempt(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    cli = FlakyCoderCLI(["rate_limited"])
    manager = BrainRunManager(
        tmp_path / "data",
        cli,  # type: ignore[arg-type]
        healing_backoff=lambda _reason, _attempt: 30,
    )
    run_id = manager.launch(_workflow(), "fix sample", projects=[_project(repo)], roles=_roles())
    for _ in range(400):
        if manager.get(run_id).get("state") == "healing":
            break
        await asyncio.sleep(0.025)
    assert manager.get(run_id)["state"] == "healing"
    assert manager.cancel(run_id) is True
    run = await _settle(manager, run_id, "cancelled")
    assert run["state"] == "cancelled"
    assert cli.coder_calls == 0


@pytest.mark.asyncio
async def test_project_run_active_names_the_blocking_run(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    project = _project(repo)
    runner = DevRunner(tmp_path / "data")
    blocking_dir = runner._run_dir("blocking")
    runner._save(
        blocking_dir,
        {"run_id": "blocking", "project_id": "sample", "state": "needs_decision", "steps": []},
    )
    cli = FakeCLI()
    manager = BrainRunManager(tmp_path / "data", cli, **FAST)  # type: ignore[arg-type]
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=_roles())
    run = await _settle(manager, run_id, "failed")
    assert run["reason"] == "project_run_active"
    assert run["blocking_run_id"] == "blocking"
    assert "healing_attempt" not in run, "a blocking run needs the owner"
    assert not cli.calls


def test_stop_messages_explain_the_stop_with_fixed_text() -> None:
    assert "self-healing" not in _fix_code_stop_message({"state": "failed", "reason": "x"})
    assert "another Fix-code run" in _fix_code_stop_message(
        {"state": "failed", "reason": "project_run_active"}
    )
    message = _fix_code_stop_message(
        {"state": "needs_decision", "healing_stopped": "no_progress", "healing_attempt": 2}
    )
    assert "after 2 self-healing attempts" in message
    assert "same way" in message
    assert "budget" in _fix_code_stop_message(
        {"state": "needs_decision", "healing_stopped": "healing_budget_exhausted"}
    )


def test_healing_api_round_trip(tmp_path: Path, monkeypatch: Any) -> None:
    from tests.test_brain_api import _client

    client, _events = _client(tmp_path, monkeypatch)
    assert client.get("/brain/healing").json()["settings"] == HealingSettings().as_dict()
    saved = client.put("/brain/healing", json={"enabled": False, "max_attempts": 2})
    assert saved.status_code == 200
    assert saved.json()["settings"]["enabled"] is False
    assert client.get("/brain/healing").json()["settings"]["max_attempts"] == 2
    bad = client.put("/brain/healing", json={"max_attempts": 99})
    assert bad.status_code == 422
    stored = json.loads((tmp_path / "data" / "brain" / "healing.json").read_text("utf-8"))
    assert stored["max_attempts"] == 2


def test_dev_runner_treats_healing_as_working_on_restart(tmp_path: Path) -> None:
    runner = DevRunner(tmp_path / "data")
    runner._save(
        runner._run_dir("run-heal-1"),
        {"run_id": "run-heal-1", "project_id": "p", "state": "healing", "steps": []},
    )
    assert runner.mark_interrupted() == ["run-heal-1"]
    assert runner.get_run("run-heal-1")["interrupted_from"] == "healing"
