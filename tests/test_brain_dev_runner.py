"""Real local git tests for bounded worktree operations."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from services.brain.dev_runner import DevRunner, DevRunnerError


def _git(path: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/usr/bin/git", "-C", str(path), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def _repo(path: Path, remote: Path | None = None) -> Path:
    path.mkdir()
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(path)],
        check=True,
        capture_output=True,
    )
    _git(path, "config", "user.name", "APRIL test")
    _git(path, "config", "user.email", "april-test@example.invalid")
    (path / "README.md").write_text("base\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "initial")
    if remote is not None:
        subprocess.run(
            ["/usr/bin/git", "init", "--bare", str(remote)], check=True, capture_output=True
        )
        _git(path, "remote", "add", "origin", str(remote))
        _git(path, "push", "-u", "origin", "main")
    return path


def _project(
    repo: Path,
    *,
    allow_push: bool = False,
    tests: list[list[str]] | None = None,
    is_self: bool = False,
) -> dict[str, object]:
    return {
        "id": "test-project",
        "name": "Test Project",
        "repo_path": str(repo),
        "base_branch": "main",
        "test_commands": tests or [],
        "allow_push": allow_push,
        "is_self": is_self,
    }


def test_worktree_branch_diff_commit_and_cleanup_leave_base_untouched(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    base_before = _git(repo, "rev-parse", "main").stdout.strip()
    runner = DevRunner(tmp_path / "data")
    created = runner.create_worktree(_project(repo), "run-12345678")
    worktree = created["worktree"]
    assert isinstance(worktree, Path)
    branch = str(created["branch"])
    assert branch.startswith("april/test-project-")
    (worktree / "changed.txt").write_text("change\n", encoding="utf-8")
    diff = runner.diff(worktree, "main", "run-12345678")
    assert diff["diff_lines"] > 0
    result = runner.commit(worktree, "APRIL: test change", "run-12345678")
    assert result == {"branch": branch, "pushed": False}
    assert _git(repo, "rev-parse", "main").stdout.strip() == base_before
    assert _git(worktree, "branch", "--show-current").stdout.strip() == branch
    runner.cleanup("run-12345678", _project(repo))
    assert not worktree.exists()


def test_owner_test_argv_runs_and_writes_full_logs_in_run_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    script = repo / "run_tests.py"
    script.write_text("print('TEST_SENTINEL')\n", encoding="utf-8")
    _git(repo, "add", "run_tests.py")
    _git(repo, "commit", "-m", "test helper")
    runner = DevRunner(tmp_path / "data")
    created = runner.create_worktree(
        _project(repo, tests=[[sys.executable, "run_tests.py"]]), "run-87654321"
    )
    worktree = created["worktree"]
    assert isinstance(worktree, Path)
    report = runner.run_tests(
        _project(repo, tests=[[sys.executable, "run_tests.py"]]), worktree, "run-87654321"
    )
    assert report["passed"] is True
    assert (Path(str(created["run_dir"])) / "test-00.log").read_text().find("TEST_SENTINEL") >= 0
    runner.cleanup("run-87654321", _project(repo))


def test_push_is_only_attempted_when_project_allows_it(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    repo = _repo(tmp_path / "repo", remote)
    runner = DevRunner(tmp_path / "data")
    project = _project(repo, allow_push=True)
    created = runner.create_worktree(project, "run-push1234")
    worktree = created["worktree"]
    assert isinstance(worktree, Path)
    (worktree / "pushed.txt").write_text("approved route\n", encoding="utf-8")
    result = runner.commit(worktree, "APRIL: push test", "run-push1234")
    assert result["pushed"] is True
    assert _git(remote, "show-ref", "refs/heads/" + str(created["branch"]))
    runner.cleanup("run-push1234", project)


def test_active_project_and_shell_command_are_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    runner = DevRunner(tmp_path / "data")
    project = _project(repo)
    runner.create_worktree(project, "run-active123")
    with pytest.raises(DevRunnerError, match="project_run_active"):
        runner.create_worktree(project, "run-another123")
    with pytest.raises(DevRunnerError, match="test_command_unsafe"):
        runner.run_tests(
            _project(repo, tests=[["bash", "-c", "echo no"]]),
            runner.worktrees_dir / "run-active123",
            "run-active123",
        )


def test_test_timeout_is_bounded_and_self_project_cannot_run_updater(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo")
    sleep_script = repo / "sleep.py"
    sleep_script.write_text("import time; time.sleep(1)\n", encoding="utf-8")
    _git(repo, "add", "sleep.py")
    _git(repo, "commit", "-m", "add bounded timeout fixture")
    runner = DevRunner(tmp_path / "data")
    created = runner.create_worktree(_project(repo), "run-timeout12")
    worktree = created["worktree"]
    assert isinstance(worktree, Path)
    monkeypatch.setattr("services.brain.dev_runner.TEST_BUDGET_SECONDS", 0.05)
    report = runner.run_tests(
        _project(repo, tests=[[sys.executable, "sleep.py"]]),
        worktree,
        "run-timeout12",
    )
    assert report["passed"] is False
    commands = report["commands"]
    assert isinstance(commands, list)
    assert commands[0]["exit_code"] == 124

    with pytest.raises(DevRunnerError, match="test_command_unsafe"):
        runner.run_tests(
            _project(repo, tests=[["./update.sh"]], is_self=True),
            worktree,
            "run-timeout12",
        )
    runner.cleanup("run-timeout12", _project(repo))


def test_worktree_pytest_uses_per_run_profile_and_cannot_change_owner_inventory(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    (repo / "test_environment.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "def test_isolated_profile():\n"
        "    home = Path(os.environ['APRIL_HOME'])\n"
        "    assert home == Path(os.environ['APRIL_TEST_PROFILE_HOME'])\n"
        "    assert os.environ['PYTHONDONTWRITEBYTECODE'] == '1'\n"
        "    assert '-p no:cacheprovider' in os.environ['PYTEST_ADDOPTS']\n"
        "    assert str(home).endswith('test-profile')\n",
        encoding="utf-8",
    )
    _git(repo, "add", "test_environment.py")
    _git(repo, "commit", "-m", "add environment test")
    runner = DevRunner(tmp_path / "data")
    run_id = "run-isolated123"
    project = _project(repo, tests=[[sys.executable, "-m", "pytest", "-q"]])
    created = runner.create_worktree(project, run_id)
    worktree = created["worktree"]
    assert isinstance(worktree, Path)
    result = runner.run_tests(project, worktree, run_id)
    assert result["passed"] is True
    test_home = runner.run_cache_dir / run_id / "test-profile"
    assert test_home.is_dir()
    assert not (test_home / "logs" / "live.log").exists()
    runner.cleanup(run_id, project)
