from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from services.brain.dev_runner import DevRunner
from services.brain.worktree_folder import (
    WorktreeFolderError,
    WorktreeFolderStore,
    default_worktree_folder,
    validate_worktree_folder,
)


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(
        ["/usr/bin/git", "init", "--initial-branch=main", str(path)],
        check=True,
        capture_output=True,
    )
    return path


def test_profile_specific_defaults_are_outside_application_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert default_worktree_folder() == tmp_path / "Library/Caches/APRIL/worktrees"
    assert (
        default_worktree_folder(verify_profile=True)
        == tmp_path / "Library/Caches/APRIL-verify/worktrees"
    )


def test_custom_worktree_root_must_be_existing_absolute_and_outside_protected_roots(
    tmp_path: Path,
) -> None:
    home = tmp_path / "Application Support/APRIL/personal-preview"
    repo = _git_repo(tmp_path / "projects/repo")
    good = tmp_path / "Caches/custom-worktrees"
    good.mkdir(parents=True)
    assert (
        validate_worktree_folder(str(good), home=home, projects=[{"repo_path": str(repo)}]) == good
    )
    with pytest.raises(WorktreeFolderError, match="worktree_folder_absolute_required"):
        validate_worktree_folder("relative", home=home, projects=[])
    with pytest.raises(WorktreeFolderError, match="worktree_folder_project_repo"):
        validate_worktree_folder(str(repo), home=home, projects=[{"repo_path": str(repo)}])
    profile_child = home / "data/worktrees"
    profile_child.mkdir(parents=True)
    with pytest.raises(WorktreeFolderError, match="worktree_folder_profile_data"):
        validate_worktree_folder(str(profile_child), home=home, projects=[])
    app = tmp_path / "Applications/APRIL.app"
    app.mkdir(parents=True)
    with pytest.raises(WorktreeFolderError, match="worktree_folder_app_bundle"):
        validate_worktree_folder(str(app), home=home, projects=[], installed_app=app)


def test_worktree_folder_store_is_private_and_verify_locked(tmp_path: Path) -> None:
    home = tmp_path / "profile"
    store = WorktreeFolderStore(home)
    target = tmp_path / "worktrees"
    target.mkdir()
    store.save(target)
    assert store.load() == target
    assert store.path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(WorktreeFolderError, match="worktree_folder_verify_locked"):
        WorktreeFolderStore(home, verify_profile=True).save(target)


def test_recorded_worktree_root_cannot_escape_project_or_profile_validation(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path / "repo")
    runner = DevRunner(tmp_path / "profile" / "data")
    project = {"repo_path": str(repo)}
    escaped = repo / "unowned-worktrees" / "run-12345678"
    assert runner._allowed_worktree_path(escaped, str(escaped.parent), project) is False
