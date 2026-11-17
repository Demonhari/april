"""Networkless validation and persistence tests for APRIL Brain roles."""

from __future__ import annotations

import json
import sqlite3
import stat
from pathlib import Path

import pytest

from services.brain.config import (
    ALLOWED_PROVIDERS,
    BrainConfigError,
    BrainConfigStore,
    MigrationSeed,
    default_config,
)


def _raw() -> dict[str, object]:
    return default_config().as_dict()


def test_defaults_and_strict_schema(tmp_path: Path) -> None:
    store = BrainConfigStore(tmp_path)
    config = store.load()
    assert config.as_dict() == _raw()
    assert store.validate({**_raw(), "unexpected": True})[0].code == "unknown_field"
    assert store.validate({"schema": 1, "roles": {}})
    assert store.validate(_raw())[0:0] == []


def test_auto_project_requires_enabled_github_connection(tmp_path: Path) -> None:
    raw = _raw()
    workflow = next(row for row in raw["workflows"] if row["id"] == "fix-code")
    workflow["enabled"] = True
    for node in workflow["nodes"]:
        if node["type"] == "dev.worktree_create":
            node["config"]["project_id"] = "auto"
    store = BrainConfigStore(tmp_path)
    assert any(error.code == "github_connection_required" for error in store.validate(raw))
    settings = tmp_path / "data" / "brain" / "github" / "settings.json"
    settings.parent.mkdir(parents=True, mode=0o700)
    settings.write_text('{"enabled":true}', encoding="utf-8")
    settings.chmod(0o600)
    assert not store.validate(raw)


@pytest.mark.parametrize(
    ("role", "provider"),
    [(role, provider) for role, providers in ALLOWED_PROVIDERS.items() for provider in providers],
)
def test_role_provider_allowlists_are_enforced(tmp_path: Path, role: str, provider: str) -> None:
    store = BrainConfigStore(tmp_path, paid_authorized=True)
    raw = _raw()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    role_config = roles[role]
    assert isinstance(role_config, dict)
    role_config["provider"] = provider
    errors = store.validate(raw)
    assert not any(error.code == "provider_not_allowed" for error in errors)
    if provider in {"claude_api", "openai_api"}:
        assert not errors


@pytest.mark.parametrize("provider", ["codex_cli", "claude_code_cli"])
def test_everyday_rejects_cli_lanes(tmp_path: Path, provider: str) -> None:
    raw = _raw()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    assert isinstance(roles["everyday"], dict)
    roles["everyday"]["provider"] = provider
    errors = BrainConfigStore(tmp_path).validate(raw)
    assert any(error.code == "provider_not_allowed" for error in errors)


def test_paid_provider_requires_consent_and_caps(tmp_path: Path) -> None:
    raw = _raw()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    assert isinstance(roles["everyday"], dict)
    roles["everyday"]["provider"] = "claude_api"
    assert any(
        error.code == "paid_consent_required"
        for error in BrainConfigStore(tmp_path, paid_authorized=False).validate(raw)
    )
    assert not BrainConfigStore(tmp_path, paid_authorized=True).validate(raw)


def test_fallback_model_and_daily_limit_validation(tmp_path: Path) -> None:
    raw = _raw()
    roles = raw["roles"]
    assert isinstance(roles, dict)
    everyday = roles["everyday"]
    reviewer = roles["reviewer"]
    assert isinstance(everyday, dict)
    assert isinstance(reviewer, dict)
    everyday.update(model="missing-model", fallback="openai_chatgpt_plan")
    reviewer["daily_limit"] = 51
    store = BrainConfigStore(tmp_path, available_chatgpt_models=["allowed"])
    codes = {error.code for error in store.validate(raw)}
    assert {"model_not_available", "fallback_invalid", "daily_limit_invalid"} <= codes


def test_history_cap_restore_reset_and_private_atomic_files(tmp_path: Path) -> None:
    store = BrainConfigStore(tmp_path)
    store.load()
    for limit in range(20):
        raw = _raw()
        roles = raw["roles"]
        assert isinstance(roles, dict)
        assert isinstance(roles["reviewer"], dict)
        roles["reviewer"]["daily_limit"] = limit
        store.save(raw)
    entries = store.history()
    assert len(entries) == 20
    assert [entry["version"] for entry in entries] == sorted(
        (entry["version"] for entry in entries), reverse=True
    )
    previous_version = entries[1]["version"]
    assert isinstance(previous_version, int)
    restored_version = store.restore(previous_version)
    assert restored_version > previous_version
    reset_version = store.reset()
    assert reset_version > restored_version
    loaded = store.load().as_dict()
    assert {key: value for key, value in loaded.items() if key != "version"} == {
        key: value for key, value in _raw().items() if key != "version"
    }
    paths = [store.path, *[path for _, path in store._history_files()]]
    for path in paths:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(store.history_path.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    ("legacy_provider", "voice_brain", "paid", "expected", "notice"),
    [
        (None, None, False, "openai_chatgpt_plan", None),
        ("openai_chatgpt_plan", "openai_chatgpt_plan", False, "openai_chatgpt_plan", None),
        ("claude_api", "auto", True, "claude_api", "Voice now uses your Everyday brain."),
        (
            "claude_api",
            "codex_cli",
            False,
            "openai_chatgpt_plan",
            "Voice now uses your Everyday brain.",
        ),
        ("codex_cli", "auto", True, "openai_chatgpt_plan", "Voice now uses your Everyday brain."),
    ],
)
def test_legacy_settings_migrate_once(
    tmp_path: Path,
    legacy_provider: str | None,
    voice_brain: str | None,
    paid: bool,
    expected: str,
    notice: str | None,
) -> None:
    store = BrainConfigStore(
        tmp_path,
        paid_authorized=paid,
        migration_seed=MigrationSeed(
            chat_primary=legacy_provider,
            voice_brain=voice_brain,
            model="legacy-model",
        ),
    )
    config = store.load()
    assert config.roles["everyday"].provider == expected
    assert config.roles["everyday"].model == (
        "legacy-model" if expected == "openai_chatgpt_plan" else None
    )
    assert store.consume_notice() == notice
    assert store.consume_notice() is None


