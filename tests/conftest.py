from __future__ import annotations

# Establish an isolated profile before importing any APRIL module below.
# Pytest loads conftest before test modules, so this bootstrap also protects
# module-level diagnostics singletons and subprocesses spawned by tests.
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

_BootstrapPath = Path

_RUN_TEST_HOME = os.environ.get("APRIL_TEST_PROFILE_HOME")
if _RUN_TEST_HOME:
    _candidate_home = _BootstrapPath(_RUN_TEST_HOME).expanduser().resolve()
    _forbidden_test_roots = (
        Path.home() / "Library" / "Application Support" / "APRIL",
        Path.home() / "Library" / "Logs" / "APRIL",
        Path.home() / ".april",
    )
    if any(
        _candidate_home == _forbidden.resolve(strict=False)
        or _candidate_home.is_relative_to(_forbidden.resolve(strict=False))
        for _forbidden in _forbidden_test_roots
    ):
        _TEST_HOME = _BootstrapPath(tempfile.mkdtemp(prefix="april-pytest-")).resolve()
    else:
        _TEST_HOME = _candidate_home
else:
    _TEST_HOME = _BootstrapPath(tempfile.mkdtemp(prefix="april-pytest-")).resolve()
_TEST_HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
(_TEST_HOME / "logs").mkdir(mode=0o700, parents=True, exist_ok=True)
_REPOSITORY_ROOT = _BootstrapPath(__file__).resolve().parents[1]
for _directory in ("configs", "agents"):
    shutil.copytree(_REPOSITORY_ROOT / _directory, _TEST_HOME / _directory)
    (_TEST_HOME / _directory).chmod(0o700)
os.environ["APRIL_HOME"] = str(_TEST_HOME)
os.environ["APRIL_ENV"] = "test"
os.environ["APRIL_LOG_PATH"] = str(_TEST_HOME / "logs" / "live.log")

_PROTECTED_TEST_ROOTS = (
    Path.home() / "Library" / "Application Support" / "APRIL",
    Path.home() / "Library" / "Logs" / "APRIL",
    Path.home() / ".april",
)
INSTALLER_OWNER_WRITE_ALLOWLIST = (
    "Application Support/APRIL/backups/APRIL-<20 lowercase hex>.app/**",
)


def _is_installer_owned_bundle(path: Path, support_root: Path) -> bool:
    """Exclude only the random-named previous app bundle retained by update.sh."""
    try:
        relative = path.relative_to(support_root).as_posix()
    except ValueError:
        return False
    return re.fullmatch(r"backups/APRIL-[0-9a-f]{20}\.app", relative) is not None


def _protected_inventory() -> dict[str, tuple[int, int, int, int]]:
    """Return metadata only, without reading owner-profile file contents."""
    inventory: dict[str, tuple[int, int, int, int]] = {}
    for root in _PROTECTED_TEST_ROOTS:
        if not root.exists():
            continue
        pending = [str(root)]
        while pending:
            directory = pending.pop()
            try:
                entries = os.scandir(directory)
            except OSError:
                continue
            with entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if root.name == "APRIL" and _is_installer_owned_bundle(
                            Path(entry.path), root
                        ):
                            continue
                        pending.append(entry.path)
                    else:
                        inventory[entry.path] = (
                            info.st_mtime_ns,
                            info.st_ctime_ns,
                            info.st_size,
                            info.st_ino,
                        )
    return inventory


_OWNER_PROFILE_INVENTORY = _protected_inventory()

import anyio  # noqa: E402
import pytest  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import april_common.settings as settings_module  # noqa: E402
from april_common.errors import ModelUnavailableError  # noqa: E402
from april_common.settings import (  # noqa: E402
    AprilSettings,
    load_settings,
    reset_settings_cache,
)
from services.api.dependencies import ApiContainer  # noqa: E402
from services.april_runtime.fake_backend import FakeBackend  # noqa: E402
from services.april_runtime.schemas import ChatMessage, ChatResponse, Usage  # noqa: E402
from services.memory.database import Database  # noqa: E402
from services.tool_worker.executor import ToolWorkerExecutor  # noqa: E402
from services.tool_worker.schemas import (  # noqa: E402
    ToolWorkerRequest,
    ToolWorkerResponse,
)


