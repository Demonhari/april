"""Networkless strict schema and safety-validator cases for workflow graphs."""

from __future__ import annotations

from copy import deepcopy

import pytest
import stat

from services.brain.config import BrainConfigStore, default_config
from services.brain.graph import default_workflows, validate_workflow


def _voice() -> dict[str, object]:
    return deepcopy(default_workflows()[0])


def _code_graph(*, approval: bool = True, worktree: bool = True) -> dict[str, object]:
    nodes = [
        {"id": "t", "type": "trigger.manual", "config": {}, "position": {"x": 0, "y": 0}},
    ]
    edges: list[dict[str, object]] = []
    prior = "t"
    if worktree:
        nodes.append(
            {"id": "w", "type": "dev.worktree_create", "config": {}, "position": {"x": 1, "y": 0}}
        )
        edges.append(
            {"id": "w-e", "from": {"node": prior, "port": "out"}, "to": {"node": "w", "port": "in"}}
        )
        prior = "w"
    nodes.append(
        {"id": "c", "type": "dev.commit_branch", "config": {}, "position": {"x": 2, "y": 0}}
    )
    if approval:
        nodes.append(
            {"id": "a", "type": "dev.approval", "config": {}, "position": {"x": 2, "y": 1}}
        )
        edges.append(
            {"id": "a-e", "from": {"node": prior, "port": "out"}, "to": {"node": "a", "port": "in"}}
        )
        prior = "a"
    edges.append(
        {"id": "c-e", "from": {"node": prior, "port": "out"}, "to": {"node": "c", "port": "in"}}
    )
    return {
        "id": "test",
        "name": "Test",
        "enabled": True,
        "priority": 1,
        "nodes": nodes,
        "edges": edges,
    }


def _codes(graph: dict[str, object], **kwargs: object) -> set[str]:
    return {error.code for error in validate_workflow(graph, **kwargs)}


def test_default_graphs_are_valid_and_schema_v1_migrates(tmp_path) -> None:
    store = BrainConfigStore(tmp_path)
    assert not store.validate(default_config().as_dict())
    legacy = default_config().as_dict()
    legacy.pop("version")
    legacy.pop("workflows")
    legacy.pop("projects")
    legacy["schema"] = 1
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(__import__("json").dumps(legacy), encoding="utf-8")
    store.path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    migrated = store.load()
    assert migrated.schema == 3 and len(migrated.workflows) == 5
    assert migrated.as_dict()["schema"] == 3


def test_schema_v2_migrates_to_v3_with_empty_projects(tmp_path) -> None:
    store = BrainConfigStore(tmp_path)
    legacy = default_config().as_dict()
    legacy.pop("projects")
    legacy["schema"] = 2
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(__import__("json").dumps(legacy), encoding="utf-8")
    store.path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    migrated = store.load()
    assert migrated.schema == 3
    assert migrated.projects == []


@pytest.mark.parametrize(
    ("graph", "expected"),
    [
        (
            {"id": "x", "name": "x", "enabled": True, "priority": 1, "nodes": [], "edges": []},
            "one_trigger_required",
        ),
        (
            {
                "id": "x",
                "name": "x",
                "enabled": True,
                "priority": 1,
                "nodes": [
                    {
                        "id": "t",
                        "type": "trigger.unknown",
                        "config": {},
                        "position": {"x": 0, "y": 0},
                    }
                ],
                "edges": [],
            },
            "unknown_node_type",
        ),
        (
            {
                "id": "x",
                "name": "x",
                "enabled": True,
                "priority": 1,
                "nodes": [
                    {
                        "id": "t",
                        "type": "trigger.manual",
                        "config": {},
                        "position": {"x": 0, "y": 0},
                    }
                ],
                "edges": [
                    {
                        "id": "e",
                        "from": {"node": "missing", "port": "out"},
                        "to": {"node": "t", "port": "in"},
                    }
                ],
            },
            "dangling_edge",
        ),
    ],
)
def test_basic_graph_validation_errors(graph: dict[str, object], expected: str) -> None:
    assert expected in _codes(graph)


def test_workflow_and_node_extra_fields_are_rejected() -> None:
    assert "workflow_invalid" in _codes({"id": "invalid"})
    graph = _voice()
    graph["nodes"][1]["config"]["untrusted"] = "value"
    assert "invalid_config" in _codes(graph)


def test_port_cycle_loop_and_max_nodes_errors() -> None:
    graph = _voice()
    graph["edges"][0]["from"]["port"] = "wrong"
    assert "port_mismatch" in _codes(graph)
    cycle = {
        "id": "c",
        "name": "c",
        "enabled": True,
        "priority": 1,
        "nodes": [
            {"id": "t", "type": "trigger.manual", "config": {}, "position": {"x": 0, "y": 0}},
            {"id": "m", "type": "logic.merge", "config": {}, "position": {"x": 1, "y": 0}},
        ],
        "edges": [
            {"id": "a", "from": {"node": "t", "port": "out"}, "to": {"node": "m", "port": "in"}},
            {"id": "b", "from": {"node": "m", "port": "out"}, "to": {"node": "m", "port": "in"}},
        ],
    }
    assert "cycle_without_loop" in _codes(cycle)
    loop = _voice()
    loop["nodes"].append(
        {
            "id": "loop",
            "type": "logic.loop",
            "config": {"max_rounds": 4},
            "position": {"x": 0, "y": 0},
        }
    )
    assert "loop_over_limit" in _codes(loop)
    huge = _voice()
    huge["nodes"] = huge["nodes"] * 14
    assert "max_nodes" in _codes(huge)


def test_commit_guards_and_locked_approval() -> None:
    assert "commit_requires_approval" in _codes(_code_graph(approval=False))
    assert "commit_requires_worktree" in _codes(_code_graph(worktree=False))
    graph = _code_graph()
    approval = next(n for n in graph["nodes"] if n["type"] == "dev.approval")
    approval["config"] = {"enabled": False}
    assert "approval_not_removable" in _codes(graph)


def test_voice_provider_and_output_safety() -> None:
    graph = _voice()
    roles = {name: role.as_dict(name) for name, role in default_config().roles.items()}
    graph["nodes"][1]["config"]["role"] = "coder"
    assert "voice_never_cli" in _codes(graph, roles=roles)
    roles["everyday"]["provider"] = "claude_api"
    graph["nodes"][1]["config"]["role"] = "everyday"
    assert "paid_requires_consent" in _codes(graph, roles=roles, paid_authorized=False)
    graph["edges"] = graph["edges"][:1]
    assert "voice_needs_speak" in _codes(graph, roles=roles, paid_authorized=True)


def test_worktree_precedes_coder_role() -> None:
    graph = _voice()
    graph["nodes"][1]["config"]["role"] = "coder"
    roles = {name: role.as_dict(name) for name, role in default_config().roles.items()}
    assert "commit_requires_worktree" in _codes(graph, roles=roles)
