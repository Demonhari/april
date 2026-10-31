"""User review annotations are not authorisations to execute generated code."""

from __future__ import annotations

from pathlib import Path

import pytest

from services.developer.common import DeveloperError
from services.developer.store import Store


def sample_task(store: Store) -> dict[str, object]:
    task = store.create({"brief": "Example proposal"})
    store.approve(task["id"], task["digest"])
    store.finish(task["id"], "review", {"files": []})
    return task


def test_review_annotations_are_persisted_without_changing_task(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    task = sample_task(store)
    task_id = task["id"]
    assert store.get_review_decision(task_id)["decision"] == "unreviewed"

    first = store.record_review_decision(task_id, "needs_changes", "Fix the route names")
    assert first["decision"] == "needs_changes"
    assert first["notes"] == "Fix the route names"
    assert store.get_review_decision(task_id)["decision"] == "needs_changes"
    assert store.get(task_id)["state"] == "review"
    assert store.get(task_id)["result"]["files"] == []

    second = store.record_review_decision(task_id, "reviewed", "Manually inspected")
    assert second["decision"] == "reviewed"
    reopened = Store(tmp_path / "data")
    assert reopened.get_review_decision(task_id)["notes"] == "Manually inspected"
    assert reopened.get_review_decision(task_id)["decision"] == "reviewed"
    assert reopened.get(task_id)["state"] == "review"


def test_review_rejects_unsaved_or_running_tasks(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    task = store.create({"brief": "Unapproved task"})
    with pytest.raises(DeveloperError, match="Only completed"):
        store.record_review_decision(task["id"], "reviewed", "")
    store.approve(task["id"], task["digest"])
    with pytest.raises(DeveloperError, match="Only completed"):
        store.record_review_decision(task["id"], "rejected", "No")
    assert store.get_review_decision(task["id"])["decision"] == "unreviewed"


def test_review_decision_and_notes_are_bounded(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    task = sample_task(store)
    with pytest.raises(DeveloperError, match="Invalid reviewer"):
        store.record_review_decision(task["id"], "deploy", "")
    with pytest.raises(DeveloperError, match="3,000"):
        store.record_review_decision(task["id"], "needs_changes", "x" * 3001)
    with pytest.raises(DeveloperError, match="3,000"):
        store.record_review_decision(task["id"], "reviewed", "🙂" * 1600)
    assert store.get_review_decision(task["id"])["decision"] == "unreviewed"


def test_review_annotation_not_an_execution_permission(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    task = sample_task(store)
    store.record_review_decision(task["id"], "reviewed", "Looks fine for manual inspection")
    record = store.get(task["id"])
    assert record["state"] == "review"
    assert "human_review" in [event["event"] for event in record["events"]]
    assert not any(
        event["event"] == "approved" and "execution" in event["detail"]
        for event in record["events"]
    )