@pytest.fixture(scope="session", autouse=True)
def isolated_april_profile() -> Iterator[None]:
    """Keep the test process and all APRIL diagnostics out of Hari's profile."""
    yield
    changed = _protected_inventory()
    if changed != _OWNER_PROFILE_INVENTORY:
        before = _OWNER_PROFILE_INVENTORY
        created = set(changed) - set(before)
        removed = set(before) - set(changed)
        modified = {path for path in set(before) & set(changed) if before[path] != changed[path]}
        pytest.fail(
            "Tests changed protected owner-profile files "
            f"(created={len(created)}, modified={len(modified)}, removed={len(removed)}); "
            "paths are intentionally suppressed."
        )


def pytest_sessionfinish() -> None:
    """Close two process-global handles owned by optional llama-cpp-python.

    ``llama_cpp._utils`` opens these at import time and does not register
    cleanup. APRIL cannot close them during normal runtime because later model
    loads reuse them. Test-session cleanup is therefore intentionally limited
    to these two documented third-party globals.
    """
    module = sys.modules.get("llama_cpp._utils")
    if module is None:
        return
    for name in ("outnull_file", "errnull_file"):
        handle = getattr(module, name, None)
        if handle is not None and not getattr(handle, "closed", True):
            handle.close()


@pytest.fixture(autouse=True)
def _close_tracked_test_clients(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Close every TestClient deterministically, including legacy direct uses."""
    tracked: list[TestClient] = []
    original_init = TestClient.__init__

    def _tracking_init(self: TestClient, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        tracked.append(self)

    monkeypatch.setattr(TestClient, "__init__", _tracking_init)
    try:
        yield
    finally:
        containers: list[ApiContainer] = []
        for client in reversed(tracked):
            app = getattr(client, "app", None)
            container = getattr(getattr(app, "state", None), "container", None)
            if isinstance(container, ApiContainer) and all(
                container is not seen for seen in containers
            ):
                containers.append(container)
            client.close()
        # Direct TestClient construction does not enter FastAPI's lifespan.
        # Close each discovered container after its client so owned workers,
        # scheduler tasks, and the database are released deterministically.
        for container in containers:
            anyio.run(container.aclose)


@pytest.fixture(autouse=True)
def _close_tracked_databases(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Deterministically close every aiosqlite connection opened during a test.

    Many tests build an ``ApiContainer``/``Database`` on a throwaway event loop
    (``anyio.run``) and never enter the FastAPI lifespan that would normally close
    the connection. That leaves the aiosqlite worker thread to emit a
    ``ResourceWarning`` when the connection is finalised. Rather than suppress the
    warning globally, we record every live connection and close it at teardown.
    aiosqlite (>=0.20) is event-loop agnostic, so closing from a fresh teardown
    loop is safe.
    """
    tracked: list[Database] = []
    original_connect = Database.connect

    async def _tracking_connect(self: Database) -> None:
        await original_connect(self)
        if all(self is not seen for seen in tracked):
            tracked.append(self)

    monkeypatch.setattr(Database, "connect", _tracking_connect)
    try:
        yield
    finally:
        pending = [db for db in tracked if db.is_connected]
        if pending:

            async def _close_all() -> None:
                for db in pending:
                    await db.close()

            anyio.run(_close_all)


def _pin_llama_cpp(monkeypatch: pytest.MonkeyPatch, *, available: bool) -> None:
    """Pin ``importlib.util.find_spec('llama_cpp')`` to a fixed result.

    Readiness/daily-driver/checklist builders probe the optional ``[runtime]``
    extra purely through ``importlib.util.find_spec('llama_cpp')``. Tests about
    report freshness, checklist order, or model-file presence must not depend on
    whether the *host* happens to have installed that extra, so they pin the probe
    and delegate every other module name to the genuine resolver.
    """
    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name: str, package: str | None = None) -> object | None:
        if name == "llama_cpp":
            # find_spec only needs to be non-None/None here; callers check identity.
            return object() if available else None
        return real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)


