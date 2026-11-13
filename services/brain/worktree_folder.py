"""Owner-selected, validated root for APRIL-created Git worktrees."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any


class WorktreeFolderError(ValueError):
    """Fixed worktree-folder validation or storage failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def default_worktree_folder(*, verify_profile: bool = False) -> Path:
    """Return the profile-specific cache root for new worktrees."""
    name = "APRIL-verify" if verify_profile else "APRIL"
    return Path.home() / "Library" / "Caches" / name / "worktrees"


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def validate_worktree_folder(
    value: object,
    *,
    home: Path,
    projects: list[dict[str, Any]],
    installed_app: Path | None = None,
) -> Path:
    """Validate an existing owner-selected folder against profile/project roots."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise WorktreeFolderError("worktree_folder_invalid")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        raise WorktreeFolderError("worktree_folder_absolute_required")
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise WorktreeFolderError("worktree_folder_unavailable") from exc
    if not resolved.is_dir() or candidate.is_symlink():
        raise WorktreeFolderError("worktree_folder_unavailable")

    profile_roots = {
        home.resolve(strict=False),
        (home / "data").resolve(strict=False),
        (Path.home() / "Library" / "Application Support" / "APRIL").resolve(strict=False),
        (Path.home() / "Library" / "Application Support" / "APRIL-verify").resolve(strict=False),
    }
    if any(_inside(resolved, root) for root in profile_roots):
        raise WorktreeFolderError("worktree_folder_profile_data")
    bundle = installed_app or Path.home() / "Applications" / "APRIL.app"
    if _inside(resolved, bundle.resolve(strict=False)):
        raise WorktreeFolderError("worktree_folder_app_bundle")
    for project in projects:
        repo_path = project.get("repo_path")
        if not isinstance(repo_path, str):
            continue
        try:
            repo = Path(repo_path).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if _inside(resolved, repo):
            raise WorktreeFolderError("worktree_folder_project_repo")
    return resolved


class WorktreeFolderStore:
    """Persist the selected worktree folder without coupling it to graph versions."""

    def __init__(self, home: Path, *, verify_profile: bool = False) -> None:
        self.home = home
        self.verify_profile = verify_profile
        self.path = home / "data" / "worktree-folder.json"

    def load(self) -> Path:
        if self.verify_profile:
            return default_worktree_folder(verify_profile=True)
        if self.path.is_symlink():
            raise WorktreeFolderError("worktree_folder_unavailable")
        try:
            metadata = self.path.stat()
        except FileNotFoundError:
            return default_worktree_folder()
        except OSError as exc:
            raise WorktreeFolderError("worktree_folder_unavailable") from exc
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise WorktreeFolderError("worktree_folder_unavailable")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise WorktreeFolderError("worktree_folder_unavailable") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("path"), str):
            raise WorktreeFolderError("worktree_folder_unavailable")
        return Path(raw["path"])

    def save(self, folder: Path) -> None:
        if self.verify_profile:
            raise WorktreeFolderError("worktree_folder_verify_locked")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.parent.is_symlink() or self.path.is_symlink():
            raise WorktreeFolderError("worktree_folder_unavailable")
        os.chmod(self.path.parent, 0o700)
        descriptor, temporary = tempfile.mkstemp(prefix=".worktree-folder-", dir=self.path.parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump({"path": str(folder)}, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
