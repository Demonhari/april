"""Bounded argv-only worktree and test runner for APRIL Brain."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from services.brain.github_cli import GhClient
from services.brain.github_safety import _BLOCKED_COMMIT_PARTS

MAX_OUTPUT_BYTES = 8_000_000
TEST_BUDGET_SECONDS = 900
_RUN_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_BRANCH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")
_SLUG = re.compile(r"[^a-z0-9]+")


class DevRunnerError(RuntimeError):
    """Fixed reason code; never carries command output or paths."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


FINISHED_STATES = frozenset({"committed", "rejected", "failed", "cancelled", "interrupted"})
WORKING_STATES = frozenset(
    {
        "created",
        "worktree",
        "coding",
        "testing",
        "reviewing",
        "fixing",
        "healing",
        "awaiting_approval",
        "awaiting_review_choice",
    }
)


class DevRunner:
    def __init__(
        self,
        data_dir: Path,
        *,
        worktrees_dir: Path | None = None,
        process_runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
        gh_executable: Path | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.runs_dir = data_dir / "brain" / "runs"
        profile_home = data_dir.parent
        owner_support = Path.home() / "Library" / "Application Support" / "APRIL"
        verify_home = Path.home() / "Library" / "Application Support" / "APRIL-verify"
        if worktrees_dir is None and profile_home.resolve(strict=False) == (
            owner_support / "personal-preview"
        ).resolve(strict=False):
            from services.brain.worktree_folder import default_worktree_folder

            worktrees_dir = default_worktree_folder()
        elif worktrees_dir is None and profile_home.resolve(strict=False) == verify_home.resolve(
            strict=False
        ):
            from services.brain.worktree_folder import default_worktree_folder

            worktrees_dir = default_worktree_folder(verify_profile=True)
        # Temporary test stores remain isolated even when no profile is supplied.
        self.worktrees_dir = worktrees_dir or data_dir / "brain" / "worktrees"
        self.run_cache_dir = self.worktrees_dir.parent / "runs"
        self._process_runner = process_runner
        self._gh_executable = gh_executable

    def _git_argv(self, args: Sequence[str], project: Mapping[str, Any] | None) -> list[str]:
        source = project.get("source") if project is not None else None
        if not isinstance(source, Mapping) or source.get("kind") != "github":
            return ["git", *args]
        gh = self._gh_executable or GhClient.discover()
        if gh is None:
            raise DevRunnerError("gh_missing")
        path = str(gh)
        if not Path(path).is_absolute() or any(
            char.isspace() or char in ";&|<>`$" for char in path
        ):
            raise DevRunnerError("path_denied")
        prefix = [
            "git",
            "-c",
            "credential.https://github.com.helper=",
            "-c",
            f"credential.https://github.com.helper=!{path} auth git-credential",
        ]
        return [*prefix, *args]

    def _run(
        self,
        argv: Sequence[str],
        cwd: Path,
        timeout: float,
        *,
        output_path: Path | None = None,
        cancellation: threading.Event | None = None,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        if not argv or not all(isinstance(value, str) and value for value in argv):
            raise DevRunnerError("argv_invalid")
        if self._process_runner is subprocess.run:
            try:
                if output_path is None:
                    stream_context: Any = tempfile.TemporaryFile(mode="w+b")  # noqa: SIM115
                else:
                    output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    stream_context = output_path.open("w+b")
                    os.chmod(output_path, 0o600)
                with stream_context as output_stream:
                    process = subprocess.Popen(
                        list(argv),
                        cwd=cwd,
                        stdin=subprocess.DEVNULL,
                        stdout=output_stream,
                        stderr=subprocess.STDOUT,
                        shell=False,
                        env=dict(env) if env is not None else None,
                    )
                    started = time.monotonic()
                    while process.poll() is None:
                        if cancellation is not None and cancellation.is_set():
                            process.terminate()
                            try:
                                process.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
                            return subprocess.CompletedProcess(list(argv), 130, b"")
                        if time.monotonic() - started >= timeout:
                            process.kill()
                            process.wait()
                            return subprocess.CompletedProcess(list(argv), 124, b"")
                        time.sleep(0.05)
                    output_stream.flush()
                    output_stream.seek(max(0, output_stream.tell() - MAX_OUTPUT_BYTES))
                    output = output_stream.read(MAX_OUTPUT_BYTES)
                    return subprocess.CompletedProcess(list(argv), process.returncode or 0, output)
            except OSError as exc:
                raise DevRunnerError("process_unavailable") from exc
        try:
            result = self._process_runner(
                list(argv),
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                env=dict(env) if env is not None else None,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout or b""
            if isinstance(out, str):
                out = out.encode("utf-8", "replace")
            return subprocess.CompletedProcess(list(argv), 124, out[-MAX_OUTPUT_BYTES:])
        except OSError as exc:
            raise DevRunnerError("process_unavailable") from exc
        output = result.stdout or b""
        if isinstance(output, str):
            output = output.encode("utf-8", "replace")
        return subprocess.CompletedProcess(
            list(argv),
            result.returncode if len(output) <= MAX_OUTPUT_BYTES else 125,
            output[-MAX_OUTPUT_BYTES:],
        )

    def _run_dir(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(run_id):
            raise DevRunnerError("run_id_invalid")
        return self.runs_dir / run_id

    def _save(self, run_dir: Path, value: Mapping[str, object]) -> None:
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(run_dir, 0o700)
        path = run_dir / "run.json"
        temporary = run_dir / ("." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                os.chmod(temporary, 0o600)
                json.dump(value, stream, separators=(",", ":"), sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def _read(self, run_id: str) -> dict[str, Any]:
        try:
            value = json.loads((self._run_dir(run_id) / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise DevRunnerError("run_invalid") from exc
        if not isinstance(value, dict):
            raise DevRunnerError("run_invalid")
        return value

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._read(run_id)

    def update_run(self, run_id: str, **fields: object) -> dict[str, Any]:
        state = self._read(run_id)
        state.update(fields)
        steps = state.get("steps")
        if not isinstance(steps, list):
            steps = []
        state["steps"] = steps
        if "state" in fields:
            steps.append(
                {
                    "state": fields["state"],
                    "at": time.time(),
                    **(
                        {"node_type": fields["node_type"]}
                        if isinstance(fields.get("node_type"), str)
                        else {}
                    ),
                    **(
                        {"exit_code": fields["exit_code"]}
                        if type(fields.get("exit_code")) is int
                        else {}
                    ),
                    **({"ms": fields["ms"]} if type(fields.get("ms")) is int else {}),
                }
            )
        self._save(self._run_dir(run_id), state)
        return state

    def active_run_for_project(self, project_id: object, *, exclude: str) -> str | None:
        """Return the id of a non-finished run that holds this project, if any."""
        if not isinstance(project_id, str) or not self.runs_dir.exists():
            return None
        for old_path in sorted(self.runs_dir.glob("*/run.json")):
            if old_path.parent.name == exclude:
                continue
            try:
                old = json.loads(old_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if old.get("project_id") == project_id and old.get("state") not in FINISHED_STATES:
                return old_path.parent.name
        return None

    def mark_interrupted(self) -> list[str]:
        interrupted: list[str] = []
        if not self.runs_dir.exists():
            return interrupted
        for path in self.runs_dir.glob("*/run.json"):
            run_id = path.parent.name
            try:
                state = self._read(run_id)
            except DevRunnerError:
                continue
            if state.get("state") in WORKING_STATES:
                self.update_run(
                    run_id,
                    state="interrupted",
                    interrupted_from=state.get("state"),
                    reason="app_restart",
                )
                interrupted.append(run_id)
        return interrupted

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.runs_dir.exists():
            return []
        result: list[dict[str, Any]] = []
        for path in sorted(self.runs_dir.glob("*/run.json"), reverse=True):
            try:
                result.append(self._read(path.parent.name))
            except DevRunnerError:
                continue
            if len(result) >= max(1, min(100, limit)):
                break
        return result

    def create_worktree(self, project: Mapping[str, Any], run_id: str) -> dict[str, object]:
        repo = Path(str(project.get("repo_path", ""))).resolve(strict=True)
        project_id = project.get("id")
        base = project.get("base_branch", "main")
        if not isinstance(project_id, str) or not isinstance(base, str):
            raise DevRunnerError("project_invalid")
        run_dir = self._run_dir(run_id)
        initial_state: dict[str, Any] = {}
        if run_dir.exists():
            # BrainRunManager creates the durable run record before invoking
            # the first node. Reuse only that same run's owner-private record.
            initial_state = self._read(run_id)
            if initial_state.get("project_id") not in {None, project_id}:
                raise DevRunnerError("run_exists")
        if self.active_run_for_project(project_id, exclude=run_id) is not None:
            raise DevRunnerError("project_run_active")
        slug = _SLUG.sub("-", str(project.get("name", project_id)).lower()).strip("-")[:32]
        previous_branch = initial_state.get("branch")
        branch = (
            previous_branch
            if isinstance(previous_branch, str) and previous_branch.startswith("april/")
            else f"april/{slug or 'project'}-{time.strftime('%Y%m%d-%H%M')}"
        )
        run_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(run_dir, 0o700)
        recorded_path = initial_state.get("worktree_path")
        recorded_root = initial_state.get("worktree_root")
        worktree = (
            Path(recorded_path).expanduser()
            if isinstance(recorded_path, str) and recorded_path
            else self.worktrees_dir / run_id
        )
        worktree = worktree.resolve(strict=False)
        if not self._allowed_worktree_path(
            worktree,
            recorded_root if isinstance(recorded_root, str) else None,
            project,
        ):
            raise DevRunnerError("worktree_path_invalid")
        worktree.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(worktree.parent, 0o700)
        if worktree.exists():
            resolved_worktree = worktree.resolve(strict=True)
            try:
                resolved_worktree.relative_to(worktree.parent.resolve(strict=True))
            except ValueError as exc:
                raise DevRunnerError("worktree_path_invalid") from exc
            current_branch = self._run(
                self._git_argv(["branch", "--show-current"], project), resolved_worktree, 10
            )
            top = self._run(
                self._git_argv(["rev-parse", "--show-toplevel"], project), resolved_worktree, 10
            )
            if (
                current_branch.returncode == 0
                and current_branch.stdout.decode("utf-8", "replace").strip() == branch
                and top.returncode == 0
                and Path(top.stdout.decode("utf-8", "replace").strip()).resolve()
                == resolved_worktree
            ):
                return {
                    "run_id": run_id,
                    "branch": branch,
                    "worktree": resolved_worktree,
                    "run_dir": run_dir,
                }
            raise DevRunnerError("worktree_path_invalid")
        state: dict[str, Any] = {
            **initial_state,
            "run_id": run_id,
            "project_id": project_id,
            "state": "created",
            "branch": branch,
            "base_branch": base,
            "worktree_path": str(worktree),
            "worktree_root": str(worktree.parent),
            "is_self": project.get("is_self") is True,
            "allow_push": project.get("allow_push") is True,
            "source": project.get("source"),
            "steps": [{"state": "created", "at": time.time()}],
        }
        self._save(run_dir, state)
        self._run(self._git_argv(["fetch", "origin", base], project), repo, 15)
        branch_check = self._run(
            self._git_argv(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], project),
            repo,
            10,
        )
        remote_check = self._run(
            self._git_argv(["ls-remote", "--heads", "origin", branch], project), repo, 15
        )
        known_resume_branch = previous_branch == branch and branch_check.returncode == 0
        if (branch_check.returncode == 0 and not known_resume_branch) or (
            remote_check.returncode == 0 and remote_check.stdout
        ):
            raise DevRunnerError("branch_exists")
        remote_base = self._run(
            self._git_argv(
                ["show-ref", "--verify", "--quiet", f"refs/remotes/origin/{base}"], project
            ),
            repo,
            10,
        )
        source = f"origin/{base}" if remote_base.returncode == 0 else base
        worktree_args = (
            self._git_argv(["worktree", "add", str(worktree), branch], project)
            if known_resume_branch
            else self._git_argv(["worktree", "add", str(worktree), "-b", branch, source], project)
        )
        created = self._run(worktree_args, repo, 30)
        if created.returncode and source != base:
            created = self._run(
                self._git_argv(["worktree", "add", str(worktree), "-b", branch, base], project),
                repo,
                30,
            )
        if created.returncode:
            state["state"] = "failed"
            self._save(run_dir, state)
            raise DevRunnerError("worktree_create_failed")
        state["state"] = "worktree"
        steps = state.get("steps")
        if not isinstance(steps, list):
            steps = []
        steps.append({"state": "worktree", "at": time.time()})
        state["steps"] = steps
        self._save(run_dir, state)
        return {"run_id": run_id, "branch": branch, "worktree": worktree, "run_dir": run_dir}

    def _allowed_worktree_path(
        self,
        target: Path,
        recorded_root: str | None = None,
        project: Mapping[str, Any] | None = None,
    ) -> bool:
        """Accept the configured root and roots persisted by existing runs."""
        roots = [self.worktrees_dir, self.data_dir / "brain" / "worktrees"]
        if recorded_root:
            candidate = Path(recorded_root).expanduser()
            if candidate.is_absolute():
                known = any(
                    candidate.resolve(strict=False) == root.resolve(strict=False) for root in roots
                )
                if known:
                    roots.append(candidate)
                elif project is not None:
                    from services.brain.worktree_folder import (
                        WorktreeFolderError,
                        validate_worktree_folder,
                    )

                    try:
                        validated = validate_worktree_folder(
                            str(candidate),
                            home=self.data_dir.parent,
                            projects=[dict(project)],
                        )
                    except WorktreeFolderError:
                        return False
                    roots.append(validated)
        for root in roots:
            try:
                resolved_root = root.resolve(strict=False)
                target.relative_to(resolved_root)
                if target != resolved_root and target.parent == resolved_root:
                    return True
            except ValueError:
                continue
        return False

    def run_tests(
        self,
        project: Mapping[str, Any],
        worktree: Path,
        run_id: str,
        *,
        cancellation: threading.Event | None = None,
    ) -> dict[str, object]:
        commands = project.get("test_commands")
        if not isinstance(commands, list) or len(commands) > 10:
            raise DevRunnerError("test_commands_invalid")
        begin = time.monotonic()
        report: list[dict[str, object]] = []
        log = bytearray()
        tail: list[str] = []
        passed = True
        run_cache = self.run_cache_dir / run_id
        test_home = run_cache / "test-profile"
        test_home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(run_cache, 0o700)
        os.chmod(test_home, 0o700)
        isolated_env = os.environ.copy()
        isolated_env.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "APRIL_HOME": str(test_home),
                "APRIL_TEST_PROFILE_HOME": str(test_home),
                "APRIL_DATA_PATH": str(test_home / "data"),
                "APRIL_DATABASE_PATH": str(test_home / "data" / "april.db"),
                "APRIL_LOG_PATH": str(test_home / "logs" / "live.log"),
                "APRIL_LOGS_PATH": str(test_home / "logs"),
                "APRIL_AUDIT_PATH": str(test_home / "logs" / "audit.jsonl"),
            }
        )
        existing_pytest_addopts = isolated_env.get("PYTEST_ADDOPTS", "").strip()
        isolated_env["PYTEST_ADDOPTS"] = (
            (existing_pytest_addopts + " ") if existing_pytest_addopts else ""
        ) + "-p no:cacheprovider"
        for index, argv in enumerate(commands):
            if (
                not isinstance(argv, list)
                or not 1 <= len(argv) <= 20
                or not all(isinstance(v, str) and v for v in argv)
            ):
                raise DevRunnerError("test_command_invalid")
            executable = Path(argv[0]).name
            if (
                executable in {"sh", "bash", "zsh", "fish", "osascript"}
                or "-c" in argv[1:]
                or any(
                    value in {"./update.sh", "./install.sh", "update.sh", "install.sh"}
                    for value in argv
                )
                or any(any(ord(char) < 32 for char in value) for value in argv)
            ):
                raise DevRunnerError("test_command_unsafe")
            if project.get("is_self") is True and any(
                Path(value).name.casefold()
                in {"update", "update.sh", "install", "install.sh", "reinstall"}
                or value.casefold()
                in {"update", "install", "reinstall", "update-april", "install-april"}
                for value in argv
            ):
                raise DevRunnerError("test_command_unsafe")
            remaining = TEST_BUDGET_SECONDS - (time.monotonic() - begin)
            if remaining <= 0:
                passed = False
                report.append(
                    {"argv_index": index, "exit_code": 124, "ms": TEST_BUDGET_SECONDS * 1000}
                )
                break
            tick = time.monotonic()
            command_log = self._run_dir(run_id) / f"test-{index:02d}.log"
            result = self._run(
                argv,
                worktree,
                remaining,
                output_path=command_log,
                cancellation=cancellation,
                env=isolated_env,
            )
            output = result.stdout or b""
            report.append(
                {
                    "argv_index": index,
                    "exit_code": result.returncode,
                    "ms": max(0, round((time.monotonic() - tick) * 1000)),
                }
            )
            log.extend(f"\n$ argv[{index}]\n".encode())
            log.extend(output)
            if result.returncode:
                passed = False
                tail = output.decode("utf-8", "replace").splitlines()[-200:]
                break
        run_dir = self._run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_path = run_dir / "tests.log"
        log_path.write_bytes(bytes(log[-MAX_OUTPUT_BYTES:]))
        os.chmod(log_path, 0o600)
        return {
            "passed": passed,
            "commands": report,
            "log_path": str(log_path),
            "failing_tail": tail,
        }

    def diff(self, worktree: Path, base: str, run_id: str) -> dict[str, object]:
        # Intent-to-add lets review see new files without staging their contents.
        self._run(["git", "add", "-N", "-A"], worktree, 30)
        stats = self._run(["git", "diff", "--stat", base], worktree, 30)
        result = self._run(["git", "diff", "--no-ext-diff", "--unified=3", base], worktree, 60)
        if result.returncode not in {0, 1}:
            raise DevRunnerError("diff_failed")
        run_dir = self._run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = run_dir / "diff.patch"
        path.write_bytes(result.stdout or b"")
        os.chmod(path, 0o600)
        text = (result.stdout or b"").decode("utf-8", "replace")
        return {
            "stats": (stats.stdout or b"").decode("utf-8", "replace")[:20_000],
            "diff_lines": len(text.splitlines()),
            "diff_path": str(path),
            "diff": text,
        }

    def commit(self, worktree: Path, message: str, run_id: str) -> dict[str, object]:
        state = self._read(run_id)
        branch, base = state.get("branch"), state.get("base_branch")
        if (
            not isinstance(message, str)
            or not message.strip()
            or len(message) > 1000
            or not isinstance(branch, str)
            or not branch.startswith("april/")
            or branch == base
        ):
            raise DevRunnerError("commit_invalid")
        current = self._run(
            self._git_argv(["branch", "--show-current"], {"source": state.get("source")}),
            worktree,
            10,
        )
        if current.returncode or current.stdout.decode("utf-8", "replace").strip() != branch:
            raise DevRunnerError("commit_branch_mismatch")
        git_project = {"source": state.get("source")}
        if self._run(self._git_argv(["add", "-A"], git_project), worktree, 60).returncode:
            raise DevRunnerError("git_add_failed")
        names = self._run(
            self._git_argv(["diff", "--cached", "--name-only", "-z"], git_project), worktree, 30
        )
        if names.returncode:
            raise DevRunnerError("git_status_failed")
        for raw_name in names.stdout.decode("utf-8", "replace").split("\x00"):
            if not raw_name:
                continue
            path = Path(raw_name)
            folded_parts = {part.casefold() for part in path.parts}
            if (
                path.is_absolute()
                or ".." in path.parts
                or any(part in _BLOCKED_COMMIT_PARTS for part in folded_parts)
                or any(part.startswith(".env") for part in folded_parts)
                or path.suffix.casefold() in {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
            ):
                raise DevRunnerError("sensitive_file_blocked")
        if self._run(
            self._git_argv(["commit", "-m", message], git_project), worktree, 120
        ).returncode:
            raise DevRunnerError("git_commit_failed")
        if state.get("allow_push") is True:
            if branch in {"main", "master", "develop"}:
                raise DevRunnerError("push_branch_invalid")
            if self._run(
                self._git_argv(["push", "origin", branch], git_project), worktree, 120
            ).returncode:
                raise DevRunnerError("git_push_failed")
        state["state"] = "committed"
        steps = state.get("steps")
        if not isinstance(steps, list):
            steps = []
        steps.append({"state": "committed", "at": time.time()})
        state["steps"] = steps
        self._save(self._run_dir(run_id), state)
        return {"branch": branch, "pushed": state.get("allow_push") is True}

    def land(self, worktree: Path, run_id: str) -> dict[str, object]:
        """Fast-forward the project's base branch on origin to this run's commit.

        Owner decision 2026-11-27, APRIL self project only. Never forces,
        merges or rebases: if the base branch moved since the run started,
        this stops with ``main_moved`` and the commit stays on the run branch.
        """
        state = self._read(run_id)
        branch, base = state.get("branch"), state.get("base_branch")
        if (
            state.get("auto_land_main") is not True
            or state.get("is_self") is not True
            or state.get("state") != "committed"
            or not isinstance(branch, str)
            or not branch.startswith("april/")
            or not isinstance(base, str)
            or not _BRANCH_NAME.fullmatch(base)
            or base.startswith("april/")
        ):
            raise DevRunnerError("land_not_allowed")
        git_project = {"source": state.get("source")}
        current = self._run(self._git_argv(["branch", "--show-current"], git_project), worktree, 10)
        if current.returncode or current.stdout.decode("utf-8", "replace").strip() != branch:
            raise DevRunnerError("commit_branch_mismatch")
        if self._run(
            self._git_argv(["fetch", "origin", base], git_project), worktree, 60
        ).returncode:
            raise DevRunnerError("land_fetch_failed")
        contained = self._run(
            self._git_argv(["merge-base", "--is-ancestor", f"origin/{base}", "HEAD"], git_project),
            worktree,
            30,
        )
        if contained.returncode:
            raise DevRunnerError("main_moved")
        pushed = self._run(
            self._git_argv(["push", "origin", f"HEAD:refs/heads/{base}"], git_project),
            worktree,
            120,
        )
        if pushed.returncode:
            raise DevRunnerError("land_push_failed")
        head = self._run(self._git_argv(["rev-parse", "HEAD"], git_project), worktree, 10)
        commit = head.stdout.decode("utf-8", "replace").strip() if not head.returncode else ""
        landed = self.update_run(
            run_id,
            landed=True,
            landed_branch=base,
            landed_commit=commit[:40] if _COMMIT_SHA.fullmatch(commit[:40]) else None,
            land_failed=None,
        )
        return {"branch": base, "commit": landed.get("landed_commit")}

    def cleanup(self, run_id: str, project: Mapping[str, Any]) -> None:
        state = self._read(run_id)
        repo = Path(str(project.get("repo_path", ""))).resolve(strict=True)
        target = Path(str(state.get("worktree_path", ""))).resolve(strict=False)
        recorded_root = state.get("worktree_root")
        if not self._allowed_worktree_path(
            target,
            recorded_root if isinstance(recorded_root, str) else None,
            project,
        ):
            raise DevRunnerError("worktree_path_invalid")
        if self._run(
            self._git_argv(["worktree", "remove", "--force", str(target)], project), repo, 30
        ).returncode:
            raise DevRunnerError("worktree_remove_failed")
