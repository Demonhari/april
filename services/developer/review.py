"""Bounded, read-only code review of existing APRIL developer proposals.

Reviewing an artifact never executes it, modifies the original repository,
or grants permission to deploy. Only task-owned paths are eligible.
"""

from __future__ import annotations

import difflib
import os
import re
import stat
from pathlib import Path
from typing import Any

from services.developer.common import DeveloperError, read_text, safe_relative

TASK_ID = re.compile(r"[0-9a-f]{32}")


def _preview_root(task: dict[str, Any], home: Path) -> Path:
    task_id = task.get("id")
    if not isinstance(task_id, str) or TASK_ID.fullmatch(task_id) is None:
        raise DeveloperError("Invalid developer task identifier.")
    base = home / "artifacts"
    root = base / task_id / "preview"
    for directory in (home, base, base / task_id, root):
        try:
            info = directory.lstat()
        except OSError as exc:
            raise DeveloperError("Review artifacts are unavailable on this Mac.") from exc
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise DeveloperError("Review artifacts are not in an owner-controlled directory.")
    return root


def _verified_task(task: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if task.get("state") != "review":
        raise DeveloperError("Only completed proposals can be reviewed.")
    payload = task.get("payload")
    result = task.get("result")
    if not isinstance(payload, dict) or not isinstance(result, dict):
        raise DeveloperError("Review data is invalid.")
    paths = result.get("files")
    if not isinstance(paths, list) or len(paths) > 40:
        raise DeveloperError("Review file list is invalid.")
    for path in paths:
        if not isinstance(path, str) or safe_relative(path) != path:
            raise DeveloperError("Review file path is invalid.")
    if len(set(paths)) != len(paths):
        raise DeveloperError("Review contains duplicate file paths.")
    source = payload.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("files"), dict):
        raise DeveloperError("Original source snapshot is unavailable.")
    return payload, result


def _file_diff(name: str, previous: str, proposed: str, existed: bool) -> tuple[str, int, int]:
    lines = list(
        difflib.unified_diff(
            previous.splitlines(keepends=True),
            proposed.splitlines(keepends=True),
            fromfile="a/" + name if existed else "/dev/null",
            tofile="b/" + name,
            n=3,
        )
    )
    added = sum(1 for line in lines[2:] if line.startswith("+"))
    removed = sum(1 for line in lines[2:] if line.startswith("-"))
    return "".join(lines), added, removed


def _read_proposal(root: Path, name: str) -> str:
    try:
        return read_text(root, name)
    except (OSError, UnicodeError, DeveloperError) as exc:
        raise DeveloperError("Proposed source file cannot be read safely.") from exc


def review_file(task: dict[str, Any], home: Path, path: str) -> dict[str, Any]:
    payload, result = _verified_task(task)
    name = safe_relative(path)
    if name not in result["files"]:
        raise DeveloperError("This file is not part of the reviewed proposal.")
    root = _preview_root(task, home)
    previous = payload["source"]["files"].get(name, "")
    if not isinstance(previous, str):
        raise DeveloperError("Original snapshot file is invalid.")
    proposed = _read_proposal(root, name)
    existed = name in payload["source"]["files"]
    diff, added, removed = _file_diff(name, previous, proposed, existed)
    change = "new" if not existed else "unchanged" if previous == proposed else "modified"
    return {
        "path": name,
        "owner": _owner(name, payload),
        "change": change,
        "added": added,
        "removed": removed,
        "original": previous,
        "proposed": proposed,
        "diff": diff,
    }


def _owner(name: str, payload: dict[str, Any]) -> str:
    for owner in ("frontend", "backend"):
        root = payload.get(owner)
        if isinstance(root, str) and name.startswith(root + "/"):
            return "Claude" if owner == "frontend" else "Codex"
    return "Unassigned"


def review_summary(task: dict[str, Any], home: Path) -> dict[str, Any]:
    """Describe the actual proposal files, including unreadable-artifact warnings."""
    payload, result = _verified_task(task)
    files = []
    for name in sorted(result["files"]):
        try:
            item = review_file(task, home, name)
            metadata = {
                key: item[key] for key in ("path", "owner", "change", "added", "removed")
            }
            metadata["available"] = True
            files.append(metadata)
        except DeveloperError:
            files.append(
                {
                    "path": name,
                    "owner": _owner(name, payload),
                    "change": "unavailable",
                    "added": 0,
                    "removed": 0,
                    "available": False,
                }
            )
    plan = result.get("plan", {})
    review = result.get("review", {})
    summaries = result.get("summary", [])
    if not isinstance(plan, dict):
        plan = {}
    if not isinstance(review, dict):
        review = {}
    if not isinstance(summaries, list):
        summaries = []
    return {
        "task_id": task["id"],
        "state": task["state"],
        "brief": str(payload.get("brief", "")),
        "scope": {
            "repository": str(payload["source"].get("root", "")),
            "frontend": str(payload.get("frontend", "")),
            "backend": str(payload.get("backend", "")),
        },
        "plan": {
            key: str(plan.get(key, ""))
            for key in ("plan", "api_contract", "frontend_task", "backend_task")
        },
        "review": {
            key: str(review.get(key, ""))
            for key in ("review", "test_instructions")
        },
        "agent_summaries": {
            "Codex": str(summaries[0]) if len(summaries) > 0 else "",
            "Claude": str(summaries[1]) if len(summaries) > 1 else "",
        },
        "files": files,
        "metrics": {
            "proposed_files": len(files),
            "additions": sum(item["added"] for item in files),
            "deletions": sum(item["removed"] for item in files),
            "provider_calls": result.get("provider_calls", 0),
        },
        "evidence": {
            "tests": "not_run",
            "original_repository_modified": False,
            "git_committed": False,
            "deployed": False,
            "missing_artifacts": sum(not item["available"] for item in files),
        },
        "artifact_directory": str(result.get("artifact_directory", "")),
        "patch_sha256": str(result.get("patch_sha256", "")),
    }
