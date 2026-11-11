"""Networkless project registry validation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from services.brain.projects import validate_project


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _repo(path: Path) -> Path:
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
    return path


def _project(path: Path, **overrides: object) -> dict[str, object]:
    return {
        "id": "sample",
        "name": "Sample",
        "repo_path": str(path),
        "base_branch": "main",
        "test_commands": [],
        "allow_push": False,
        "max_parallel_runs": 1,
        "is_self": False,
        **overrides,
    }


def test_project_requires_existing_git_root_and_owner_private_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    valid = validate_project(_project(repo), data_dir=tmp_path / "april-data")
    assert valid.errors == ()
    assert valid.project is not None
    assert valid.project["repo_path"] == str(repo.resolve())
    assert "project_not_git" in {
        p.code
        for p in validate_project(_project(tmp_path), data_dir=tmp_path / "april-data").errors
    }
    data_nested = tmp_path / "april-data" / "nested"
    data_nested.mkdir(parents=True)
    assert "project_path_denied" in {
        p.code
        for p in validate_project(
            _project(repo, repo_path=str(data_nested)),
            data_dir=tmp_path / "april-data",
            verify_git=False,
        ).errors
    }
    bundle = tmp_path / "APRIL.app"
    bundle.mkdir()
    assert "project_path_denied" in {
        p.code
        for p in validate_project(
            _project(repo, repo_path=str(bundle)),
            data_dir=tmp_path / "april-data",
            installed_bundle=bundle,
            verify_git=False,
        ).errors
    }


@pytest.mark.parametrize(
    ("commands", "expected"),
    [
        ([["pytest", "-q"]] * 11, "test_commands_invalid"),
        ([["bash", "-c", "echo unsafe"]], "test_command_unsafe"),
        ([["pytest"] * 21], "test_command_invalid"),
        (["pytest -q"], "test_command_invalid"),
        ([["python", "-c", "import os"]], "test_command_unsafe"),
    ],
)
def test_test_commands_are_bounded_argv_only(
    tmp_path: Path, commands: object, expected: str
) -> None:
    repo = _repo(tmp_path / "repo")
    result = validate_project(
        _project(repo, test_commands=commands), data_dir=tmp_path / "april-data"
    )
    assert expected in {problem.code for problem in result.errors}


def test_self_flag_is_only_valid_for_fixed_april_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo")
    monkeypatch.setattr("services.brain.projects.april_repo_path", lambda: repo)
    valid = validate_project(_project(repo, is_self=True), data_dir=tmp_path / "data")
    assert valid.project is not None
    assert valid.project["is_self"] is True
    invalid = validate_project(
        _project(repo, is_self=False, id="april-self"), data_dir=tmp_path / "data"
    )
    assert invalid.project is not None
    assert invalid.project["is_self"] is False
    unsafe = validate_project(
        _project(repo, is_self=True, test_commands=[["make", "install"]]),
        data_dir=tmp_path / "data",
    )
    assert "self_install_forbidden" in {problem.code for problem in unsafe.errors}


def test_scratch_projects_are_accepted_only_by_explicit_verify_validator(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path / "repo")
    project = _project(repo, is_scratch=True)
    normal = validate_project(project, data_dir=tmp_path / "data")
    assert "unknown_field" in {problem.code for problem in normal.errors}
    verify = validate_project(
        project, data_dir=tmp_path / "data", allow_scratch=True
    )
    assert verify.errors == ()
    assert verify.project is not None
    assert verify.project["is_scratch"] is True
