"""Owner-private APRIL Brain roles configuration and version history."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.brain.graph import default_workflows, upgrade_legacy_fix_code, validate_workflow

ROLE_ORDER = ("everyday", "deep_thinker", "coder", "reviewer")
ALLOWED_PROVIDERS: dict[str, tuple[str, ...]] = {
    "everyday": ("openai_chatgpt_plan", "claude_api", "openai_api"),
    "deep_thinker": (
        "openai_chatgpt_plan",
        "claude_code_cli",
        "codex_cli",
        "claude_api",
        "openai_api",
    ),
    "coder": ("codex_cli", "claude_code_cli"),
    "reviewer": ("claude_code_cli", "codex_cli", "openai_chatgpt_plan"),
}
PAID_PROVIDERS = frozenset({"claude_api", "openai_api"})
CHATGPT_PROVIDER = "openai_chatgpt_plan"
VOICE_EVERYDAY_NOTICE = "Voice now uses your Everyday brain."
LOCKED_RULES = (
    "No paid API without owner consent and configured spend caps.",
    "Voice never uses CLI provider lanes.",
    "Code changes run in a worktree on a branch.",
    "Owner approval is required before any commit, unless APRIL's own repo opts into auto-land.",
    "APRIL never reinstalls itself.",
    "The permission engine overrides every workflow.",
    "APRIL never silently switches to a provider the owner did not choose.",
)
MAX_HISTORY = 20
_BRAIN_LOCK = threading.RLock()
_HISTORY_PATTERN = re.compile(r"^brain-v([0-9]{8})\.json$")
_PROJECT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_UNSAFE_ARG_PATTERN = re.compile(r"[\x00-\x1f;&|<>\x60$]")
_ROLE_FIELDS = {
    "everyday": frozenset({"provider", "model", "fallback"}),
    "deep_thinker": frozenset({"provider", "model", "fallback"}),
    "coder": frozenset({"provider", "fallback"}),
    "reviewer": frozenset({"provider", "daily_limit", "fallback"}),
}
BRAIN_ERROR_CODES = frozenset(
    {
        "schema_invalid",
        "field_missing",
        "unknown_field",
        "provider_invalid",
        "provider_not_allowed",
        "paid_consent_required",
        "model_invalid",
        "model_not_available",
        "fallback_invalid",
        "daily_limit_invalid",
        "roles_invalid",
        "workflows_invalid",
        "workflow_invalid",
        "one_trigger_required",
        "unknown_node_type",
        "dangling_edge",
        "port_mismatch",
        "cycle_without_loop",
        "loop_over_limit",
        "commit_requires_approval",
        "commit_requires_worktree",
        "voice_never_cli",
        "voice_needs_speak",
        "paid_requires_consent",
        "max_nodes",
        "approval_not_removable",
        "invalid_config",
        "projects_invalid",
        "project_invalid",
        "project_id_invalid",
        "project_name_invalid",
        "project_path_invalid",
        "project_commands_invalid",
        "project_command_unsafe",
        "project_source_invalid",
        "github_connection_required",
    }
)


@dataclass(frozen=True, slots=True)
class BrainValidationError:
    field: str
    code: str
    node_ids: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"field": self.field, "code": self.code}
        if self.node_ids:
            result["node_ids"] = list(self.node_ids)
        return result


@dataclass(frozen=True, slots=True)
class RoleConfig:
    provider: str
    fallback: str
    model: str | None = None
    daily_limit: int | None = None

    def as_dict(self, role: str) -> dict[str, object]:
        value: dict[str, object] = {"provider": self.provider}
        if role in {"everyday", "deep_thinker"}:
            value["model"] = self.model
        if role == "reviewer":
            value["daily_limit"] = self.daily_limit
        value["fallback"] = self.fallback
        return value


@dataclass(frozen=True, slots=True)
class BrainConfig:
    schema: int
    roles: dict[str, RoleConfig]
    workflows: list[dict[str, object]]
    projects: list[dict[str, object]]
    version: int = 1
    status: str = "ok"
    errors: tuple[BrainValidationError, ...] = ()
    last_good_version: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "roles": {name: self.roles[name].as_dict(name) for name in ROLE_ORDER},
            "workflows": self.workflows,
            "projects": self.projects,
        }


@dataclass(frozen=True, slots=True)
class MigrationSeed:
    chat_primary: str | None = None
    voice_brain: str | None = None
    model: str | None = None


class BrainConfigError(ValueError):
    """Fixed, safe configuration failure."""

    def __init__(self, errors: Sequence[BrainValidationError]) -> None:
        self.errors = tuple(errors)
        super().__init__("brain_config_invalid")


class BrainConfigStorageError(OSError):
    """Owner-private Brain configuration could not be read or written."""


class BrainConfigInvalidJSONError(BrainConfigStorageError):
    """The owner-private Brain file exists but does not contain valid JSON."""


def default_config() -> BrainConfig:
    return BrainConfig(
        schema=3,
        roles={
            "everyday": RoleConfig(CHATGPT_PROVIDER, "ask"),
            "deep_thinker": RoleConfig(CHATGPT_PROVIDER, "ask"),
            "coder": RoleConfig("codex_cli", "ask"),
            "reviewer": RoleConfig("claude_code_cli", "ask", daily_limit=5),
        },
        workflows=default_workflows(),
        projects=[],
    )


def _default_raw() -> dict[str, object]:
    return default_config().as_dict()


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise BrainConfigStorageError("Unsafe brain configuration path.")
    os.chmod(path.parent, 0o700)
    fd, temporary = tempfile.mkstemp(prefix=".brain-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class BrainConfigStore:
    """Strict Brain config persistence, migration, and bounded history."""

    def __init__(
        self,
        home: Path,
        *,
        database_path: Path | None = None,
        paid_authorized: bool | Callable[[], bool] = False,
        available_chatgpt_models: Sequence[str] | None = None,
        migration_seed: MigrationSeed | Callable[[], MigrationSeed] | None = None,
        atomic_writer: Callable[[Path, bytes], None] | None = None,
    ) -> None:
        self.path = home / "data" / "brain.json"
        self.history_path = home / "data" / "history"
        self.notice_path = home / "data" / "brain-notice.json"
        self.database_path = database_path or home / "data" / "april.db"
        self._paid_authorized = paid_authorized
        self._models = (
            tuple(available_chatgpt_models) if available_chatgpt_models is not None else None
        )
        self._migration_seed = migration_seed
        self._atomic_writer = atomic_writer or _atomic_write
        self._lock = _BRAIN_LOCK

    def _paid_ok(self) -> bool:
        authorized = (
            self._paid_authorized() if callable(self._paid_authorized) else self._paid_authorized
        )
        return bool(authorized)

    def _github_enabled(self) -> bool:
        path = self.path.parent / "brain" / "github" / "settings.json"
        try:
            info = path.stat(follow_symlinks=False)
            if path.is_symlink() or not path.is_file() or info.st_mode & 0o077:
                return False
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return False
        return isinstance(value, dict) and value.get("enabled") is True

    def _read_json(self, path: Path) -> object | None:
        if path.is_symlink():
            raise BrainConfigStorageError("Unsafe brain configuration path.")
        try:
            info = path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise BrainConfigStorageError("Brain configuration could not be read.") from exc
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise BrainConfigStorageError("Brain configuration must be owner-only.")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise BrainConfigInvalidJSONError("Brain configuration is not valid JSON.") from exc
        except OSError as exc:
            raise BrainConfigStorageError("Brain configuration could not be read.") from exc

    def _legacy(self) -> MigrationSeed:
        seed = self._migration_seed
        if callable(seed):
            return seed()
        if seed is not None:
            return seed
        values: dict[str, str | None] = {}
        database = self.database_path
        if database.is_file() and not database.is_symlink():
            try:
                with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as conn:
                    for key in ("assistant.connection.chat_primary",):
                        row = conn.execute(
                            "SELECT value FROM scheduler_state WHERE key=?", (key,)
                        ).fetchone()
                        values[key] = str(row[0]) if row and row[0] is not None else None
                    model_key = "assistant.connection.model.openai_chatgpt_plan"
                    row = conn.execute(
                        "SELECT value FROM scheduler_state WHERE key=?", (model_key,)
                    ).fetchone()
                    values[model_key] = str(row[0]) if row and row[0] is not None else None
            except sqlite3.Error:
                pass
        voice_brain: str | None = None
        legacy_path = self.path.parent / "conversation_mode.json"
        raw = self._read_json(legacy_path)
        if isinstance(raw, dict) and raw.get("version") == 1:
            value = raw.get("voice_brain")
            voice_brain = value if isinstance(value, str) else None
        return MigrationSeed(
            chat_primary=values.get("assistant.connection.chat_primary"),
            voice_brain=voice_brain,
            model=values.get("assistant.connection.model.openai_chatgpt_plan"),
        )

    def validate(self, raw: object) -> list[BrainValidationError]:
        errors: list[BrainValidationError] = []
        if not isinstance(raw, dict):
            return [BrainValidationError("", "schema_invalid")]
        schema = raw.get("schema")
        allowed_keys = (
            {"schema", "roles"}
            if schema == 1
            else {"schema", "version", "roles", "workflows"}
            if schema == 2
            else {"schema", "version", "roles", "workflows", "projects"}
        )
        for key in raw:
            if key not in allowed_keys:
                errors.append(BrainValidationError(str(key)[:80], "unknown_field"))
        if type(schema) is not int or schema not in {1, 2, 3}:
            errors.append(BrainValidationError("schema", "schema_invalid"))
        if schema in {2, 3} and (type(raw.get("version")) is not int or raw.get("version", 0) < 1):
            errors.append(BrainValidationError("version", "schema_invalid"))
        roles = raw.get("roles")
        if not isinstance(roles, dict):
            errors.append(BrainValidationError("roles", "roles_invalid"))
            return errors
        for role in ROLE_ORDER:
            if role not in roles:
                errors.append(BrainValidationError(f"roles.{role}", "field_missing"))
        for role in roles:
            if role not in _ROLE_FIELDS:
                errors.append(BrainValidationError(f"roles.{str(role)[:64]}", "unknown_field"))
        for role in ROLE_ORDER:
            value = roles.get(role)
            if value is None:
                continue
            field = f"roles.{role}"
            if not isinstance(value, dict):
                errors.append(BrainValidationError(field, "schema_invalid"))
                continue
            expected = _ROLE_FIELDS[role]
            for key in value:
                if key not in expected:
                    errors.append(BrainValidationError(f"{field}.{str(key)[:64]}", "unknown_field"))
            for key in expected:
                if key not in value:
                    errors.append(BrainValidationError(f"{field}.{key}", "field_missing"))
            provider = value.get("provider")
            allowed = ALLOWED_PROVIDERS[role]
            if not isinstance(provider, str):
                errors.append(BrainValidationError(f"{field}.provider", "provider_invalid"))
            elif provider not in allowed:
                errors.append(BrainValidationError(f"{field}.provider", "provider_not_allowed"))
            elif provider in PAID_PROVIDERS and not self._paid_ok():
                errors.append(BrainValidationError(f"{field}.provider", "paid_consent_required"))
            fallback = value.get("fallback")
            if (
                not isinstance(fallback, str)
                or fallback not in {"ask", "none", *allowed}
                or fallback == provider
            ):
                errors.append(BrainValidationError(f"{field}.fallback", "fallback_invalid"))
            elif fallback in PAID_PROVIDERS and not self._paid_ok():
                errors.append(BrainValidationError(f"{field}.fallback", "paid_consent_required"))
            if "model" in expected:
                model = value.get("model")
                if (
                    model is not None
                    and (not isinstance(model, str) or not model or len(model) > 128)
                ) or (model is not None and provider != CHATGPT_PROVIDER):
                    errors.append(BrainValidationError(f"{field}.model", "model_invalid"))
                elif (
                    model is not None
                    and provider == CHATGPT_PROVIDER
                    and self._models is not None
                    and model not in self._models
                ):
                    errors.append(BrainValidationError(f"{field}.model", "model_not_available"))
            if role == "reviewer":
                limit = value.get("daily_limit")
                if type(limit) is not int or not 0 <= limit <= 50:
                    errors.append(
                        BrainValidationError(f"{field}.daily_limit", "daily_limit_invalid")
                    )
        if schema in {2, 3}:
            workflows = raw.get("workflows")
            if not isinstance(workflows, list):
                errors.append(BrainValidationError("workflows", "workflows_invalid"))
            else:
                role_rows = {
                    name: value for name, value in roles.items() if isinstance(value, dict)
                }
                seen_ids: set[str] = set()
                for index, workflow in enumerate(workflows):
                    if not isinstance(workflow, dict):
                        errors.append(
                            BrainValidationError(f"workflows.{index}", "workflow_invalid")
                        )
                        continue
                    workflow_id = workflow.get("id")
                    if (
                        not isinstance(workflow_id, str)
                        or not workflow_id
                        or len(workflow_id) > 64
                        or workflow_id in seen_ids
                    ):
                        errors.append(
                            BrainValidationError(f"workflows.{index}.id", "workflow_invalid")
                        )
                    else:
                        seen_ids.add(workflow_id)
                    if (
                        not isinstance(workflow.get("name"), str)
                        or not workflow.get("name")
                        or len(workflow["name"]) > 100
                    ):
                        errors.append(
                            BrainValidationError(f"workflows.{index}.name", "workflow_invalid")
                        )
                    priority = workflow.get("priority")
                    if (
                        type(workflow.get("enabled")) is not bool
                        or type(priority) is not int
                        or not 0 <= priority <= 10_000
                    ):
                        errors.append(
                            BrainValidationError(f"workflows.{index}", "workflow_invalid")
                        )
                    graph_errors = validate_workflow(
                        workflow,
                        roles=role_rows if workflow.get("enabled") is True else {},
                        paid_authorized=self._paid_ok(),
                    )
                    for graph_error in graph_errors:
                        errors.append(
                            BrainValidationError(
                                f"workflows.{index}", graph_error.code, graph_error.node_ids
                            )
                        )
        if schema == 3:
            projects = raw.get("projects")
            project_ids: set[str] = set()
            if not isinstance(projects, list) or len(projects) > 100:
                errors.append(BrainValidationError("projects", "projects_invalid"))
            else:
                seen_project_ids: set[str] = set()
                project_fields = {
                    "id",
                    "name",
                    "repo_path",
                    "base_branch",
                    "test_commands",
                    "allow_push",
                    "max_parallel_runs",
                    "is_self",
                }
                for index, project in enumerate(projects):
                    field = f"projects.{index}"
                    verify_scratch = (
                        os.environ.get("APRIL_PROFILE") == "verify"
                        and isinstance(project, dict)
                        and "is_scratch" in project
                    )
                    allowed_project_fields = project_fields | (
                        {"is_scratch"} if verify_scratch else set()
                    )
                    if isinstance(project, dict) and "source" in project:
                        allowed_project_fields.add("source")
                    if not isinstance(project, dict) or set(project) != allowed_project_fields:
                        errors.append(BrainValidationError(field, "project_invalid"))
                        continue
                    project_id = project.get("id")
                    if (
                        not isinstance(project_id, str)
                        or not _PROJECT_ID_PATTERN.fullmatch(project_id)
                        or project_id in seen_project_ids
                    ):
                        errors.append(BrainValidationError(f"{field}.id", "project_id_invalid"))
                    else:
                        seen_project_ids.add(project_id)
                        project_ids.add(project_id)
                    if (
                        not isinstance(project.get("name"), str)
                        or not project["name"].strip()
                        or len(project["name"]) > 100
                    ):
                        errors.append(BrainValidationError(f"{field}.name", "project_name_invalid"))
                    path = project.get("repo_path")
                    if not isinstance(path, str) or not Path(path).is_absolute():
                        errors.append(
                            BrainValidationError(f"{field}.repo_path", "project_path_invalid")
                        )
                    branch = project.get("base_branch")
                    if (
                        not isinstance(branch, str)
                        or not branch
                        or len(branch) > 128
                        or branch.startswith("-")
                        or ".." in branch.split("/")
                    ):
                        errors.append(
                            BrainValidationError(f"{field}.base_branch", "project_invalid")
                        )
                    commands = project.get("test_commands")
                    if not isinstance(commands, list) or len(commands) > 10:
                        errors.append(
                            BrainValidationError(
                                f"{field}.test_commands", "project_commands_invalid"
                            )
                        )
                    else:
                        for command_index, argv in enumerate(commands):
                            invalid_argv = not isinstance(argv, list) or not 1 <= len(argv) <= 20
                            if not invalid_argv:
                                invalid_argv = not all(
                                    isinstance(arg, str) and arg and len(arg) <= 2048
                                    for arg in argv
                                )
                            if not invalid_argv:
                                invalid_argv = (
                                    any(_UNSAFE_ARG_PATTERN.search(arg) for arg in argv)
                                    or Path(argv[0]).name
                                    in {"sh", "bash", "zsh", "fish", "osascript"}
                                    or "-c" in argv[1:]
                                )
                            if invalid_argv:
                                errors.append(
                                    BrainValidationError(
                                        f"{field}.test_commands.{command_index}",
                                        "project_command_unsafe",
                                    )
                                )
                    if type(project.get("allow_push")) is not bool:
                        errors.append(
                            BrainValidationError(f"{field}.allow_push", "project_invalid")
                        )
                    if (
                        type(project.get("max_parallel_runs")) is not int
                        or project.get("max_parallel_runs") != 1
                    ):
                        errors.append(
                            BrainValidationError(f"{field}.max_parallel_runs", "project_invalid")
                        )
                    if type(project.get("is_self")) is not bool:
                        errors.append(BrainValidationError(f"{field}.is_self", "project_invalid"))
                    if all(key in project for key in project_fields):
                        from services.brain.projects import validate_project

                        project_validation = validate_project(
                            project,
                            data_dir=self.path.parent,
                            verify_git=True,
                            allow_scratch=os.environ.get("APRIL_PROFILE") == "verify",
                        )
                        errors.extend(
                            BrainValidationError(
                                f"{field}.{problem.field}" if problem.field else field,
                                problem.code,
                            )
                            for problem in project_validation.errors
                        )
            workflows = raw.get("workflows")
            for workflow_index, workflow in enumerate(
                workflows if isinstance(workflows, list) else []
            ):
                if not isinstance(workflow, dict) or workflow.get("enabled") is not True:
                    continue
                for node in workflow.get("nodes", []):
                    if not isinstance(node, dict) or node.get("type") != "dev.worktree_create":
                        continue
                    node_config = node.get("config")
                    selected_id = (
                        node_config.get("project_id") if isinstance(node_config, dict) else None
                    )
                    if selected_id == "auto" and self._github_enabled():
                        continue
                    if selected_id == "auto":
                        errors.append(
                            BrainValidationError(
                                f"workflows.{workflow_index}.project_id",
                                "github_connection_required",
                                (str(node.get("id", ""))[:64],),
                            )
                        )
                    elif selected_id not in project_ids:
                        errors.append(
                            BrainValidationError(
                                f"workflows.{workflow_index}.project_id",
                                "project_required",
                                (str(node.get("id", ""))[:64],),
                            )
                        )
        return errors

    def _parse(self, raw: object) -> BrainConfig:
        errors = self.validate(raw)
        if errors:
            raise BrainConfigError(errors)
        assert isinstance(raw, dict)
        assert isinstance(raw["roles"], dict)
        roles_raw = raw["roles"]
        roles: dict[str, RoleConfig] = {}
        for role in ROLE_ORDER:
            value = roles_raw[role]
            roles[role] = RoleConfig(
                provider=value["provider"],
                fallback=value["fallback"],
                model=value.get("model"),
                daily_limit=value.get("daily_limit"),
            )
        workflows_raw = raw.get("workflows") if raw.get("schema") in {2, 3} else default_workflows()
        assert isinstance(workflows_raw, list)
        workflows = json.loads(json.dumps(workflows_raw))
        return BrainConfig(
            schema=3,
            version=raw.get("version", 1) if raw.get("schema") in {2, 3} else 1,
            roles=roles,
            workflows=workflows,
            projects=raw.get("projects", []) if raw.get("schema") == 3 else [],
        )

    def _migration_config(self) -> BrainConfig:
        seed = self._legacy()
        config = default_config()
        provider = seed.chat_primary
        if provider not in ALLOWED_PROVIDERS["everyday"]:
            provider = "openai_chatgpt_plan"
        if provider in PAID_PROVIDERS and not self._paid_ok():
            provider = "openai_chatgpt_plan"
        model = seed.model if provider == CHATGPT_PROVIDER else None
        roles = dict(config.roles)
        roles["everyday"] = RoleConfig(provider, "ask", model=model)
        migrated = BrainConfig(schema=3, roles=roles, workflows=default_workflows(), projects=[])
        if seed.voice_brain in {"codex_cli", "auto"}:
            self._atomic_writer(
                self.notice_path,
                json.dumps({"notice": "voice_everyday"}, separators=(",", ":")).encode(),
            )
        return migrated

    def _history_files(self) -> list[tuple[int, Path]]:
        if not self.history_path.exists():
            return []
        if self.history_path.is_symlink():
            raise BrainConfigStorageError("Unsafe brain history path.")
        try:
            directory_info = self.history_path.stat()
        except OSError as exc:
            raise BrainConfigStorageError("Brain history could not be read.") from exc
        if not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_mode & 0o077:
            raise BrainConfigStorageError("Brain history must be owner-only.")
        files: list[tuple[int, Path]] = []
        for path in self.history_path.iterdir():
            match = _HISTORY_PATTERN.fullmatch(path.name)
            if match:
                files.append((int(match.group(1)), path))
        return sorted(files)

    def _next_version(self) -> int:
        files = self._history_files()
        return (files[-1][0] if files else 0) + 1

    def _save_validated(self, config: BrainConfig) -> int:
        version = self._next_version()
        config = BrainConfig(
            schema=3,
            version=version,
            roles=config.roles,
            workflows=config.workflows,
            projects=config.projects,
        )
        timestamp = datetime.now(UTC).isoformat(timespec="seconds")
        encoded_config = json.dumps(
            config.as_dict(), sort_keys=True, separators=(",", ":")
        ).encode()
        history = json.dumps(
            {"version": version, "timestamp": timestamp, "config": config.as_dict()},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        self._atomic_writer(self.path, encoded_config)
        self._atomic_writer(self.history_path / f"brain-v{version:08d}.json", history)
        for old_version, old_path in self._history_files()[:-MAX_HISTORY]:
            del old_version
            old_path.unlink(missing_ok=True)
        return version

    def load(self) -> BrainConfig:
        with self._lock:
            try:
                raw = self._read_json(self.path)
            except BrainConfigInvalidJSONError:
                return self._repair_fallback((BrainValidationError("$", "schema_invalid"),))
            if raw is None:
                config = self._migration_config()
                self._save_validated(config)
                return self._parse(self._read_json(self.path))
            try:
                config = self._parse(raw)
            except BrainConfigError as exc:
                return self._repair_fallback(exc.errors)
            except (AssertionError, AttributeError, KeyError, TypeError, ValueError):
                return self._repair_fallback((BrainValidationError("$", "invalid_config"),))
            if isinstance(raw, dict) and raw.get("schema") in {1, 2}:
                self._save_validated(config)
                return self._parse(self._read_json(self.path))
            if isinstance(raw, dict) and raw.get("schema") == 3:
                changed = False
                for workflow in config.workflows:
                    if workflow.get("id") == "fix-code":
                        changed = upgrade_legacy_fix_code(workflow) or changed
                if changed:
                    self._save_validated(config)
                    return self._parse(self._read_json(self.path))
            return config

    def _repair_fallback(self, errors: Sequence[BrainValidationError]) -> BrainConfig:
        """Return the newest valid history snapshot, or defaults, without writes."""
        try:
            history_files = self._history_files()
        except BrainConfigStorageError:
            history_files = []
        for version, path in reversed(history_files):
            try:
                envelope = self._read_json(path)
                candidate = envelope.get("config") if isinstance(envelope, dict) else None
                parsed = self._parse(candidate)
            except (
                AssertionError,
                AttributeError,
                BrainConfigError,
                BrainConfigStorageError,
                KeyError,
                TypeError,
                ValueError,
            ):
                continue
            return BrainConfig(
                schema=parsed.schema,
                roles=parsed.roles,
                workflows=parsed.workflows,
                projects=parsed.projects,
                version=parsed.version,
                status="needs_repair",
                errors=tuple(errors),
                last_good_version=version,
            )
        fallback = default_config()
        return BrainConfig(
            schema=fallback.schema,
            roles=fallback.roles,
            workflows=fallback.workflows,
            projects=fallback.projects,
            version=fallback.version,
            status="needs_repair",
            errors=tuple(errors),
            last_good_version=None,
        )

    def save(self, new: object) -> int:
        with self._lock:
            return self._save_validated(self._parse(new))

    def history(self) -> list[dict[str, object]]:
        with self._lock:
            entries: list[dict[str, object]] = []
            for _version, path in reversed(self._history_files()):
                raw = self._read_json(path)
                if (
                    isinstance(raw, dict)
                    and type(raw.get("version")) is int
                    and isinstance(raw.get("timestamp"), str)
                ):
                    try:
                        config = self._parse(raw.get("config")).as_dict()
                    except BrainConfigError:
                        continue
                    entries.append(
                        {
                            "version": raw["version"],
                            "timestamp": raw["timestamp"],
                            "config": config,
                        }
                    )
            return entries

    def restore(self, version: int) -> int:
        if type(version) is not int or version < 1:
            raise ValueError("brain_version_invalid")
        with self._lock:
            target = self.history_path / f"brain-v{version:08d}.json"
            raw = self._read_json(target)
            if not isinstance(raw, dict) or type(raw.get("version")) is not int:
                raise FileNotFoundError("brain_version_not_found")
            return self._save_validated(self._parse(raw.get("config")))

    def reset(self) -> int:
        with self._lock:
            return self._save_validated(default_config())

    def consume_notice(self) -> str | None:
        with self._lock:
            raw = self._read_json(self.notice_path)
            if not isinstance(raw, dict) or raw.get("notice") != "voice_everyday":
                return None
            with suppress(OSError):
                self.notice_path.unlink()
            return VOICE_EVERYDAY_NOTICE


def permitted_model_slugs(rows: Sequence[Mapping[str, Any]] | None) -> list[str] | None:
    """Return only model identifiers from an already cached picker response."""
    if rows is None:
        return None
    return [row["slug"] for row in rows if isinstance(row.get("slug"), str)]
