"""End-to-end, networkless Fix Code orchestration tests."""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from services.brain.config import default_config
from services.brain.runs import BrainRunManager
from services.brain.usage import UsageStore
from services.developer.common import DeveloperError


def _repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(path)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["/usr/bin/git", "-C", str(path), "config", "user.name", "APRIL test"], check=True
    )
    subprocess.run(
        ["/usr/bin/git", "-C", str(path), "config", "user.email", "april-test@example.invalid"],
        check=True,
    )
    (path / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["/usr/bin/git", "-C", str(path), "add", "README.md"], check=True)
    subprocess.run(
        ["/usr/bin/git", "-C", str(path), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    return path


def _workflow() -> dict[str, Any]:
    config = default_config().as_dict()
    workflows = config["workflows"]
    workflow = next(row for row in workflows if row["id"] == "fix-code")
    workflow["enabled"] = True
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = "sample"
    return workflow


def _roles() -> dict[str, dict[str, object]]:
    return {name: role.as_dict(name) for name, role in default_config().roles.items()}


class FakeCLI:
    def __init__(self, review: str = '{"verdict":"approve","findings":[]}') -> None:
        self.calls: list[tuple[str, Path, str]] = []
        self.review = review
        self.coder_calls = 0

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
        **kwargs: Any,
    ) -> dict[str, object]:
        del schema
        assert not cancelled.is_set()
        cwd = kwargs["cwd"]
        mode = kwargs["mode"]
        assert isinstance(cwd, Path)
        self.calls.append((name, cwd, mode))
        if name == "codex" and mode == "write_worktree":
            self.coder_calls += 1
            (cwd / f"change-{self.coder_calls}.txt").write_text(
                "owner requested code\n", encoding="utf-8"
            )
            return {"answer": "changed"}
        if mode == "read_only":
            return {"answer": self.review}
        if name == "claude":
            return {"answer": self.review}
        raise AssertionError("unexpected CLI lane or sandbox mode")


async def _wait_for(manager: BrainRunManager, run_id: str, state: str) -> dict[str, object]:
    for _ in range(400):
        run = manager.get(run_id)
        if run.get("state") == state:
            return run
        if run.get("state") in {"failed", "rejected", "cancelled", "committed"}:
            return run
        await asyncio.sleep(0.025)
    raise AssertionError(f"run did not reach {state}")


@pytest.mark.asyncio
async def test_fix_code_workflow_requires_explicit_approval_and_commits_on_run_branch(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    base = subprocess.run(
        ["/usr/bin/git", "-C", str(repo), "rev-parse", "main"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    cli = FakeCLI()
    manager = BrainRunManager(tmp_path / "data", cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    with patch("services.brain.runs.event") as diagnostic:
        run_id = manager.launch(
            _workflow(), "fix the sample file", projects=[project], roles=_roles()
        )
        waiting = await _wait_for(manager, run_id, "awaiting_approval")
        assert waiting["branch"].startswith("april/sample-")
        assert manager.approve(run_id, confirm=False) is False
        assert manager.approve(run_id, confirm=True) is True
        finished = await _wait_for(manager, run_id, "committed")
        assert finished["state"] == "committed"
        assert cli.calls[0][0:3:2] == ("codex", "write_worktree")
        assert any(call[0] == "claude" and call[2] == "read_only" for call in cli.calls)
        assert (
            subprocess.run(
                ["/usr/bin/git", "-C", str(repo), "rev-parse", "main"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            == base
        )
        emitted = json.dumps(diagnostic.call_args_list, default=str)
        assert "fix the sample file" not in emitted
        assert "owner requested code" not in emitted
        assert str(repo) not in emitted


@pytest.mark.asyncio
async def test_reviewer_limit_can_skip_only_review_then_still_requires_commit_approval(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    data = tmp_path / "data"
    UsageStore(data / "brain" / "usage.json").record(
        "claude_code_cli",
        "reviewer",
        success=True,
        rate_limited=False,
        ms=1,
    )
    cli = FakeCLI()
    roles = _roles()
    roles["reviewer"]["daily_limit"] = 1
    manager = BrainRunManager(data, cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=roles)
    run = await _wait_for(manager, run_id, "awaiting_review_choice")
    assert run["review_fallback_available"] is False
    assert manager.choose_review(run_id, "skip_review") is True
    await _wait_for(manager, run_id, "awaiting_approval")
    assert manager.approve(run_id, confirm=True) is True
    assert (await _wait_for(manager, run_id, "committed"))["state"] == "committed"


@pytest.mark.asyncio
async def test_reviewer_limit_uses_only_the_configured_read_only_cli_fallback(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    data = tmp_path / "data"
    UsageStore(data / "brain" / "usage.json").record(
        "claude_code_cli",
        "reviewer",
        success=True,
        rate_limited=False,
        ms=1,
    )
    cli = FakeCLI()
    roles = _roles()
    roles["reviewer"].update(daily_limit=1, fallback="codex_cli")
    manager = BrainRunManager(data, cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=roles)
    run = await _wait_for(manager, run_id, "awaiting_review_choice")
    assert run["review_fallback_available"] is True
    assert manager.choose_review(run_id, "use_fallback") is True
    run = await _wait_for(manager, run_id, "awaiting_approval")
    assert run["review_fallback_used"] is True
    assert run["review_provider"] == "codex_cli"
    assert any(name == "codex" and mode == "read_only" for name, _cwd, mode in cli.calls)
    assert manager.reject(run_id) is True
    assert (await _wait_for(manager, run_id, "rejected"))["state"] == "rejected"


@pytest.mark.asyncio
async def test_unparseable_reviewer_output_is_exposed_for_owner_approval_not_auto_committed(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    cli = FakeCLI("not json")
    manager = BrainRunManager(tmp_path / "data", cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=_roles())
    run = await _wait_for(manager, run_id, "awaiting_approval")
    assert run["review_verdict"] == "unparseable"
    # The invalid JSON is retried once per review pass; the locked graph allows
    # the initial pass plus at most two bounded fix rounds.
    assert len([call for call in cli.calls if call[0] == "claude"]) == 6
    assert cli.coder_calls <= 3
    assert manager.reject(run_id) is True
    rejected = await _wait_for(manager, run_id, "rejected")
    assert rejected["state"] == "rejected"


@pytest.mark.asyncio
async def test_interrupted_run_retries_from_approval_and_requires_new_owner_click(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    data = tmp_path / "data"
    cli = FakeCLI()
    manager = BrainRunManager(data, cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=_roles())
    await _wait_for(manager, run_id, "awaiting_approval")
    task = manager._tasks[run_id]
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    manager.runner.update_run(run_id, state="interrupted", interrupted_from="awaiting_approval")

    restarted = BrainRunManager(data, cli)  # type: ignore[arg-type]
    assert restarted.retry(run_id, _workflow(), projects=[project], roles=_roles()) is True
    await _wait_for(restarted, run_id, "awaiting_approval")
    assert restarted.approve(run_id, confirm=False) is False
    assert restarted.approve(run_id, confirm=True) is True
    assert (await _wait_for(restarted, run_id, "committed"))["state"] == "committed"


@pytest.mark.asyncio
async def test_cli_without_required_sandbox_fails_closed(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")

    class UnsupportedSandboxCLI(FakeCLI):
        def generate(
            self,
            name: str,
            prompt: str,
            schema: dict[str, Any],
            cancelled: threading.Event,
            **kwargs: Any,
        ) -> dict[str, object]:
            del prompt, schema, cancelled, kwargs
            if name == "codex":
                raise DeveloperError("cli_cannot_sandbox")
            raise AssertionError("reviewer must not run after coder sandbox failure")

    cli = UnsupportedSandboxCLI()
    manager = BrainRunManager(tmp_path / "data", cli)  # type: ignore[arg-type]
    project = {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
    }
    run_id = manager.launch(_workflow(), "fix sample", projects=[project], roles=_roles())
    failed = await _wait_for(manager, run_id, "failed")
    assert failed["reason"] == "cli_cannot_sandbox"
    assert not cli.calls
    manager.cleanup(run_id, [project])


@pytest.mark.asyncio
async def test_provider_rate_limit_is_counted_without_storing_cli_output(tmp_path: Path) -> None:
    class RateLimitedCLI:
        def generate(self, *_args: Any, **_kwargs: Any) -> dict[str, object]:
            raise DeveloperError("fixed rate limit", reason="rate_limited")

    manager = BrainRunManager(tmp_path / "data", RateLimitedCLI())  # type: ignore[arg-type]
    with pytest.raises(DeveloperError):
        await manager._generate_cli(
            "claude_code_cli",
            "reviewer",
            "private prompt sentinel",
            {},
            threading.Event(),
            cwd=tmp_path,
            mode="read_only",
        )
    usage = manager.usage.summary()["providers"]["claude_code_cli"]
    assert isinstance(usage, dict)
    assert usage["calls"] == 1
    assert usage["failures"] == 1
    assert usage["rate_limited"] == 1
    assert "private prompt sentinel" not in manager.usage.path.read_text(encoding="utf-8")
