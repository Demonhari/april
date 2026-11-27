"""Owner decision 2026-11-27: APRIL's own fixes may land on main automatically.

Real git, networkless: a bare repository stands in for GitHub's origin.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from services.api.routes.chat import _fix_code_committed_message
from services.brain.healing import HealingSettings
from services.brain.projects import validate_project
from services.brain.runs import BrainRunManager
from tests.test_brain_runs import FakeCLI, _repo, _roles, _workflow

NO_HEALING = HealingSettings(enabled=False)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["/usr/bin/git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _origin_and_clone(tmp_path: Path) -> tuple[Path, Path]:
    seed = _repo(tmp_path / "seed")
    (seed / "checks_pass.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    _git(seed, "add", "checks_pass.py")
    _git(seed, "commit", "-q", "-m", "passing check")
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["/usr/bin/git", "init", "--bare", "--initial-branch=main", str(origin)],
        check=True,
        capture_output=True,
    )
    _git(seed, "push", str(origin), "main")
    clone = tmp_path / "april"
    subprocess.run(
        ["/usr/bin/git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True
    )
    _git(clone, "config", "user.name", "APRIL test")
    _git(clone, "config", "user.email", "april-test@example.invalid")
    return origin, clone


def _self_project(clone: Path, *, auto_land: bool = True, **extra: object) -> dict[str, object]:
    return {
        "id": "april",
        "name": "APRIL",
        "repo_path": str(clone),
        "base_branch": "main",
        "test_commands": [[sys.executable, "checks_pass.py"]],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": True,
        "auto_land_main": auto_land,
        **extra,
    }


async def _settle(manager: BrainRunManager, run_id: str, *states: str) -> dict[str, object]:
    for _ in range(800):
        run = manager.get(run_id)
        if run.get("state") in states and (
            run.get("state") == "awaiting_approval" or not manager.is_active(run_id)
        ):
            return run
        await asyncio.sleep(0.025)
    raise AssertionError(f"run did not settle in {states}: {manager.get(run_id)}")


@pytest.mark.asyncio
async def test_approved_self_fix_lands_on_main_without_a_tap(tmp_path: Path) -> None:
    origin, clone = _origin_and_clone(tmp_path)
    before = _git(origin, "rev-parse", "main")
    cli = FakeCLI()
    manager = BrainRunManager(
        tmp_path / "data",
        cli,  # type: ignore[arg-type]
        healing=NO_HEALING,
    )
    run_id = manager.launch(
        _workflow_for("april"), "fix self", projects=[_self_project(clone)], roles=_roles()
    )
    run = await _settle(manager, run_id, "committed", "failed", "needs_decision")
    assert run["state"] == "committed"
    assert run["auto_approved"] is True
    assert run["landed"] is True
    assert run["landed_branch"] == "main"
    after = _git(origin, "rev-parse", "main")
    assert after != before
    assert after == run["landed_commit"]
    # Fast-forward only: the old main is an ancestor, and no merge commit exists.
    _git(origin, "merge-base", "--is-ancestor", before, after)
    assert len(_git(origin, "rev-list", "--parents", "-n", "1", after).split()) == 2
    assert "change-1.txt" in _git(origin, "ls-tree", "--name-only", "main")
    message = _fix_code_committed_message(run, run.get("branch"))
    assert "landed the change on main" in message
    assert "./update.sh" in message


@pytest.mark.asyncio
async def test_main_moved_keeps_the_fix_on_its_branch(tmp_path: Path) -> None:
    origin, clone = _origin_and_clone(tmp_path)
    other = tmp_path / "other"
    subprocess.run(
        ["/usr/bin/git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True
    )
    _git(other, "config", "user.name", "Someone else")
    _git(other, "config", "user.email", "other@example.invalid")

    class MovingMainCLI(FakeCLI):
        def generate(
            self, name: str, prompt: str, schema: dict[str, Any], *a: Any, **k: Any
        ) -> dict[str, object]:
            if name == "codex" and k.get("mode") == "write_worktree" and not self.coder_calls:
                (other / "concurrent.txt").write_text("landed elsewhere\n", encoding="utf-8")
                _git(other, "add", "concurrent.txt")
                _git(other, "commit", "-q", "-m", "concurrent change")
                _git(other, "push", "-q", "origin", "main")
            return super().generate(name, prompt, schema, *a, **k)

    manager = BrainRunManager(
        tmp_path / "data",
        MovingMainCLI(),  # type: ignore[arg-type]
        healing=NO_HEALING,
    )
    run_id = manager.launch(
        _workflow_for("april"), "fix self", projects=[_self_project(clone)], roles=_roles()
    )
    run = await _settle(manager, run_id, "committed", "failed", "needs_decision")
    assert run["state"] == "committed"
    assert run.get("landed") is not True
    assert run["land_failed"] == "main_moved"
    assert _git(origin, "rev-parse", "main") == _git(other, "rev-parse", "HEAD")
    assert "not landed on main: main moved" in _fix_code_committed_message(run, run["branch"])


@pytest.mark.asyncio
async def test_without_opt_in_or_without_approval_nothing_lands(tmp_path: Path) -> None:
    origin, clone = _origin_and_clone(tmp_path)
    before = _git(origin, "rev-parse", "main")
    manager = BrainRunManager(
        tmp_path / "data",
        FakeCLI(),  # type: ignore[arg-type]
        healing=NO_HEALING,
    )
    run_id = manager.launch(
        _workflow_for("april"),
        "fix self",
        projects=[_self_project(clone, auto_land=False)],
        roles=_roles(),
    )
    run = await _settle(manager, run_id, "awaiting_approval")
    assert run["state"] == "awaiting_approval", "no opt-in: the owner still taps"
    manager.cancel(run_id)
    await _settle(manager, run_id, "cancelled", "rejected")

    second = tmp_path / "second"
    second.mkdir()
    origin, clone = _origin_and_clone(second)
    before = _git(origin, "rev-parse", "main")
    rejecting = BrainRunManager(
        tmp_path / "data2",
        FakeCLI('{"verdict":"request_changes","findings":[]}'),  # type: ignore[arg-type]
        healing=NO_HEALING,
    )
    run_id = rejecting.launch(
        _workflow_for("april"), "fix self", projects=[_self_project(clone)], roles=_roles()
    )
    run = await _settle(rejecting, run_id, "needs_decision")
    assert run["state"] == "needs_decision", "a reviewer that did not approve blocks landing"
    assert _git(origin, "rev-parse", "main") == before


@pytest.mark.asyncio
async def test_a_self_project_without_tests_never_lands(tmp_path: Path) -> None:
    origin, clone = _origin_and_clone(tmp_path)
    before = _git(origin, "rev-parse", "main")
    manager = BrainRunManager(
        tmp_path / "data",
        FakeCLI(),  # type: ignore[arg-type]
        healing=NO_HEALING,
    )
    run_id = manager.launch(
        _workflow_for("april"),
        "fix self",
        projects=[_self_project(clone, test_commands=[])],
        roles=_roles(),
    )
    run = await _settle(manager, run_id, "awaiting_approval", "committed")
    assert run["state"] == "awaiting_approval", "no tests ran, so the owner must approve"
    assert _git(origin, "rev-parse", "main") == before
    manager.cancel(run_id)
    await _settle(manager, run_id, "cancelled", "rejected")


def test_auto_land_is_valid_only_for_the_april_self_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo")
    monkeypatch.setattr("services.brain.projects.april_repo_path", lambda: repo)
    row = _self_project(repo)
    valid = validate_project(row, data_dir=tmp_path / "data")
    assert valid.project is not None
    assert valid.project["auto_land_main"] is True
    other = dict(row, id="other", is_self=False)
    invalid = validate_project(other, data_dir=tmp_path / "data")
    assert invalid.project is None
    assert any(problem.code == "auto_land_self_only" for problem in invalid.errors)
    off = validate_project(dict(row, auto_land_main=False), data_dir=tmp_path / "data")
    assert off.project is not None
    assert "auto_land_main" not in off.project


def _workflow_for(project_id: str) -> dict[str, Any]:
    workflow = _workflow()
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = project_id
    return workflow
