from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from services.brain.config import default_config
from services.brain.dev_runner import DevRunnerError
from services.brain.runs import BrainRunManager


class _NeverCLI:
    def generate(self, *_args: Any, **_kwargs: Any) -> dict[str, str]:
        raise AssertionError("auto-resolution tests must stop before provider execution")


class _Catalog:
    def __init__(self, rows: list[dict[str, Any]], *, enabled: bool = True) -> None:
        self.rows = rows
        self.enabled = enabled
        self.materialized = 0

    def settings(self) -> dict[str, object]:
        return {"enabled": self.enabled, "excluded": []}

    def resolve_repos(self, _text: str) -> list[dict[str, Any]]:
        return self.rows

    def materialize_checkout(self, row: dict[str, Any]) -> tuple[Path, str]:
        self.materialized += 1
        if row.get("archived") is True:
            from services.brain.github_catalog import GitHubCatalogError

            raise GitHubCatalogError("repo_archived")
        return Path(str(row["repo_path"])), "local"


def _workflow() -> tuple[dict[str, Any], dict[str, dict[str, object]]]:
    config = default_config()
    workflow = next(row for row in config.workflows if row["id"] == "fix-code")
    workflow["enabled"] = True
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = "auto"
    roles = {name: role.as_dict(name) for name, role in config.roles.items()}
    return workflow, roles


async def _terminal(manager: BrainRunManager, run_id: str) -> dict[str, Any]:
    for _ in range(100):
        value = manager.get(run_id)
        if value.get("state") in {"failed", "needs_decision"}:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError("run did not reach a terminal state")


@pytest.mark.asyncio
async def test_auto_single_match_materializes_and_selects_registered_project(
    tmp_path: Path,
) -> None:
    workflow, roles = _workflow()
    catalog = _Catalog(
        [
            {
                "full_name": "owner/repo",
                "name": "repo",
                "default_branch": "main",
                "archived": False,
                "repo_path": str(tmp_path),
            }
        ]
    )
    registered: list[dict[str, Any]] = []

    def register(project: dict[str, Any]) -> dict[str, Any]:
        registered.append(project)
        return project

    manager = BrainRunManager(
        tmp_path / "profile-data",
        _NeverCLI(),  # type: ignore[arg-type]
        github_catalog=catalog,  # type: ignore[arg-type]
        project_registrar=register,
    )

    def stop_after_materialization(*_args: Any, **_kwargs: Any) -> dict[str, object]:
        raise DevRunnerError("test_stop")

    manager.runner.create_worktree = stop_after_materialization  # type: ignore[method-assign]
    run_id = manager.launch(
        workflow,
        "fix the bug in repo",
        projects=[],
        roles=roles,
    )
    result = await _terminal(manager, run_id)
    assert result["reason"] == "test_stop"
    assert catalog.materialized == 1
    assert registered[0]["source"] == {"kind": "github", "full_name": "owner/repo"}
    assert registered[0]["allow_push"] is False
    assert result["project_id"] == "gh-owner-repo"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "candidate_names"),
    [
        ([], []),
        (
            [
                {"full_name": "one/repo-one", "name": "repo-one"},
                {"full_name": "two/repo-two", "name": "repo-two"},
            ],
            ["repo-one", "repo-two"],
        ),
    ],
)
async def test_auto_zero_or_multiple_matches_stops_for_repository_decision(
    tmp_path: Path, rows: list[dict[str, Any]], candidate_names: list[str]
) -> None:
    workflow, roles = _workflow()
    manager = BrainRunManager(
        tmp_path / "profile-data",
        _NeverCLI(),  # type: ignore[arg-type]
        github_catalog=_Catalog(rows),  # type: ignore[arg-type]
    )
    run_id = manager.launch(workflow, "fix the bug", projects=[], roles=roles)
    result = await _terminal(manager, run_id)
    assert result["state"] == "needs_decision"
    assert result["decision_message"] == "Which repository? Say e.g. 'fix … in <repo name>'."
    assert result["candidate_repositories"] == candidate_names[:5]


@pytest.mark.asyncio
async def test_auto_disabled_archived_and_project_limit_are_fixed_failures(
    tmp_path: Path,
) -> None:
    workflow, roles = _workflow()
    disabled = BrainRunManager(
        tmp_path / "disabled-data",
        _NeverCLI(),  # type: ignore[arg-type]
        github_catalog=_Catalog([], enabled=False),  # type: ignore[arg-type]
    )
    disabled_id = disabled.launch(workflow, "fix", projects=[], roles=roles)
    assert (await _terminal(disabled, disabled_id))["state"] == "needs_decision"

    row = {
        "full_name": "owner/old",
        "name": "old",
        "default_branch": "main",
        "archived": True,
        "repo_path": str(tmp_path),
    }
    archived_catalog = _Catalog([row])
    archived = BrainRunManager(
        tmp_path / "archived-data",
        _NeverCLI(),  # type: ignore[arg-type]
        github_catalog=archived_catalog,  # type: ignore[arg-type]
        project_registrar=lambda project: project,
    )
    archived_id = archived.launch(workflow, "fix old", projects=[], roles=roles)
    assert (await _terminal(archived, archived_id))["reason"] == "repo_archived"

    full_catalog = _Catalog([dict(row, archived=False)])
    limited = BrainRunManager(
        tmp_path / "limited-data",
        _NeverCLI(),  # type: ignore[arg-type]
        github_catalog=full_catalog,  # type: ignore[arg-type]
        project_registrar=lambda project: project,
    )
    projects = [{"id": f"project-{index}", "name": f"Project {index}"} for index in range(100)]
    limited_id = limited.launch(workflow, "fix old", projects=projects, roles=roles)
    assert (await _terminal(limited, limited_id))["reason"] == "project_limit_reached"
    assert full_catalog.materialized == 0