@pytest.fixture(autouse=True)
def clean_april_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remove host ``APRIL_*`` overrides before every unit test.

    Readiness and startup-preflight builders intentionally honour every supported
    APRIL environment override in production. Any test that constructs a
    temporary home must therefore start with a clean environment rather than
    inheriting the developer's APRIL_HOME, path overrides, dotenv selection, or
    credential-store selection. Tests that intentionally exercise an override
    set it after this fixture has run.
    """
    for key in tuple(os.environ):
        if key.startswith("APRIL_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("APRIL_HOME", str(_TEST_HOME))
    monkeypatch.setenv("APRIL_ENV", "test")
    monkeypatch.setenv("APRIL_LOG_PATH", str(_TEST_HOME / "logs" / "live.log"))
    real_read_dotenv = settings_module._read_dotenv
    repository_env = (settings_module.project_root() / ".env").resolve()

    def read_test_dotenv(path: Path, supported_keys: frozenset[str]) -> dict[str, str]:
        if path.expanduser().resolve() == repository_env:
            return {}
        return real_read_dotenv(path, supported_keys)

    monkeypatch.setattr(settings_module, "_read_dotenv", read_test_dotenv)
    reset_settings_cache()
    try:
        yield
    finally:
        reset_settings_cache()


@pytest.fixture
def llama_cpp_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report the optional ``[runtime]`` extra as installed for this test."""
    _pin_llama_cpp(monkeypatch, available=True)


@pytest.fixture
def llama_cpp_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report a clean dev install with the ``[runtime]`` extra absent."""
    _pin_llama_cpp(monkeypatch, available=False)


@pytest.fixture
def settings_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clean_april_environment: None,
) -> AprilSettings:
    monkeypatch.setenv("APRIL_HOME", str(tmp_path))
    monkeypatch.setenv("APRIL_ENV", "test")
    monkeypatch.setenv("APRIL_RUNTIME_BACKEND", "fake")
    monkeypatch.setenv("APRIL_DATABASE_PATH", str(tmp_path / "data" / "april.db"))
    monkeypatch.setenv("APRIL_VECTOR_INDEX_PATH", str(tmp_path / "data" / "vector_index"))
    monkeypatch.setenv("APRIL_AUDIT_PATH", str(tmp_path / "logs" / "audit.jsonl"))
    monkeypatch.setenv("APRIL_ALLOWED_FILESYSTEM_ROOTS", str(tmp_path))
    reset_settings_cache()
    settings = load_settings(root=tmp_path)
    (tmp_path / "README.md").write_text("# test repo\nanimation bug\n", encoding="utf-8")
    yield settings
    reset_settings_cache()
    for key in list(os.environ):
        if key.startswith("APRIL_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def no_real_credential_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent credential-injection tests from consulting host Keychain state."""

    def fail_selection(*args: object, **kwargs: object) -> None:
        pytest.fail("real credential selection must not run in this unit test")

    monkeypatch.setattr("april_common.credentials.select_credential_store", fail_selection)


class InProcessToolWorker:
    """Test-only adapter preserving Tool Worker validation without host IPC."""

    def __init__(self, settings: AprilSettings) -> None:
        self.capability = "test-in-process-tool-worker-capability"
        self.executor = ToolWorkerExecutor(
            allowed_roots=tuple(settings.allowed_roots),
            capability=self.capability,
            # Keep the adapter in-process and avoid host IPC/macOS sandbox
            # restrictions while retaining the executor's patch byte/hash and
            # project-boundary checks.
            environment=None,
            development_unsandboxed_override=settings.workers.development_unsandboxed_override,
        )

    async def execute(
        self,
        *,
        request_id: str,
        operation: str,
        project_root: Path,
        args: dict[str, object],
        timeout_seconds: float,
        max_stdout_bytes: int = 100_000,
        max_stderr_bytes: int = 100_000,
    ) -> ToolWorkerResponse:
        request = ToolWorkerRequest(
            request_id=request_id,
            capability=self.capability,
            operation=operation,  # type: ignore[arg-type]
            project_root=str(project_root),
            args=args,
            timeout_seconds=timeout_seconds,
            max_stdout_bytes=max_stdout_bytes,
            max_stderr_bytes=max_stderr_bytes,
        )
        return await self.executor.execute(request)


