"""Read-only APRIL proposal review, including historic completed tasks."""

from __future__ import annotations

from pathlib import Path

import pytest

from services.developer.common import DeveloperError, private_dir, write_new
from services.developer.review import review_file, review_summary


def fixture_review(tmp_path: Path) -> tuple[dict[str, object], Path]:
    home = private_dir(tmp_path / "developer")
    task_id = "d" * 32
    preview = private_dir(home / "artifacts" / task_id / "preview")
    write_new(preview, "frontend/index.html", "<h1>New page</h1>\n<p>Hi</p>\n")
    write_new(preview, "backend/api.py", "def tasks():\n    return []\n")
    task: dict[str, object] = {
        "id": task_id,
        "state": "review",
        "payload": {
            "brief": "Build a small task list",
            "frontend": "frontend",
            "backend": "backend",
            "source": {
                "root": "/owner/disposable/repo",
                "files": {"frontend/index.html": "<h1>Old page</h1>\n"},
            },
        },
        "result": {
            "files": ["frontend/index.html", "backend/api.py"],
            "summary": ["Codex backend proposal", "Claude frontend proposal"],
            "plan": {
                "plan": "Separate frontend and backend",
                "api_contract": "GET /api/tasks",
                "frontend_task": "Build HTML",
                "backend_task": "Build API",
            },
            "review": {
                "review": "Check API route names",
                "test_instructions": "Start a local server and test manually",
            },
            "provider_calls": 4,
            "artifact_directory": str(preview.parent),
            "patch_sha256": "f" * 64,
        },
    }
    return task, home


def test_review_summary_is_structured_for_existing_task(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    data = review_summary(task, home)
    assert data["state"] == "review"
    assert data["metrics"]["proposed_files"] == 2
    assert data["metrics"]["provider_calls"] == 4
    assert data["plan"]["api_contract"] == "GET /api/tasks"
    assert data["review"]["test_instructions"] == "Start a local server and test manually"
    assert data["evidence"]["tests"] == "not_run"
    assert data["evidence"]["original_repository_modified"] is False
    assert data["evidence"]["git_committed"] is False
    assert data["evidence"]["deployed"] is False
    paths = [item["path"] for item in data["files"]]
    assert paths == ["backend/api.py", "frontend/index.html"]
    assert [item["owner"] for item in data["files"]] == ["Codex", "Claude"]
    assert all(item["available"] for item in data["files"])


def test_read_selected_file_has_actual_before_after_and_diff(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    changed = review_file(task, home, "frontend/index.html")
    assert changed["change"] == "modified"
    assert changed["owner"] == "Claude"
    assert changed["original"] == "<h1>Old page</h1>\n"
    assert changed["proposed"] == "<h1>New page</h1>\n<p>Hi</p>\n"
    assert "-<h1>Old page</h1>" in changed["diff"]
    assert "+<h1>New page</h1>" in changed["diff"]
    assert changed["added"] == 2
    assert changed["removed"] == 1
    added = review_file(task, home, "backend/api.py")
    assert added["change"] == "new"
    assert added["owner"] == "Codex"
    assert added["original"] == ""
    assert "+def tasks():" in added["diff"]


def test_review_never_reads_unlisted_files_or_paths(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    for path in ("README.md", "../developer.sqlite3", "frontend/../../x", "/etc/passwd"):
        with pytest.raises(DeveloperError):
            review_file(task, home, path)


def test_review_rejects_nonreview_task(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    task["state"] = "running"
    with pytest.raises(DeveloperError, match="completed proposals"):
        review_summary(task, home)


def test_missing_preview_is_explicitly_marked_unavailable(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    preview = home / "artifacts" / ("d" * 32) / "preview"
    (preview / "backend/api.py").unlink()
    data = review_summary(task, home)
    missing = next(item for item in data["files"] if item["path"] == "backend/api.py")
    assert missing["available"] is False
    assert data["evidence"]["missing_artifacts"] == 1
    with pytest.raises(DeveloperError, match="safely"):
        review_file(task, home, "backend/api.py")


def test_symlinked_preview_is_rejected(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    container = home / "artifacts" / ("d" * 32)
    preview = container / "preview"
    moved = container / "original"
    preview.rename(moved)
    preview.symlink_to(moved, target_is_directory=True)
    with pytest.raises(DeveloperError, match="owner-controlled"):
        review_file(task, home, "frontend/index.html")


def test_review_rejects_duplicate_and_malformed_paths(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    result = task["result"]
    assert isinstance(result, dict)
    result["files"] = ["backend/api.py", "backend/api.py"]
    with pytest.raises(DeveloperError, match="duplicate"):
        review_summary(task, home)
    result["files"] = ["frontend/../backend/api.py"]
    with pytest.raises(DeveloperError):
        review_summary(task, home)


def test_missing_metadata_does_not_claim_verification(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    result = task["result"]
    assert isinstance(result, dict)
    result.pop("review")
    result.pop("plan")
    result.pop("provider_calls")
    summary = review_summary(task, home)
    assert summary["plan"]["api_contract"] == ""
    assert summary["review"]["review"] == ""
    assert summary["metrics"]["provider_calls"] == 0
    assert summary["evidence"]["tests"] == "not_run"


def test_empty_original_is_not_mistaken_for_a_new_file(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    payload = task["payload"]
    assert isinstance(payload, dict)
    source = payload["source"]
    assert isinstance(source, dict)
    originals = source["files"]
    assert isinstance(originals, dict)
    originals["backend/api.py"] = ""
    item = review_file(task, home, "backend/api.py")
    assert item["change"] == "modified"
    assert item["original"] == ""
    assert item["diff"].startswith("--- a/backend/api.py\n")


def test_identical_file_proposal_is_described_as_unchanged(tmp_path: Path) -> None:
    task, home = fixture_review(tmp_path)
    payload = task["payload"]
    assert isinstance(payload, dict)
    originals = payload["source"]["files"]
    assert isinstance(originals, dict)
    root = home / "artifacts" / ("d" * 32) / "preview"
    originals["frontend/index.html"] = (root / "frontend/index.html").read_text()
    same = review_file(task, home, "frontend/index.html")
    assert same["change"] == "unchanged"
    assert same["added"] == 0
    assert same["removed"] == 0
    assert same["diff"] == ""
