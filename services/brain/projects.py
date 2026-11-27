"""Owner-selected project registry validation for APRIL Brain."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SHELL_META = re.compile(r"[\x00-\x1f;&|<>`$\n\r]")
_SHELLS = frozenset({"sh", "bash", "zsh", "fish", "osascript", "eval"})
_SOURCE_FIELDS = {"kind", "full_name"}
MAX_TEST_COMMANDS = 10
MAX_ARGS = 20


@dataclass(frozen=True, slots=True)
class ProjectProblem:
    code: str
    field: str


@dataclass(frozen=True, slots=True)
class ProjectValidation:
    project: dict[str, object] | None
    errors: tuple[ProjectProblem, ...]


def april_repo_path() -> Path:
    """Return the fixed expected personal checkout location."""
    return Path.home() / "Documents" / "my_git" / "april"


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def is_git_repository(path: Path, *, timeout: float = 5.0) -> bool:
    """Check a selected directory with a fixed argv call and no shell."""
    try:
        result = subprocess.run(
            ["/usr/bin/git", "-C", str(path), "rev-parse", "--show-toplevel"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            timeout=timeout,
            check=False,
            text=True,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    try:
        return Path(result.stdout.strip()).resolve(strict=True) == path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False


def validate_project(
    raw: object,
    *,
    data_dir: Path,
    installed_bundle: Path | None = None,
    verify_git: bool = True,
    allow_scratch: bool = False,
) -> ProjectValidation:
    """Validate a strict owner project row and its path/test argv policy."""
    if not isinstance(raw, dict):
        return ProjectValidation(None, (ProjectProblem("project_invalid", ""),))
    expected = {
        "id",
        "name",
        "repo_path",
        "base_branch",
        "test_commands",
        "allow_push",
        "max_parallel_runs",
        "is_self",
    }
    optional = ({"is_scratch"} if allow_scratch else set()) | {"source", "auto_land_main"}
    errors: list[ProjectProblem] = [
        ProjectProblem("unknown_field", str(key)[:64])
        for key in raw
        if key not in expected | optional
    ]
    for key in expected:
        if key not in raw:
            errors.append(ProjectProblem("field_missing", key))
    project_id = raw.get("id")
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        errors.append(ProjectProblem("project_id_invalid", "id"))
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        errors.append(ProjectProblem("project_name_invalid", "name"))
    repo = raw.get("repo_path")
    resolved: Path | None = None
    if not isinstance(repo, str) or not repo or len(repo) > 4096:
        errors.append(ProjectProblem("project_path_invalid", "repo_path"))
    else:
        candidate = Path(repo)
        if not candidate.is_absolute():
            errors.append(ProjectProblem("project_path_invalid", "repo_path"))
        else:
            try:
                resolved = candidate.resolve(strict=True)
                if not resolved.is_dir():
                    errors.append(ProjectProblem("project_path_invalid", "repo_path"))
                data_root = data_dir.resolve(strict=False)
                if _inside(resolved, data_root):
                    errors.append(ProjectProblem("project_path_denied", "repo_path"))
                bundles = [
                    Path.home() / "Applications" / "APRIL.app",
                    Path("/Applications/APRIL.app"),
                ]
                if installed_bundle is not None:
                    bundles.append(installed_bundle)
                if any(_inside(resolved, bundle.resolve(strict=False)) for bundle in bundles):
                    errors.append(ProjectProblem("project_path_denied", "repo_path"))
                if verify_git and resolved.is_dir() and not is_git_repository(resolved):
                    errors.append(ProjectProblem("project_not_git", "repo_path"))
            except (OSError, RuntimeError):
                errors.append(ProjectProblem("project_path_invalid", "repo_path"))
    base_branch = raw.get("base_branch")
    if (
        not isinstance(base_branch, str)
        or not base_branch
        or len(base_branch) > 128
        or base_branch.startswith("-")
        or _SHELL_META.search(base_branch)
        or base_branch.startswith("/")
        or ".." in base_branch.split("/")
    ):
        errors.append(ProjectProblem("base_branch_invalid", "base_branch"))
    commands = raw.get("test_commands")
    if not isinstance(commands, list) or len(commands) > MAX_TEST_COMMANDS:
        errors.append(ProjectProblem("test_commands_invalid", "test_commands"))
    else:
        for index, argv in enumerate(commands):
            field = f"test_commands.{index}"
            if not isinstance(argv, list) or not 1 <= len(argv) <= MAX_ARGS:
                errors.append(ProjectProblem("test_command_invalid", field))
                continue
            if not all(isinstance(arg, str) and arg and len(arg) <= 2048 for arg in argv):
                errors.append(ProjectProblem("test_command_invalid", field))
                continue
            executable = Path(argv[0]).name
            if (
                executable in _SHELLS
                or _SHELL_META.search(" ".join(argv))
                or "-c" in argv[1:]
                or any(arg in {"--shell", "--force", "--no-verify"} for arg in argv[1:])
            ):
                errors.append(ProjectProblem("test_command_unsafe", field))
            if raw.get("is_self") is True and any(
                Path(argument).name.casefold()
                in {"update", "update.sh", "install", "install.sh", "reinstall"}
                or argument.casefold()
                in {"update", "install", "reinstall", "update-april", "install-april"}
                for argument in argv
            ):
                errors.append(ProjectProblem("self_install_forbidden", field))
    if type(raw.get("allow_push")) is not bool:
        errors.append(ProjectProblem("allow_push_invalid", "allow_push"))
    if raw.get("max_parallel_runs") != 1 or type(raw.get("max_parallel_runs")) is not int:
        errors.append(ProjectProblem("parallel_runs_invalid", "max_parallel_runs"))
    if type(raw.get("is_self")) is not bool:
        errors.append(ProjectProblem("is_self_invalid", "is_self"))
    if "auto_land_main" in raw and (
        type(raw.get("auto_land_main")) is not bool
        or (raw.get("auto_land_main") is True and raw.get("is_self") is not True)
        or (raw.get("auto_land_main") is True and raw.get("is_scratch") is True)
    ):
        # Owner decision 2026-11-27: only APRIL's own repo may land on its base branch.
        errors.append(ProjectProblem("auto_land_self_only", "auto_land_main"))
    if "is_scratch" in raw and (not allow_scratch or type(raw.get("is_scratch")) is not bool):
        errors.append(ProjectProblem("scratch_project_invalid", "is_scratch"))
    source = raw.get("source")
    if "source" in raw and (
        not isinstance(source, dict)
        or set(source) != _SOURCE_FIELDS
        or source.get("kind") != "github"
        or not isinstance(source.get("full_name"), str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", source["full_name"])
    ):
        errors.append(ProjectProblem("project_source_invalid", "source"))
    is_self = raw.get("is_self") is True
    if is_self and resolved is not None:
        expected_self = april_repo_path().resolve(strict=False)
        if resolved != expected_self:
            errors.append(ProjectProblem("self_project_invalid", "is_self"))
    if errors:
        return ProjectValidation(None, tuple(errors))
    assert isinstance(project_id, str)
    assert isinstance(name, str)
    assert isinstance(base_branch, str)
    assert isinstance(commands, list)
    assert resolved is not None
    project: dict[str, object] = {
        "id": project_id,
        "name": name.strip(),
        "repo_path": str(resolved),
        "base_branch": base_branch,
        "test_commands": [list(argv) for argv in commands],
        "allow_push": raw["allow_push"],
        "max_parallel_runs": 1,
        "is_self": is_self,
    }
    if allow_scratch and raw.get("is_scratch") is True:
        project["is_scratch"] = True
    if is_self and raw.get("auto_land_main") is True:
        project["auto_land_main"] = True
    if isinstance(source, dict) and not any(problem.field == "source" for problem in errors):
        project["source"] = dict(source)
    return ProjectValidation(
        project,
        (),
    )


def project_error_dicts(validation: ProjectValidation) -> list[dict[str, str]]:
    return [{"field": problem.field, "code": problem.code} for problem in validation.errors]


def project_by_id(projects: list[dict[str, Any]], project_id: str) -> dict[str, Any] | None:
    return next((project for project in projects if project.get("id") == project_id), None)


def suggest_tests(repo_path: Path) -> list[list[str]]:
    """Return bounded argv suggestions; callers require an owner click to save."""
    root = repo_path.resolve(strict=False)
    suggestions: list[list[str]] = []
    makefile = next(
        (
            root / name
            for name in ("Makefile", "makefile", "GNUmakefile")
            if (root / name).is_file()
        ),
        None,
    )
    if makefile:
        try:
            text = makefile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for target in ("test", "typecheck", "lint", "check"):
            if re.search(rf"(?m)^{target}(?:\s*[:!])", text):
                suggestions.append(["make", target])
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() or ((root / "tests").is_dir() and any(root.glob("test_*.py"))):
        python = root / ".venv" / "bin" / "python"
        suggestions.append([str(python) if python.is_file() else "python3", "-m", "pytest", "-q"])
    package = root / "package.json"
    if package.is_file():
        try:
            raw = json.loads(package.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            raw = None
        scripts = raw.get("scripts") if isinstance(raw, dict) else None
        if isinstance(scripts, dict):
            for name in ("test", "typecheck", "lint", "check"):
                if isinstance(scripts.get(name), str):
                    suggestions.append(["npm", "run", name])
    if (root / "Cargo.toml").is_file():
        suggestions.append(["cargo", "test"])
    if (root / "go.mod").is_file():
        suggestions.append(["go", "test", "./..."])
    if any(root.glob("gradlew")):
        suggestions.append(["./gradlew", "test"])
    return suggestions[:10]