def test_save_rejects_invalid_raw_without_overwriting(tmp_path: Path) -> None:
    store = BrainConfigStore(tmp_path)
    original = store.load().as_dict()
    with pytest.raises(BrainConfigError):
        store.save({"schema": 2})
    assert json.loads(store.path.read_text()) == original


def test_first_load_migrates_chat_primary_and_chatgpt_model_from_scheduler_state(
    tmp_path: Path,
) -> None:
    database = tmp_path / "data" / "april.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE scheduler_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO scheduler_state(key, value) VALUES (?, ?)",
            [
                ("assistant.connection.chat_primary", "claude_api"),
                ("assistant.connection.model.openai_chatgpt_plan", "fast-model"),
            ],
        )
    store = BrainConfigStore(tmp_path, paid_authorized=True)
    migrated = store.load()
    assert migrated.roles["everyday"].provider == "claude_api"
    assert migrated.roles["everyday"].model is None


def test_schema_two_projectless_fix_code_migrates_as_disabled_preview(tmp_path: Path) -> None:
    store = BrainConfigStore(tmp_path)
    store.load()
    raw = store._read_json(store.path)
    assert isinstance(raw, dict)
    raw["schema"] = 2
    raw.pop("projects", None)
    for workflow in raw["workflows"]:
        for node in workflow["nodes"]:
            if node["type"] == "dev.worktree_create":
                node["config"] = {}
    store.path.write_text(json.dumps(raw), encoding="utf-8")
    store.path.chmod(0o600)

    loaded = store.load()
    assert loaded.status == "ok"
    fix_code = next(workflow for workflow in loaded.workflows if workflow["id"] == "fix-code")
    assert fix_code["enabled"] is False
    worktree = next(node for node in fix_code["nodes"] if node["type"] == "dev.worktree_create")
    assert worktree["config"] == {}
    migrated_raw = store._read_json(store.path)
    assert isinstance(migrated_raw, dict)
    assert migrated_raw["schema"] == 3


def test_invalid_saved_brain_uses_last_good_without_overwriting_and_can_repair(
    tmp_path: Path,
) -> None:
    store = BrainConfigStore(tmp_path)
    original = store.load().as_dict()
    invalid = json.loads(json.dumps(original))
    invalid["roles"]["everyday"]["provider"] = "codex_cli"
    store.path.write_text(json.dumps(invalid), encoding="utf-8")
    store.path.chmod(0o600)
    invalid_bytes = store.path.read_bytes()

    loaded = store.load()
    assert loaded.status == "needs_repair"
    assert loaded.errors[0].code == "provider_not_allowed"
    assert loaded.errors[0].field == "roles.everyday.provider"
    assert loaded.last_good_version == 1
    assert loaded.roles["everyday"].provider == "openai_chatgpt_plan"
    assert store.path.read_bytes() == invalid_bytes

    restored_version = store.restore(loaded.last_good_version)
    assert restored_version == 2
    assert store.load().status == "ok"
    store.path.write_bytes(invalid_bytes)
    store.path.chmod(0o600)
    assert store.load().status == "needs_repair"
    store.reset()
    assert store.load().status == "ok"


def test_schema_three_legacy_fix_code_graph_migrates_failure_safe_edges(tmp_path: Path) -> None:
    store = BrainConfigStore(tmp_path)
    store.load()
    raw = store._read_json(store.path)
    assert isinstance(raw, dict)
    fix = next(item for item in raw["workflows"] if item["id"] == "fix-code")
    fix["nodes"] = [
        node for node in fix["nodes"] if node["id"] not in {"tests_ok", "needs_decision"}
    ]
    fix["edges"] = [
        {
            "id": edge_id,
            "from": {"node": source, "port": port},
            "to": {"node": target, "port": "in"},
        }
        for edge_id, source, target, port in (
            ("e1", "trigger", "worktree", "out"),
            ("e2", "worktree", "coder", "out"),
            ("e3", "coder", "tests", "out"),
            ("e4", "tests", "reviewer", "out"),
            ("e5", "reviewer", "approved", "out"),
            ("e6", "approved", "diff", "true"),
            ("e7", "approved", "loop", "false"),
            ("e8", "loop", "coder", "repeat"),
            ("e9", "loop", "diff", "done"),
            ("e10", "diff", "approval", "out"),
            ("e11", "approval", "commit", "out"),
            ("e12", "commit", "notify", "out"),
        )
    ]
    store.path.write_text(json.dumps(raw), encoding="utf-8")
    store.path.chmod(0o600)
    loaded = store.load()
    assert loaded.status == "ok"
    migrated_fix = next(item for item in loaded.workflows if item["id"] == "fix-code")
    node_ids = {node["id"] for node in migrated_fix["nodes"]}
    assert {"tests_ok", "needs_decision"} <= node_ids
    edge_pairs = {
        (edge["from"]["node"], edge["to"]["node"], edge["from"]["port"])
        for edge in migrated_fix["edges"]
    }
    assert ("tests_ok", "loop", "false") in edge_pairs
    assert ("loop", "needs_decision", "done") in edge_pairs