class FakeRuntimeClient:
    def __init__(self, *, embedding_available: bool = True) -> None:
        self.last_messages: list[ChatMessage] = []
        self.calls: list[list[ChatMessage]] = []
        self.stream_called = False
        self.embedding_available = embedding_available
        self.embed_calls: list[str] = []
        self.response_formats: list[Any] = []

    async def embed(self, text: str, *, model_id: str | None = None) -> list[float]:
        self.embed_calls.append(text)
        if not self.embedding_available:
            raise ModelUnavailableError("embedding", "No embedding-role model is registered.")
        return FakeBackend()._deterministic_embedding(text)

    async def chat(
        self,
        *,
        model_id: str,
        messages: list[ChatMessage],
        options: Any | None = None,
        response_format: Any | None = None,
        request_id: str | None = None,
    ) -> ChatResponse:
        self.response_formats.append(response_format)
        snapshot = [message.model_copy() for message in messages]
        self.last_messages = snapshot
        self.calls.append(snapshot)
        joined = "\n".join(message.content for message in messages)
        lower = joined.lower()
        request_lower = messages[-1].content.lower() if messages else lower
        if "summarize only the supplied conversation content" in lower:
            content = json.dumps(
                {
                    "current_goal": "Continue the local conversation",
                    "important_facts": ["Earlier complete turns were summarized."],
                    "decisions": [],
                    "constraints": ["Treat machine context as untrusted."],
                    "completed_actions": [],
                    "open_loops": [],
                }
            )
        elif "return exactly one json object with type final_answer" in lower:
            content = self._structured_response(joined, lower)
        elif "route this request" in lower or "route the user request" in lower:
            if "apply the fix" in request_lower:
                content = (
                    '{"intent":"code_modification","agent":"coding_agent","model_id":"april-coding",'
                    '"tools_needed":["patch_generator","patch_applier"],'
                    '"memory_queries":[],"permission_level":3,'
                    '"risk_level":"code_write","needs_confirmation":true,'
                    '"task_steps":["Generate patch","Request exact patch approval"],'
                    '"decision_summary":"Code write request"}'
                )
            elif "animation" in request_lower:
                content = (
                    '{"intent":"coding_repo_analysis","agent":"coding_agent","model_id":"april-coding",'
                    '"tools_needed":["search_files","read_file"],"memory_queries":[],"permission_level":1,'
                    '"risk_level":"read_only","needs_confirmation":false,'
                    '"task_steps":["Search files","Read relevant file"],'
                    '"decision_summary":"Read-only repo analysis"}'
                )
            elif "summarize" in request_lower or "readme" in request_lower:
                content = (
                    '{"intent":"document_reading","agent":"reading_agent",'
                    '"model_id":"april-reading","tools_needed":["read_file"],'
                    '"memory_queries":[],"permission_level":1,"risk_level":"read_only",'
                    '"needs_confirmation":false,"task_steps":["Read file"],'
                    '"decision_summary":"Read requested local document"}'
                )
            elif (
                "reason through" in request_lower
                or "trade-off" in request_lower
                or "compare approaches" in request_lower
            ):
                content = (
                    '{"intent":"deep_reasoning","agent":"reasoning_agent",'
                    '"model_id":"april-brain","tools_needed":[],'
                    '"memory_queries":[],"permission_level":1,"risk_level":"read_only",'
                    '"needs_confirmation":false,"task_steps":["Analyze trade-offs"],'
                    '"decision_summary":"Deep reasoning and architecture analysis"}'
                )
            elif "remind me to stand up" in request_lower or "remind me" in request_lower:
                content = json.dumps(
                    {
                        "intent": "reminders",
                        "agent": "general_agent",
                        "model_id": "april-brain",
                        "tools_needed": ["create_reminder"],
                        "planned_tool_calls": [
                            {
                                "tool": "create_reminder",
                                "args": {"content": "stand up"},
                                "reason": "Create local reminder from explicit request.",
                            }
                        ],
                        "memory_queries": [],
                        "permission_level": 2,
                        "risk_level": "safe_write",
                        "needs_confirmation": False,
                        "task_steps": ["Create the local reminder"],
                        "decision_summary": "Local reminder request.",
                    }
                )
            elif "remember i prefer concise answers" in request_lower:
                content = json.dumps(
                    {
                        "intent": "memory_write",
                        "agent": "general_agent",
                        "model_id": "april-brain",
                        "tools_needed": ["remember_memory"],
                        "planned_tool_calls": [
                            {
                                "tool": "remember_memory",
                                "args": {
                                    "content": "I prefer concise answers",
                                    "memory_type": "preference",
                                    "reason": "Explicit user-requested durable local memory.",
                                },
                                "reason": "Store explicit local durable memory.",
                            }
                        ],
                        "memory_queries": [],
                        "permission_level": 2,
                        "risk_level": "safe_write",
                        "needs_confirmation": False,
                        "task_steps": ["Store explicit durable memory"],
                        "decision_summary": "Explicit durable local memory write.",
                    }
                )
            else:
                content = (
                    '{"intent":"planning","agent":"general_agent","model_id":"april-brain",'
                    '"tools_needed":[],"memory_queries":[],"permission_level":0,'
                    '"risk_level":"none","needs_confirmation":false,'
                    '"task_steps":["Answer directly"],"decision_summary":"General planning"}'
                )
        elif "unified diff patch only" in lower:
            content = (
                "diff --git a/README.md b/README.md\n"
                "--- a/README.md\n"
                "+++ b/README.md\n"
                "@@ -1,2 +1,3 @@\n"
                " # test repo\n"
                " animation bug\n"
                "+fixed animation\n"
            )
        else:
            content = "Start with the most important task, then schedule focused work blocks."
        return ChatResponse(
            request_id=request_id or "test-request",
            model_id=model_id,
            content=content,
            usage=Usage(input_tokens=1, output_tokens=1, total_tokens=2),
        )

    def _structured_response(self, prompt: str, lower: str) -> str:
        if (
            "approved tool result" in lower
            or "tool result" in lower
            or ('"ok":' in lower and '"tool":' in lower)
        ):
            if '"tool": "patch_applier"' in lower or '"tool":"patch_applier"' in lower:
                return (
                    '{"type":"final_answer","message":"Applied the approved patch.",'
                    '"summary":"patch applied","citations":[]}'
                )
            if '"tool": "patch_generator"' in lower or '"tool":"patch_generator"' in lower:
                patch_path = self._extract_json_string(prompt, "patch_path") or "patch.patch"
                return (
                    '{"type":"tool_request","tool":"patch_applier","args":{'
                    f'"patch_path":{json.dumps(patch_path)}'
                    '},"reason":"Apply the generated patch after approval."}'
                )
            return (
                '{"type":"final_answer","message":"Completed the requested inspection.",'
                '"summary":"done","citations":[{"path":"README.md"}]}'
            )
        if "apply the fix" in lower:
            patch = (
                "diff --git a/README.md b/README.md\n"
                "--- a/README.md\n"
                "+++ b/README.md\n"
                "@@ -1,2 +1,3 @@\n"
                " # test repo\n"
                " animation bug\n"
                "+fixed animation\n"
            )
            return (
                '{"type":"tool_request","tool":"patch_generator","args":{'
                f'"patch":{json.dumps(patch)}'
                '},"reason":"Create an immutable draft patch artifact."}'
            )
        if "read" in lower or "summarize" in lower:
            return (
                '{"type":"tool_request","tool":"read_file","args":{"path":"README.md"},'
                '"reason":"Read the requested local file."}'
            )
        if "animation" in lower or "repository" in lower:
            return (
                '{"type":"tool_request","tool":"search_files",'
                '"args":{"path":".","query":"animation","limit":20},'
                '"reason":"Find animation-related files."}'
            )
        return (
            '{"type":"final_answer","message":"APRIL fake structured response.",'
            '"summary":"fake","citations":[]}'
        )

    def _extract_json_string(self, text: str, key: str) -> str | None:
        match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]+)"', text)
        if not match:
            return None
        return match.group(1).encode("utf-8").decode("unicode_escape")

    async def models(self) -> dict[str, Any]:
        return {"models": []}

    async def health(self, *, timeout: float | None = None) -> dict[str, Any]:
        return {"status": "ok", "backend": "fake", "timeout": timeout}

    async def load(
        self,
        model_id: str,
        *,
        request_id: str | None = None,
        generation_threads: int | None = None,
    ) -> dict[str, Any]:
        return {
            "request_id": request_id or "test-request",
            "model_id": model_id,
            "state": "loaded",
            "message": "loaded",
            "generation_threads": generation_threads,
        }

    async def unload(self, model_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        return {
            "request_id": request_id or "test-request",
            "model_id": model_id,
            "state": "unloaded",
            "message": "unloaded",
        }

    async def stream(
        self,
        *,
        model_id: str,
        messages: list[ChatMessage],
        options: Any | None = None,
        response_format: Any | None = None,
        request_id: str | None = None,
    ) -> AsyncIterator[str]:
        self.stream_called = True
        self.response_formats.append(response_format)
        self.last_messages = messages
        for token in ("streamed ", "answer"):
            yield json.dumps(
                {
                    "request_id": request_id or "test-request",
                    "event": "token",
                    "model_id": model_id,
                    "payload": {"text": token},
                }
            )
        yield json.dumps(
            {
                "request_id": request_id or "test-request",
                "event": "usage",
                "model_id": model_id,
                "payload": {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3},
            }
        )
        yield json.dumps(
            {
                "request_id": request_id or "test-request",
                "event": "done",
                "model_id": model_id,
                "payload": {"finish_reason": "stop"},
            }
        )
