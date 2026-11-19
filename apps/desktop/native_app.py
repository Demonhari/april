"""Single-process macOS desktop host.

The WebView only loads packaged, local assets. HTTP routing is retained IN PROCESS
as a compatibility layer while domain methods migrate to a native controller.
No Uvicorn process, TCP API listener, local inference server, or phone gateway is
started. Separate sandboxed tool/job worker processes remain security boundaries.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import copy
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from contextlib import AsyncExitStack, suppress
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from apps.desktop.airpods_auto_voice import AirPodsAutoVoice
from apps.desktop.conversation_mode import ConversationModeSettings
from apps.desktop.diagnostics import ACTIONS, event, valid_error_type
from apps.desktop.mac_speech import MacSpeechPlayback
from apps.desktop.reply_logging import ReplyLogging
from apps.desktop.voice_style import AprilVoiceStyle
from apps.desktop.voice_wake import DesktopVoiceWake
from apps.desktop.web_assets import bundled_desktop_html
from april_common.audit import audit_startup_decision
from april_common.service_health import ServiceHealthResult
from april_common.settings import get_settings
from services.api.application import create_application
from services.api.dependencies import build_container
from services.api.readiness import readiness_payload
from services.april_runtime.server import create_app as create_runtime_app
from services.tri_triag.chatgpt_signin import CHATGPT_ERROR_REASONS

_WEB_ROOT = Path(__file__).resolve().parent / "web"
_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
# No browser should ever forward arbitrary origins or network locations to Core.
_MAX_PATH_LENGTH = 2048
_MAX_OAUTH_CALLBACK_PATH_LENGTH = 4096
_MAX_BINARY_BYTES = 1_000_000
_VERIFY_JS_SCREENS = frozenset(
    {
        "brain.roles",
        "brain.workflows",
        "brain.test",
        "brain.projects",
        "brain.projects-edit",
        "brain.setup",
        "brain.run-needs-decision",
        "brain.usage",
        "connections",
        "voice",
        "chat",
    }
)
_VERIFY_RUN_FAILURE_REASONS = frozenset(
    {
        "provider_unavailable",
        "rate_limited",
        "cli_cannot_sandbox",
        "reviewer_limit_reached",
        "project_required",
        "tests_failed",
    }
)


def _verification_run_failure_reason(state: object, reason: object) -> str:
    """Return a fixed run failure code for the local verification report."""
    if state not in {"failed", "cancelled", "rejected"}:
        return "fix_run_timeout"
    if isinstance(reason, str) and reason in _VERIFY_RUN_FAILURE_REASONS:
        return reason
    return "provider_unavailable"


def _without_verify_scratch(config: object) -> dict[str, object] | None:
    """Remove the verify scratch project and restore the disabled preview graph."""
    if not isinstance(config, dict):
        return None
    workflows = config.get("workflows")
    projects = config.get("projects")
    if not isinstance(workflows, list) or not isinstance(projects, list):
        return None
    result = copy.deepcopy(config)
    result["projects"] = [
        project
        for project in projects
        if not isinstance(project, dict) or project.get("id") != "verify-scratch"
    ]
    for workflow in result["workflows"]:
        if not isinstance(workflow, dict) or workflow.get("id") != "fix-code":
            continue
        workflow["enabled"] = False
        for node in workflow.get("nodes", []):
            if isinstance(node, dict) and node.get("type") == "dev.worktree_create":
                node["config"] = {}
    return result


def _verification_approval_run_id(runs: object) -> str | None:
    """Select only the currently configured verify scratch Fix Code approval."""
    if not isinstance(runs, list):
        return None
    for run in runs:
        if (
            isinstance(run, dict)
            and run.get("project_id") == "verify-scratch"
            and run.get("workflow_id") == "fix-code"
            and run.get("state") == "awaiting_approval"
            and isinstance(run.get("run_id"), str)
        ):
            return str(run["run_id"])
    return None


def _verification_pending_scratch_run_ids(runs: object) -> list[str]:
    """Select only pending verify scratch runs for normal-API rejection."""
    if not isinstance(runs, list):
        return []
    return [
        str(run["run_id"])
        for run in runs
        if isinstance(run, dict)
        and run.get("project_id") == "verify-scratch"
        and run.get("workflow_id") == "fix-code"
        and run.get("state") in {"needs_decision", "awaiting_approval"}
        and isinstance(run.get("run_id"), str)
    ]


def _verification_home(configured_home: Path) -> Path | None:
    if os.environ.get("APRIL_PROFILE") != "verify" or configured_home.is_symlink():
        return None
    try:
        home = configured_home.resolve(strict=False)
        expected = (Path.home() / "Library" / "Application Support" / "APRIL-verify").resolve(
            strict=False
        )
    except OSError:
        return None
    return home if home == expected else None


def _default_verification_github_factory(home: Path) -> tuple[Any, Any]:
    from services.brain.github_catalog import GitHubCatalog
    from services.brain.github_context import GitHubContext

    catalog = GitHubCatalog(home)
    return catalog, GitHubContext(catalog)


_verification_github_factory = _default_verification_github_factory


def _verification_preview_outcome(
    repo_found: bool, preview: str, state: str, kind: str
) -> tuple[bool, str | None]:
    if not repo_found:
        return False, "repo_not_found"
    if state != "success":
        return False, "github_check_failed"
    if kind == "multiple":
        return False, "ambiguous"
    if kind != "single":
        return False, "no_match"
    if "README:" not in preview or "[END UNTRUSTED REPOSITORY DATA]" not in preview:
        return False, "github_check_failed"
    return True, None


def _verification_context_size_bucket(size: int) -> str:
    if size <= 0:
        return "0"
    if size <= 1000:
        return "1-1000"
    if size <= 5000:
        return "1001-5000"
    return "5001+"


def _safe_js_source(value: object) -> str:
    if not isinstance(value, str):
        return "unknown"
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    return name[:100] if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) else "unknown"


def _safe_js_stack(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    frames: list[str] = []
    for line in value[:5]:
        if not isinstance(line, str):
            continue
        match = re.search(r"([^/:\\]+\.(?:js|html)):(\d+):(\d+)", line)
        if match:
            frames.append(
                f"{_safe_js_source(match.group(1))}:{int(match.group(2))}:{int(match.group(3))}"
            )
    return frames


_VERIFY_JS_CAPTURE = """<script>
(() => {
  const pending = [];
  function send(payload) {
    const api = window.pywebview && window.pywebview.api;
    if (api && typeof api.verification_js_error === "function") {
      Promise.resolve(api.verification_js_error(payload)).catch(() => {});
    } else if (pending.length < 20) pending.push(payload);
  }
  function report(message, source, line, column, error) {
    const stack = error && typeof error.stack === "string"
      ? error.stack.split("\\n").slice(0, 5) : [];
    send({message: String(message || "JavaScript error").slice(0, 1000),
      source: String(source || ""), line: Number(line) || 0,
      column: Number(column) || 0, stack});
  }
  window.addEventListener("error", event =>
    report(event.message, event.filename, event.lineno, event.colno, event.error));
  window.addEventListener("unhandledrejection", event => {
    const reason = event.reason;
    report(reason && reason.message ? reason.message : String(reason),
      "", 0, 0, reason);
  });
  window.addEventListener("pywebviewready", () => {
    while (pending.length) send(pending.shift());
  });
})();
</script>"""


def _safe_path(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid native action path.")
    parsed = urlsplit(value)
    max_length = (
        _MAX_OAUTH_CALLBACK_PATH_LENGTH if parsed.path == "/auth/callback" else _MAX_PATH_LENGTH
    )
    if (
        not value.startswith("/")
        or value.startswith("//")
        or len(value) > max_length
        or any(ord(char) < 32 for char in value)
        or parsed.scheme
        or parsed.netloc
    ):
        raise ValueError("Invalid native action path.")
    return value


def _failure(code: str, message: str, status: int = 409) -> dict[str, Any]:
    return {
        "ok": False,
        "status": status,
        "data": None,
        "error": {"code": code, "message": message},
    }


def _oauth_callback_body(success: bool, reason: object = None, error_type: object = None) -> bytes:
    """Build fixed callback HTML with only an allowlisted reason code."""
    if success:
        message = "APRIL connection received. Return to the desktop application."
    else:
        safe_reason = (
            reason if isinstance(reason, str) and reason in CHATGPT_ERROR_REASONS else "other"
        )
        safe_type = (
            f", {error_type}"
            if safe_reason == "internal_error" and valid_error_type(error_type)
            else ""
        )
        message = (
            f"APRIL sign-in failed (reason: {safe_reason}{safe_type}). Return to the application."
        )
    return (
        "<!doctype html><meta charset='utf-8'><title>APRIL</title><p>" + escape(message) + "</p>"
    ).encode("utf-8")


def _oauth_callback_failure(outcome: dict[str, Any]) -> tuple[str, object]:
    """Classify and diagnose native callback failures without reflecting data."""
    error = outcome.get("error")
    if not isinstance(error, dict):
        error = {}
    reason = error.get("reason")
    error_type = error.get("error_type")
    if isinstance(reason, str) and reason in CHATGPT_ERROR_REASONS:
        return reason, error_type
    code = error.get("code")
    reason = {
        "invalid_path": "callback_path_rejected",
        "native_unavailable": "native_unavailable",
    }.get(code if isinstance(code, str) else "", "native_error")
    event("chatgpt.signin", state="failed", reason=reason)
    return reason, None


class DesktopHost:
    """Own Core, hosted Runtime and their async lifecycle on one background loop."""

    def __init__(self) -> None:
        self.settings = get_settings()
        home = Path(getattr(self.settings, "home", Path.home() / ".april"))
        self.voice_style = AprilVoiceStyle(home)
        self.reply_logging = ReplyLogging(home)
        self.airpods = AirPodsAutoVoice(home, voice_style=self.voice_style)
        self.conversation_settings = ConversationModeSettings(home)
        self.mac_speech = MacSpeechPlayback(self.airpods, self.voice_style)
        self.voice_wake = DesktopVoiceWake(
            home,
            self.airpods,
            voice_style=self.voice_style,
            conversation_enabled=lambda: self.conversation_settings.enabled,
        )
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="april-desktop-engine", daemon=True
        )
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._stack = AsyncExitStack()
        self._transport: httpx.ASGITransport | None = None
        self._streams: dict[
            str, tuple[asyncio.Queue[dict[str, Any] | None], asyncio.Task[None]]
        ] = {}
        self._oauth_lock = threading.Lock()
        self._oauth_server: ThreadingHTTPServer | None = None
        self._oauth_thread: threading.Thread | None = None
        self._oauth_expiry: threading.Timer | None = None
        self._window: Any | None = None

    def pick_project_folder(self) -> dict[str, object]:
        """Open an owner-driven native folder picker and return only a git root."""
        window = self._window
        if window is None or sys.platform != "darwin":
            return {"ok": False, "error": "picker_unavailable"}
        try:
            import webview

            selected = window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
            if not selected:
                return {"ok": False, "error": "cancelled"}
            from services.brain.projects import is_git_repository

            candidate = Path(selected[0]).resolve(strict=True)
            if not candidate.is_dir() or not is_git_repository(candidate):
                return {"ok": False, "error": "project_not_git"}
            return {"ok": True, "path": str(candidate)}
        except Exception:
            return {"ok": False, "error": "picker_failed"}

    def pick_worktree_folder(self) -> dict[str, object]:
        """Open a folder picker for a validated worktree root."""
        window = self._window
        if window is None or sys.platform != "darwin":
            return {"ok": False, "error": "picker_unavailable"}
        try:
            import webview

            selected = window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
            if not selected:
                return {"ok": False, "error": "cancelled"}
            candidate = Path(selected[0]).resolve(strict=True)
            if not candidate.is_dir():
                return {"ok": False, "error": "folder_unavailable"}
            return {"ok": True, "path": str(candidate)}
        except Exception:
            return {"ok": False, "error": "picker_failed"}

    def open_brain_worktree(self, run_id: str) -> bool:
        """Open only a persisted APRIL run worktree in Finder."""
        if sys.platform != "darwin" or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", run_id):
            return False
        try:
            record_path = Path(self.settings.home) / "data" / "brain" / "runs" / run_id / "run.json"
            record = json.loads(record_path.read_text(encoding="utf-8"))
            raw_target = record.get("worktree_path")
            raw_root = record.get("worktree_root")
            if not isinstance(raw_target, str) or not isinstance(raw_root, str):
                return False
            resolved_root = Path(raw_root).resolve(strict=True)
            resolved_target = Path(raw_target).resolve(strict=True)
            legacy_root = (Path(self.settings.home) / "data" / "brain" / "worktrees").resolve(
                strict=False
            )
            if resolved_root != legacy_root:
                from services.brain.config import BrainConfigStore
                from services.brain.worktree_folder import validate_worktree_folder

                brain = BrainConfigStore(Path(self.settings.home)).load()
                project_id = record.get("project_id")
                project = next(
                    (item for item in brain.projects if item.get("id") == project_id), None
                )
                if project is None:
                    return False
                validate_worktree_folder(
                    str(resolved_root), home=Path(self.settings.home), projects=[project]
                )
            resolved_target.relative_to(resolved_root)
            if resolved_target.parent != resolved_root or resolved_target.name != run_id:
                return False
            if not resolved_target.is_dir():
                return False
            branch = subprocess.run(
                ["git", "-C", str(resolved_target), "branch", "--show-current"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
            )
            if branch.returncode or not branch.stdout.strip().startswith("april/"):
                return False
            subprocess.Popen(["/usr/bin/open", str(resolved_target)], shell=False)
            return True
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            json.JSONDecodeError,
            subprocess.SubprocessError,
        ):
            return False

    def start(self) -> None:
        if self.settings.runtime.backend != "hosted":
            raise RuntimeError("Native APRIL is hosted-only; local inference is disabled.")
        decision = audit_startup_decision(self.settings)
        if not decision.accepted:
            raise RuntimeError(decision.operator_message)
        self.airpods.start()
        self._thread.start()
        if not self._ready.wait(timeout=45):
            raise RuntimeError("APRIL desktop engine did not start.")
        if self._startup_error is not None:
            raise RuntimeError(
                "APRIL desktop engine failed to initialize."
            ) from self._startup_error

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._initialize())
        except Exception as exc:
            event("app.failed", state="failed", reason="app_exception")
            self._startup_error = exc
            self._ready.set()
            self._loop.run_until_complete(self._stack.aclose())
            self._loop.close()
            return
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            for _queue, task in self._streams.values():
                task.cancel()
            self._loop.run_until_complete(self._stack.aclose())
            self._loop.close()

    async def _initialize(self) -> None:
        runtime = create_runtime_app()
        await self._stack.enter_async_context(runtime.router.lifespan_context(runtime))
        runtime_transport = httpx.ASGITransport(app=runtime)

        # An in-process readiness probe is not a TCP probe. Keep honest
        # readiness by checking the real Runtime adapter through its client.
        def in_process_probe(*_args: Any, **_kwargs: Any) -> ServiceHealthResult:
            return ServiceHealthResult(
                ok=True, status_code=200, reason="in_process", message="Embedded Runtime"
            )

        async def inspect(active: Any) -> dict[str, Any]:
            return await readiness_payload(active, probe_service_health_fn=in_process_probe)

        core = create_application(
            container_builder=lambda: build_container(runtime_transport=runtime_transport),
            readiness_payload=inspect,
        )
        await self._stack.enter_async_context(core.router.lifespan_context(core))
        if core.state.container is None:
            raise RuntimeError("APRIL Core dependencies did not initialize.")
        self._transport = httpx.ASGITransport(app=core)
        event("app.ready", state="ready")

    def _submit(self, coroutine: Any, *, timeout: float = 180) -> Any:
        if not self._ready.is_set() or self._startup_error or self._transport is None:
            raise RuntimeError("APRIL desktop engine is not available.")
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=timeout)

    async def _request(
        self, method: str, path: str, body: Any = None, raw_type: str | None = None
    ) -> dict[str, Any]:
        assert self._transport is not None
        headers = {"Authorization": "Bearer " + (self.settings.api.token or "")}
        options: dict[str, Any] = {}
        if raw_type == "audio/wav":
            if not isinstance(body, str):
                return _failure("invalid_audio", "Audio payload is not valid.", 400)
            try:
                audio = base64.b64decode(body, validate=True)
            except (ValueError, binascii.Error):
                return _failure("invalid_audio", "Audio payload is not valid.", 400)
            if len(audio) > _MAX_BINARY_BYTES:
                return _failure("audio_too_large", "Audio exceeds the input limit.", 413)
            headers["Content-Type"] = "audio/wav"
            options["content"] = audio
        elif raw_type == "application/json" and isinstance(body, str):
            headers["Content-Type"] = "application/json"
            options["content"] = body.encode("utf-8")
        elif method in {"POST", "PUT", "PATCH"}:
            payload = dict(body) if isinstance(body, dict) else body
            if (
                method == "POST"
                and path in {"/chat", "/chat/stream", "/voice/input"}
                and isinstance(payload, dict)
                and (payload.get("origin") == "voice" or path == "/voice/input")
            ):
                payload["voice_brain"] = self.conversation_settings.voice_brain
            options["json"] = payload if payload is not None else {}
        async with httpx.AsyncClient(
            transport=self._transport,
            base_url="http://april.desktop",
            timeout=self.settings.runtime.request_timeout_seconds,
        ) as client:
            response = await client.request(method, path, headers=headers, **options)
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                data = response.json()
            except ValueError:
                return _failure("invalid_response", "APRIL returned invalid data.", 502)
            if path == "/capabilities" and isinstance(data, dict):
                # /events is long-lived SSE; UI instead polls on native transport.
                features = data.get("features")
                if isinstance(features, dict):
                    features["events"] = False
        elif response.is_success:
            data = {
                "base64": base64.b64encode(response.content).decode("ascii"),
                "type": content_type,
            }
        else:
            data = None
        if response.is_success:
            return {"ok": True, "status": response.status_code, "data": data, "error": None}
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            code, message = str(err.get("code", "error")), str(err.get("message", ""))
        else:
            detail = data.get("detail") if isinstance(data, dict) else None
            code, message = str(detail or "request_failed"), str(detail or "Request failed.")
        failure = _failure(code[:100], message[:400], response.status_code)
        if path == "/brain" and response.status_code == 422 and isinstance(data, dict):
            from services.brain.config import BRAIN_ERROR_CODES

            errors = data.get("errors")
            first = errors[0] if isinstance(errors, list) and errors else None
            reason = first.get("code") if isinstance(first, dict) else None
            if isinstance(reason, str) and reason in BRAIN_ERROR_CODES:
                failure["error"]["code"] = reason
                failure["data"] = data
        if urlsplit(path).path == "/auth/callback":
            reason = response.headers.get("X-APRIL-Auth-Reason")
            if reason in CHATGPT_ERROR_REASONS:
                failure["error"]["reason"] = reason
                error_type = response.headers.get("X-APRIL-Auth-Error-Type")
                if reason == "internal_error" and valid_error_type(error_type):
                    failure["error"]["error_type"] = error_type
        return failure

    def request(
        self, method: str, path: str, body: Any = None, raw_type: str | None = None
    ) -> dict[str, Any]:
        try:
            if method not in _ALLOWED_METHODS:
                return _failure("unsupported_method", "Unsupported operation.", 405)
            path = _safe_path(path)
            # OAuth is the sole exceptional, short-lived loopback listener.
            if method == "POST" and path == "/connections/chatgpt/start":
                self._ensure_oauth_callback()
            result = self._submit(self._request(method, path, body, raw_type))
            if method == "POST" and path == "/connections/chatgpt/start" and not result["ok"]:
                self._stop_oauth_callback()
            return result
        except ValueError:
            return _failure("invalid_path", "Invalid desktop request.", 400)
        except (RuntimeError, OSError):
            return _failure("native_unavailable", "APRIL desktop is not ready.", 503)
        except Exception:
            return _failure("native_error", "APRIL could not complete this request.", 500)

    async def _pump_stream(
        self,
        stream_id: str,
        path: str,
        body: dict[str, Any],
        queue: asyncio.Queue[dict[str, Any] | None],
    ) -> None:
        try:
            assert self._transport is not None
            async with (
                httpx.AsyncClient(
                    transport=self._transport,
                    base_url="http://april.desktop",
                    timeout=self.settings.runtime.request_timeout_seconds,
                ) as client,
                client.stream(
                    "POST",
                    path,
                    json=body,
                    headers={"Authorization": "Bearer " + (self.settings.api.token or "")},
                ) as response,
            ):
                if response.status_code >= 400:
                    await queue.put(
                        {
                            "event": "error",
                            "payload": {
                                "code": "chat_unavailable",
                                "message": "APRIL could not start chat.",
                            },
                        }
                    )
                    return
                async for line in response.aiter_lines():
                    if line.startswith("data:"):
                        try:
                            event = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if isinstance(event, dict) and isinstance(event.get("event"), str):
                            await queue.put(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            await queue.put(
                {
                    "event": "error",
                    "payload": {
                        "code": "native_stream_failed",
                        "message": "APRIL could not finish this response.",
                    },
                }
            )
        finally:
            await queue.put(None)

    async def _open_stream(self, path: str, body: Any) -> dict[str, Any]:
        if path != "/chat/stream" or not isinstance(body, dict):
            return _failure("unsupported_stream", "This stream is unavailable.", 404)
        body = dict(body)
        if body.get("origin") == "voice":
            body["voice_brain"] = self.conversation_settings.voice_brain
        stream_id = uuid.uuid4().hex
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        task = asyncio.create_task(self._pump_stream(stream_id, path, body, queue))
        self._streams[stream_id] = (queue, task)
        return {"ok": True, "id": stream_id}

    def stream_start(self, path: str, body: Any) -> dict[str, Any]:
        try:
            return self._submit(self._open_stream(_safe_path(path), body), timeout=10)
        except Exception:
            return _failure("native_stream_failed", "Unable to start native chat.", 503)

    async def _next_stream(self, stream_id: str) -> dict[str, Any]:
        item = self._streams.get(stream_id)
        if item is None:
            return {"events": [], "done": True}
        queue, _task = item
        try:
            first = await asyncio.wait_for(queue.get(), timeout=25)
        except TimeoutError:
            return {"events": [], "done": False}
        events: list[dict[str, Any]] = []
        done = False
        if first is None:
            done = True
        else:
            events.append(first)
        while len(events) < 48 and not done:
            try:
                next_item = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if next_item is None:
                done = True
            else:
                events.append(next_item)
        if done:
            self._streams.pop(stream_id, None)
        return {"events": events, "done": done}

    def stream_next(self, stream_id: str) -> dict[str, Any]:
        if not isinstance(stream_id, str) or len(stream_id) != 32:
            return {"events": [], "done": True}
        try:
            return self._submit(self._next_stream(stream_id), timeout=35)
        except Exception:
            return {
                "events": [
                    {
                        "event": "error",
                        "payload": {
                            "code": "native_stream_failed",
                            "message": "APRIL chat disconnected.",
                        },
                    }
                ],
                "done": True,
            }

    async def _cancel_stream(self, stream_id: str) -> None:
        item = self._streams.get(stream_id)
        if item is not None:
            item[1].cancel()

    def stream_cancel(self, stream_id: str) -> None:
        if isinstance(stream_id, str):
            with suppress(Exception):
                self._submit(self._cancel_stream(stream_id), timeout=5)

    def _ensure_oauth_callback(self) -> None:
        with self._oauth_lock:
            if self._oauth_server is not None:
                return
            host = self
            port = self.settings.api.port

            class OAuthHandler(BaseHTTPRequestHandler):
                def do_GET(self) -> None:
                    if len(self.path) > 4096 or urlsplit(self.path).path != "/auth/callback":
                        self.send_error(404)
                        return
                    if self.headers.get("Host", "") not in {
                        f"127.0.0.1:{port}",
                        f"localhost:{port}",
                    }:
                        self.send_error(403)
                        return
                    outcome = host.request("GET", self.path)
                    good = bool(outcome["ok"])
                    if good:
                        reason = error_type = None
                    else:
                        reason, error_type = _oauth_callback_failure(outcome)
                    body = _oauth_callback_body(good, reason, error_type)
                    self.send_response(200 if good else 400)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    threading.Thread(target=host._stop_oauth_callback, daemon=True).start()

                def log_message(self, _format: str, *_args: Any) -> None:
                    pass

            server = ThreadingHTTPServer(("127.0.0.1", port), OAuthHandler)
            server.daemon_threads = True
            self._oauth_server = server
            self._oauth_thread = threading.Thread(
                target=server.serve_forever, name="april-oauth-only", daemon=True
            )
            self._oauth_thread.start()
            self._oauth_expiry = threading.Timer(300, self._stop_oauth_callback)
            self._oauth_expiry.daemon = True
            self._oauth_expiry.start()

    def _stop_oauth_callback(self) -> None:
        with self._oauth_lock:
            server = self._oauth_server
            self._oauth_server = None
            timer = self._oauth_expiry
            self._oauth_expiry = None
            if timer is not None and timer is not threading.current_thread():
                timer.cancel()
        if server is not None:
            server.shutdown()
            server.server_close()

    def conversation_route_status(self) -> dict[str, object]:
        """Check fresh CoreAudio endpoints; never infer identity from labels."""
        try:
            snapshot = self.airpods._read_snapshot()
            microphone = snapshot.by_uid(snapshot.input_uid or "")
            output = snapshot.by_uid(snapshot.output_uid or "")
            supported = (
                snapshot.default_input_supported is True
                and snapshot.default_output_supported is True
            )
            airpods = self.airpods.status()
            if airpods.get("active") is True:
                selected = self.airpods.approved_wake_device(snapshot)
                input_ready = bool(
                    supported
                    and selected
                    and microphone
                    and microphone.alive is True
                    and microphone.uid == selected.uid
                )
                output_ready = bool(
                    supported
                    and selected
                    and output
                    and output.alive is True
                    and output.uid == selected.uid
                )
            else:
                input_ready = bool(
                    supported
                    and microphone
                    and microphone.alive is True
                    and not microphone.bluetooth
                    and microphone.transport == "bltn"
                )
                output_ready = bool(
                    supported
                    and output
                    and output.alive is True
                    and not output.bluetooth
                    and output.transport == "bltn"
                )
            return {
                "input_ready": input_ready,
                "output_ready": output_ready,
                "input_route": "bluetooth"
                if input_ready and microphone and microphone.bluetooth
                else "built_in"
                if input_ready
                else "missing",
                "output_route": "bluetooth"
                if output_ready and output and output.bluetooth
                else "built_in"
                if output_ready
                else "missing",
            }
        except (OSError, AttributeError, ValueError):
            return {
                "input_ready": False,
                "output_ready": False,
                "input_route": "missing",
                "output_route": "missing",
            }

    def stop(self) -> None:
        self.voice_wake.stop()
        self.mac_speech.stop_reply()
        self.airpods.stop()
        self._stop_oauth_callback()
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=20)


class NativeBridge:
    """WebView-facing object. Only typed local actions; never exposes a bearer key."""

    def __init__(self, host: DesktopHost) -> None:
        self._host = host
        self._last_dictation_finished = 0.0
        self._speech_seq_seen = 0

    def verification_js_error(self, payload: object) -> bool:
        """Append bounded WebView errors only to the explicit verify log."""
        home = _verification_home(Path(self._host.settings.home))
        expected_log = Path.home() / "Library" / "Logs" / "APRIL-verify" / "live.log"
        configured_log = os.environ.get("APRIL_LOG_PATH")
        if (
            home is None
            or not isinstance(payload, dict)
            or configured_log is None
            or Path(configured_log).expanduser() != expected_log
            or expected_log.is_symlink()
        ):
            return False
        message = payload.get("message")
        message_text = (
            "".join(char for char in message if ord(char) >= 32)[:1000]
            if isinstance(message, str)
            else "JavaScript error"
        )
        line = payload.get("line")
        column = payload.get("column")
        if type(line) is not int or not 0 <= line <= 1_000_000:
            line = 0
        if type(column) is not int or not 0 <= column <= 1_000_000:
            column = 0
        record = {
            "ts": time.time(),
            "event": "verify.javascript",
            "message": message_text,
            "source": _safe_js_source(payload.get("source")),
            "line": line,
            "col": column,
            "stack": _safe_js_stack(payload.get("stack")),
        }
        expected_log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        expected_log.parent.chmod(0o700)
        descriptor = os.open(
            expected_log,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            metadata = os.fstat(descriptor)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or metadata.st_nlink != 1
            ):
                return False
            os.fchmod(descriptor, 0o600)
            os.write(descriptor, (json.dumps(record, separators=(",", ":")) + "\n").encode())
        finally:
            os.close(descriptor)
        return True

    def verification_screen_ready(self, screen: object, count: object) -> bool:
        """Record only fixed screen names and element counts under verify data."""
        home = _verification_home(Path(self._host.settings.home))
        valid_screen = isinstance(screen, str) and (
            screen in _VERIFY_JS_SCREENS
            or re.fullmatch(r"brain\.editor:[A-Za-z0-9_-]{1,64}", screen) is not None
        )
        if home is None or not valid_screen or type(count) is not int or not 0 <= count <= 100_000:
            return False
        assert isinstance(screen, str)
        minimums = {
            "brain.roles": 4,
            "brain.workflows": 1,
            "brain.test": 1,
            "brain.projects": 1,
            "brain.projects-edit": 1,
            "brain.setup": 5,
            "brain.run-needs-decision": 1,
            "brain.usage": 1,
            "connections": 1,
            "voice": 1,
            "chat": 1,
        }
        minimum = 1 if screen.startswith("brain.editor:") else minimums[screen]
        directory = home / "data" / "verify-live" / "screens"
        if any(
            path.is_symlink() for path in (home / "data", home / "data" / "verify-live", directory)
        ):
            return False
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory / (screen.replace(":", "-").replace(".", "-") + ".json")
        if target.is_symlink():
            return False
        temporary = target.with_suffix(".tmp")
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            payload = {"screen": screen, "count": count, "ready": count >= minimum}
            os.write(fd, json.dumps(payload).encode())
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        os.replace(temporary, target)
        return count >= minimum

    def verification_run_card(self) -> dict[str, object]:
        """Return the current verify scratch decision run for its screenshot."""
        if os.environ.get("APRIL_PROFILE") != "verify":
            return {"ok": False}
        home = _verification_home(Path(self._host.settings.home))
        if home is None:
            return {"ok": False}
        result_path = home / "data" / "verify-live" / "core.json"
        try:
            report = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ok": False}
        run_id = report.get("fix_code_run_id") if isinstance(report, dict) else None
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            return {"ok": False}
        response = self.request("GET", f"/brain/runs/{run_id}")
        run = response.get("data")
        if (
            response.get("ok") is True
            and isinstance(run, dict)
            and run.get("run_id") == run_id
            and run.get("project_id") == "verify-scratch"
            and run.get("state") == "needs_decision"
        ):
            return {"ok": True, "run": run}
        return {"ok": False}

    @staticmethod
    def _owner_model_choices() -> dict[str, str]:
        """Read only selected ChatGPT model slugs from the owner Brain file."""
        owner_file = (
            Path.home()
            / "Library"
            / "Application Support"
            / "APRIL"
            / "personal-preview"
            / "data"
            / "brain.json"
        )
        try:
            if owner_file.is_symlink():
                return {}
            metadata = owner_file.stat()
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
                return {}
            raw = json.loads(owner_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        roles = raw.get("roles") if isinstance(raw, dict) else None
        if not isinstance(roles, dict):
            return {}
        choices: dict[str, str] = {}
        for name in ("everyday", "deep_thinker"):
            role = roles.get(name)
            model = role.get("model") if isinstance(role, dict) else None
            if (
                isinstance(role, dict)
                and role.get("provider") == "openai_chatgpt_plan"
                and isinstance(model, str)
                and 0 < len(model) <= 128
            ):
                choices[name] = model
        return choices

    def _verify_connections(self, config: dict[str, object]) -> dict[str, str]:
        roles = config.get("roles")
        copied = self._owner_model_choices()
        if isinstance(roles, dict):
            for name, model in copied.items():
                role = roles.get(name)
                if isinstance(role, dict) and role.get("provider") == "openai_chatgpt_plan":
                    role["model"] = model
            if copied:
                self.request("PUT", "/brain", config)
        outcomes: dict[str, str] = {}
        for lane in ("openai_chatgpt_plan", "codex_cli", "claude_code_cli"):
            result = self.request("POST", f"/connections/{lane}/verify", {})
            if result.get("ok") is True:
                outcomes[lane] = "connected"
                continue
            error = result.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            outcomes[lane] = (
                code
                if isinstance(code, str)
                and code
                in {
                    "connection_required",
                    "model_required",
                    "model_not_permitted",
                    "model_discovery_failed",
                    "paid_consent_required",
                    "spend_cap_reached",
                    "rate_limited",
                    "provider_unavailable",
                }
                else "verify_failed"
            )
        return outcomes

    def _verify_scratch_fix_code(self, home: Path) -> dict[str, object]:
        """Run Fix Code through Core against an isolated throwaway Git repo."""
        if _verification_home(Path(self._host.settings.home)) != home:
            return {"state": "failed", "reason": "verify_profile_required"}
        scratch_root = home / "verify-scratch"
        if scratch_root.is_symlink():
            return {"state": "failed", "reason": "scratch_path_invalid"}
        scratch_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        scratch = scratch_root / uuid.uuid4().hex
        repo = scratch / "repo"
        repo.mkdir(mode=0o700, parents=True)
        environment = os.environ.copy()
        environment.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "APRIL Verify",
                "GIT_AUTHOR_EMAIL": "verify@localhost",
                "GIT_COMMITTER_NAME": "APRIL Verify",
                "GIT_COMMITTER_EMAIL": "verify@localhost",
            }
        )

        def git(args: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["/usr/bin/git", *args],
                cwd=repo,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                shell=False,
                timeout=30,
                check=False,
            )

        run_id: str | None = None
        try:
            (repo / "adder.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (repo / "test_adder.py").write_text(
                "import unittest\nfrom adder import add\n\n"
                "class AddTests(unittest.TestCase):\n"
                "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n",
                encoding="utf-8",
            )
            failing_test = home / "data" / "verify-live" / "fail_tests.py"
            failing_test.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            failing_test.write_text("raise SystemExit(1)\n", encoding="utf-8")
            os.chmod(failing_test, 0o600)
            for args in (
                ["init", "-b", "main"],
                ["add", "adder.py", "test_adder.py"],
                ["commit", "-m", "initial scratch fixture"],
            ):
                completed = git(args)
                if completed.returncode:
                    return {"state": "failed", "reason": "scratch_git_failed"}
            base_commit = git(["rev-parse", "main"]).stdout.strip()
            project = {
                "id": "verify-scratch",
                "name": "APRIL verify scratch",
                "repo_path": str(repo.resolve()),
                "base_branch": "main",
                # This verifier-owned command cannot be changed by the coder in
                # its worktree. It forces the real Fix Code graph through both
                # bounded repair rounds and into needs_decision.
                "test_commands": [[sys.executable, str(failing_test)]],
                "allow_push": False,
                "max_parallel_runs": 1,
                "is_self": False,
                "is_scratch": True,
            }
            registered = self.request("POST", "/brain/projects", project)
            if registered.get("ok") is not True:
                return {"state": "failed", "reason": "scratch_project_rejected"}
            brain_response = self.request("GET", "/brain")
            brain = brain_response.get("data")
            config = brain.get("config") if isinstance(brain, dict) else None
            workflows = config.get("workflows") if isinstance(config, dict) else None
            if not isinstance(workflows, list):
                return {"state": "failed", "reason": "brain_unavailable"}
            fix = next(
                (row for row in workflows if isinstance(row, dict) and row.get("id") == "fix-code"),
                None,
            )
            if not isinstance(fix, dict):
                return {"state": "failed", "reason": "fix_workflow_missing"}
            fix["enabled"] = True
            for node in fix.get("nodes", []):
                if isinstance(node, dict) and node.get("type") == "dev.worktree_create":
                    node["config"] = {"project_id": "verify-scratch"}
            saved = self.request("PUT", "/brain", config)
            if saved.get("ok") is not True:
                return {"state": "failed", "reason": "fix_workflow_invalid"}

            before_data = self.request("GET", "/brain/runs").get("data")
            before_rows = before_data.get("runs") if isinstance(before_data, dict) else None
            prior_run_ids = (
                {
                    item.get("run_id")
                    for item in before_rows
                    if isinstance(item, dict) and isinstance(item.get("run_id"), str)
                }
                if isinstance(before_rows, list)
                else set()
            )

            stream = self._host.stream_start(
                "/chat/stream",
                {
                    "message": "fix: make add() return a+b",
                    "conversation_id": "verify-" + uuid.uuid4().hex,
                    "origin": "text",
                },
            )
            if stream.get("ok") is not True or not isinstance(stream.get("id"), str):
                return {"state": "failed", "reason": "fix_stream_unavailable"}
            stream_id = stream["id"]
            stream_done = False
            terminal_state: str | None = None
            terminal_reason: str | None = None
            next_run_poll = 0.0
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                batch = self._host.stream_next(stream_id)
                events = batch.get("events", []) if isinstance(batch, dict) else []
                for item in events if isinstance(events, list) else []:
                    if not isinstance(item, dict) or item.get("event") != "workflow_run":
                        continue
                    payload = item.get("payload")
                    run = payload.get("run") if isinstance(payload, dict) else None
                    if not isinstance(run, dict):
                        continue
                    candidate_id = run.get("run_id")
                    if isinstance(candidate_id, str):
                        run_id = candidate_id
                    candidate_state = run.get("state")
                    if candidate_state in {"failed", "cancelled", "rejected", "needs_decision"}:
                        terminal_state = candidate_state
                        candidate_reason = run.get("reason")
                        if isinstance(candidate_reason, str):
                            terminal_reason = candidate_reason
                    if run.get("state") == "awaiting_approval" and run_id:
                        self.request("POST", f"/brain/runs/{run_id}/reject", {})
                        return {"state": "failed", "reason": "failed_checks_reached_approval"}
                if terminal_state == "needs_decision" and run_id:
                    break
                if time.monotonic() >= next_run_poll and terminal_state is None:
                    next_run_poll = time.monotonic() + 1.0
                    listed = self.request("GET", "/brain/runs").get("data")
                    runs = listed.get("runs") if isinstance(listed, dict) else None
                    current_run = (
                        next(
                            (
                                item
                                for item in runs
                                if isinstance(item, dict)
                                and item.get("project_id") == "verify-scratch"
                                and item.get("workflow_id") == "fix-code"
                                and item.get("run_id") not in prior_run_ids
                                and item.get("state")
                                in {"needs_decision", "awaiting_approval", "failed", "rejected"}
                            ),
                            None,
                        )
                        if isinstance(runs, list)
                        else None
                    )
                    if isinstance(current_run, dict):
                        run_id = str(current_run.get("run_id", "")) or run_id
                        terminal_state = str(current_run.get("state"))
                        reason = current_run.get("reason")
                        terminal_reason = reason if isinstance(reason, str) else None
                        if terminal_state == "awaiting_approval":
                            self.request("POST", f"/brain/runs/{run_id}/reject", {})
                            return {"state": "failed", "reason": "failed_checks_reached_approval"}
                    if terminal_state == "needs_decision" and run_id:
                        break
                stream_done = batch.get("done") is True if isinstance(batch, dict) else False
                if stream_done:
                    break
                time.sleep(0.2)
            if not run_id:
                return {"state": "failed", "reason": "fix_run_timeout"}
            if terminal_state != "needs_decision" and not stream_done:
                return {"state": "failed", "reason": "fix_run_timeout"}
            if terminal_state is not None and terminal_state != "needs_decision":
                return {
                    "state": "failed",
                    "reason": _verification_run_failure_reason(terminal_state, terminal_reason),
                }
            if terminal_state != "needs_decision":
                return {"state": "failed", "reason": "fix_run_expected_needs_decision"}
            detail = self.request("GET", f"/brain/runs/{run_id}").get("data")
            if not isinstance(detail, dict):
                return {"state": "failed", "reason": "run_result_missing"}
            branch = detail.get("branch")
            worktree_path = detail.get("worktree_path")
            summary = detail.get("test_summary")
            expected_root = (
                Path.home() / "Library" / "Caches" / "APRIL-verify" / "worktrees"
            ).resolve(strict=False)
            try:
                worktree_under_cache = isinstance(worktree_path, str) and Path(
                    worktree_path
                ).resolve(strict=True).parent == expected_root.resolve(strict=True)
            except (OSError, RuntimeError):
                worktree_under_cache = False
            base_after = git(["rev-parse", "main"]).stdout.strip()
            tests_failed = isinstance(summary, dict) and summary.get("passed") is False
            steps = detail.get("steps")
            coder_rounds = (
                sum(
                    1
                    for step in steps
                    if isinstance(step, dict)
                    and step.get("node_type") == "ai.ask_role"
                    and step.get("state") == "coding"
                )
                if isinstance(steps, list)
                else 0
            )
            success = (
                detail.get("state") == "needs_decision"
                and isinstance(branch, str)
                and branch.startswith("april/")
                and tests_failed
                and worktree_under_cache
                and bool(base_commit)
                and base_after == base_commit
                and coder_rounds >= 3
            )
            return {
                "state": "needs_decision" if success else "failed",
                "reason": None if success else "fix_code_loop_verification_failed",
                "run_id": run_id,
                "branch": branch if isinstance(branch, str) else None,
                "worktree_path": worktree_path if isinstance(worktree_path, str) else None,
                "worktree_under_cache": worktree_under_cache,
                "tests_passed": False,
                "coder_rounds": coder_rounds,
                "base_untouched": base_after == base_commit,
            }
        finally:
            # The scratch fixture itself is disposable; run history remains in
            # the verify profile's private data directory.
            pending = False
            if run_id:
                with suppress(Exception):
                    pending_run = self.request("GET", f"/brain/runs/{run_id}").get("data")
                    pending = (
                        isinstance(pending_run, dict)
                        and pending_run.get("state") == "needs_decision"
                    )
            if run_id and not pending:
                self.request("POST", f"/brain/runs/{run_id}/cleanup", {})
            if not pending:
                brain_response = self.request("GET", "/brain")
                brain = brain_response.get("data")
                config = brain.get("config") if isinstance(brain, dict) else None
                cleaned = _without_verify_scratch(config)
                profile_clean = (
                    cleaned is not None and self.request("PUT", "/brain", cleaned).get("ok") is True
                )
                # Preserve the registered repo if safe config cleanup fails.
                if profile_clean:
                    shutil.rmtree(scratch, ignore_errors=True)

    def _reset_verify_brain(self) -> bool:
        """Reject prior verify scratch decisions before resetting its project."""
        listed = self.request("GET", "/brain/runs")
        if listed.get("ok") is not True:
            return False
        data = listed.get("data")
        runs = data.get("runs") if isinstance(data, dict) else None
        for run_id in _verification_pending_scratch_run_ids(runs):
            rejected = self.request("POST", f"/brain/runs/{run_id}/reject", {})
            if rejected.get("ok") is not True:
                return False
        reset = self.request("POST", "/brain/reset", {})
        return reset.get("ok") is True

    def verification_open_screen(self) -> str | None:
        """Expose fixed screenshot navigation only inside the isolated profile."""
        if os.environ.get("APRIL_PROFILE") != "verify":
            return None
        screen = os.environ.get("APRIL_VERIFY_OPEN_SCREEN", "")
        allowed = {
            "brain.roles",
            "brain.workflows",
            "brain.test",
            "brain.projects",
            "brain.projects-edit",
            "brain.setup",
            "brain.run-needs-decision",
            "brain.usage",
            "connections",
            "voice",
            "chat",
        }
        if screen in allowed or re.fullmatch(r"brain\.editor:[A-Za-z0-9_-]{1,64}", screen):
            return screen
        return None

    def verification_prepare_ui(self) -> dict[str, object]:
        """Create one disposable verify-profile project for UI acceptance checks."""
        if os.environ.get("APRIL_PROFILE") != "verify":
            return {"ok": False}
        home = _verification_home(Path(self._host.settings.home))
        if home is None:
            return {"ok": False}
        root = home / "verify-ui"
        repo = root / "repo"
        if root.is_symlink() or repo.is_symlink():
            return {"ok": False}
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        repo.mkdir(parents=True, exist_ok=True, mode=0o700)
        git = subprocess.run(
            ["/usr/bin/git", "init", "--initial-branch=main", str(repo)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            timeout=30,
            check=False,
        )
        if git.returncode:
            return {"ok": False}
        return {"ok": True, "repo_path": str(repo.resolve())}

    def _verification_github_chat_turn(self) -> dict[str, object]:
        """Exercise the real text graph only inside the explicit verify profile."""
        status_response = self.request("GET", "/github/status?refresh=1")
        status = status_response.get("data") if status_response.get("ok") is True else None
        if not isinstance(status, dict) or status.get("logged_in") is not True:
            reason = (
                str(status.get("error"))
                if isinstance(status, dict)
                and status.get("error") in {"gh_missing", "gh_unreachable", "gh_not_logged_in"}
                else "gh_not_logged_in"
            )
            return {"state": "skipped", "reason": reason}
        enabled = self.request("PUT", "/github/enabled", {"enabled": True})
        if enabled.get("ok") is not True:
            return {"state": "failed", "reason": "github_enable_failed"}
        if status.get("repo_count", 0) <= 0 or status.get("sync_state") != "success":
            self.request("POST", "/github/sync", {})
            deadline = time.monotonic() + 65
            while time.monotonic() < deadline:
                refreshed = self.request("GET", "/github/status?refresh=1")
                data = refreshed.get("data") if refreshed.get("ok") is True else None
                if (
                    isinstance(data, dict)
                    and data.get("sync_state") == "success"
                    and isinstance(data.get("repo_count"), int)
                    and data["repo_count"] > 0
                ):
                    break
                time.sleep(0.25)
            else:
                return {"state": "failed", "reason": "github_sync_unavailable"}
        conversation_id = "verify-github-" + uuid.uuid4().hex
        started = self.stream_start(
            "/chat/stream",
            {
                "message": "What is the APRIL repo about? Answer in one sentence.",
                "conversation_id": conversation_id,
                "origin": "text",
            },
        )
        if started.get("ok") is not True or not isinstance(started.get("id"), str):
            return {"state": "failed", "reason": "chat_start_failed"}
        reply_parts: list[str] = []
        deadline = time.monotonic() + 180
        stream_id = started["id"]
        while time.monotonic() < deadline:
            batch = self.stream_next(stream_id)
            for item in batch.get("events", []):
                if not isinstance(item, dict):
                    continue
                payload = item.get("payload")
                if not isinstance(payload, dict):
                    continue
                text = payload.get("text") if item.get("event") == "token" else None
                if isinstance(text, str):
                    reply_parts.append(text)
                if item.get("event") == "final_answer":
                    message = payload.get("message")
                    if isinstance(message, str):
                        reply_parts = [message]
            if batch.get("done") is True:
                break
            time.sleep(0.1)
        else:
            self.stream_cancel(stream_id)
            return {"state": "failed", "reason": "chat_timeout"}
        reply = "".join(reply_parts)
        return {
            "state": "passed" if reply.strip() else "failed",
            "reason": None if reply.strip() else "empty_reply",
            "reply_nonempty": bool(reply.strip()),
        }

    def _verification_github_checks(self) -> dict[str, object]:
        """Run GitHub live probes only in the explicitly flagged verify profile."""
        home = _verification_home(Path(self._host.settings.home))
        if home is None or os.environ.get("APRIL_VERIFY_GITHUB") != "1":
            return {"enabled": False}

        results: dict[str, object] = {"enabled": True}

        def report(
            step: str, state: str, reason: str | None = None, count: int | None = None
        ) -> None:
            fields: dict[str, object] = {"step": step, "state": state}
            if reason:
                fields["reason"] = reason
            if step == "sync" and count is not None:
                fields["count"] = max(0, min(2000, count))
            event("verify.github", **fields)
            results[step] = state
            if reason:
                results[step + "_reason"] = reason
            if step == "sync" and count is not None:
                results["repo_count"] = max(0, min(2000, count))

        def run_checks() -> None:
            catalog = None
            try:
                catalog, context = _verification_github_factory(home)
                catalog.configure(enabled=True)
                status = catalog.status(refresh=True)
                if status.get("logged_in") is not True:
                    reason = str(status.get("error") or "gh_not_logged_in")
                    if reason not in {
                        "gh_missing",
                        "gh_not_logged_in",
                        "gh_unreachable",
                        "gh_timeout",
                        "gh_failed",
                    }:
                        reason = "gh_failed"
                    report("status", "fail", reason)
                    report("sync", "skipped", reason, 0)
                    report("preview", "skipped", reason)
                    report("auto_resolve", "skipped", reason)
                    return
                report("status", "pass")

                sync_result = catalog.sync()
                if sync_result.get("state") == "running":
                    deadline = time.monotonic() + 65
                    while catalog.sync_state == "running" and time.monotonic() < deadline:
                        time.sleep(0.2)
                    cached_rows = catalog.cached().get("repos", [])
                    sync_result = {
                        "state": catalog.sync_state,
                        "count": len(cached_rows) if isinstance(cached_rows, list) else 0,
                    }
                count = sync_result.get("count")
                sync_ok = sync_result.get("state") == "success" and type(count) is int and count > 0
                report(
                    "sync",
                    "pass" if sync_ok else "fail",
                    None if sync_ok else "sync_unavailable",
                    count if type(count) is int else 0,
                )
                if not sync_ok:
                    report("preview", "skipped", "sync_unavailable")
                    report("auto_resolve", "skipped", "sync_unavailable")
                    return

                checkout_value = os.environ.get("APRIL_VERIFY_REPO_ROOT", "")
                checkout_root = Path(checkout_value)
                if (
                    not checkout_root.is_absolute()
                    or checkout_root.is_symlink()
                    or not checkout_root.is_dir()
                    or not (checkout_root / ".git").exists()
                ):
                    remote = None
                else:
                    remote = subprocess.run(
                        [
                            "/usr/bin/git",
                            "-C",
                            str(checkout_root),
                            "remote",
                            "get-url",
                            "origin",
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        shell=False,
                        timeout=5,
                        check=False,
                        text=True,
                    )
                from services.brain.github_catalog import _github_full_name

                full_name = (
                    _github_full_name(remote.stdout.strip())
                    if remote is not None and remote.returncode == 0
                    else None
                )
                row = next(
                    (
                        item
                        for item in catalog.rows()
                        if full_name and str(item.get("full_name", "")).casefold() == full_name
                    ),
                    None,
                )
                preview, preview_state, preview_kind = "", "unavailable", "catalog"
                if row is not None:
                    preview_text = f"What is the {row.get('name', '')} repo about?"
                    preview, preview_state, preview_kind = context.evaluate(preview_text, "auto")
                    event(
                        "github.context",
                        state=preview_state,
                        kind=preview_kind,
                        size_bucket=_verification_context_size_bucket(len(preview)),
                    )
                preview_ok, preview_reason = _verification_preview_outcome(
                    row is not None, preview, preview_state, preview_kind
                )
                report(
                    "preview",
                    "pass" if preview_ok else "fail",
                    preview_reason,
                )

                matches = catalog.resolve_repos("fix the typo in april")
                report(
                    "auto_resolve",
                    "pass" if len(matches) == 1 else "fail",
                    None if len(matches) == 1 else ("no_match" if not matches else "ambiguous"),
                )
            except Exception:
                # Only fixed diagnostics are emitted; exception details stay private.
                completed = {
                    key for key in ("status", "sync", "preview", "auto_resolve") if key in results
                }
                previous_reason = next(
                    (
                        results.get(key + "_reason")
                        for key in ("status", "sync", "preview")
                        if results.get(key + "_reason")
                    ),
                    None,
                )
                reason = (
                    previous_reason
                    if previous_reason
                    in {
                        "gh_missing",
                        "gh_not_logged_in",
                        "gh_unreachable",
                        "gh_timeout",
                        "gh_failed",
                        "sync_unavailable",
                    }
                    else "github_check_failed"
                )
                for step in ("status", "sync", "preview", "auto_resolve"):
                    if step not in completed:
                        report(
                            step,
                            "fail" if step == "status" else "skipped",
                            reason,
                            0 if step == "sync" else None,
                        )
            finally:
                if catalog is not None:
                    catalog.stop_sync_loop()

        worker = threading.Thread(target=run_checks, name="april-verify-github", daemon=True)
        worker.start()
        worker.join(timeout=90)
        if worker.is_alive():
            # Timeout is fixed, and the worker is daemonized so Core remains responsive.
            for step in ("status", "sync", "preview", "auto_resolve"):
                if step not in results:
                    report(
                        step,
                        "fail" if step == "status" else "skipped",
                        "gh_timeout",
                        0 if step == "sync" else None,
                    )
        return results

    def verification_run(self) -> dict[str, object]:
        """Run bounded, isolated Core probes for the explicit verify profile."""
        if os.environ.get("APRIL_PROFILE") != "verify":
            return {"enabled": False}
        configured_home = Path(self._host.settings.home)
        if configured_home.is_symlink():
            return {"enabled": False}
        home = configured_home.resolve()
        expected = (Path.home() / "Library" / "Application Support" / "APRIL-verify").resolve()
        if home != expected:
            return {"enabled": False}
        result_path = home / "data" / "verify-live" / "core.json"
        data_dir = home / "data"
        result_dir = data_dir / "verify-live"
        if data_dir.is_symlink() or result_dir.is_symlink() or result_path.is_symlink():
            return {"enabled": False}
        result_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            result_dir.resolve(strict=True).relative_to(home)
        except (OSError, ValueError):
            return {"enabled": False}
        os.chmod(result_dir, 0o700)
        if result_path.exists():
            return {"enabled": True, "already_ran": True}

        report: dict[str, object] = {
            "brain": "failed",
            "dryrun": "failed",
            "invalid_graph": "failed",
        }
        if not self._reset_verify_brain():
            result_path.write_text(
                json.dumps(
                    {"brain": "failed", "reason": "scratch_cleanup_failed"},
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            os.chmod(result_path, 0o600)
            return {"enabled": True, "already_ran": False, "reason": "scratch_cleanup_failed"}
        brain_response = self.request("GET", "/brain")
        brain = brain_response.get("data")
        verify_outcomes: dict[str, str] = {}
        if brain_response.get("ok") and isinstance(brain, dict):
            initial_config = brain.get("config")
            if isinstance(initial_config, dict):
                verify_outcomes = self._verify_connections(initial_config)
                refreshed = self.request("GET", "/brain")
                if refreshed.get("ok") and isinstance(refreshed.get("data"), dict):
                    brain = refreshed["data"]
        report["connection_verify"] = verify_outcomes
        if brain_response.get("ok") and isinstance(brain, dict):
            config = brain.get("config")
            roles = config.get("roles") if isinstance(config, dict) else None
            workflows = config.get("workflows") if isinstance(config, dict) else None
            report["brain"] = (
                "passed"
                if brain.get("status") == "ok"
                and isinstance(roles, dict)
                and len(roles) == 4
                and isinstance(workflows, list)
                and len(workflows) == 5
                else "failed"
            )
            report["workflow_count"] = len(workflows) if isinstance(workflows, list) else 0
            report["everyday_provider"] = (
                roles.get("everyday", {}).get("provider")
                if isinstance(roles, dict) and isinstance(roles.get("everyday"), dict)
                else "unknown"
            )
            report["chatgpt_connected"] = verify_outcomes.get("openai_chatgpt_plan") == "connected"
            workflow_response = self.request("GET", "/brain/workflows").get("data", {})
            workflow_rows = (
                workflow_response.get("workflows", [])
                if isinstance(workflow_response, dict)
                else []
            )
            by_id = (
                {row.get("id"): row.get("status") for row in workflow_rows if isinstance(row, dict)}
                if isinstance(workflow_rows, list)
                else {}
            )
            report["workflow_validity"] = (
                "passed"
                if len(workflow_rows) == 5
                and all(
                    by_id.get(name) == "valid"
                    for name in ("voice-chat", "text-chat", "deep-think", "second-opinion")
                )
                and by_id.get("fix-code") == "preview"
                else "failed"
            )

            dryrun = self.request(
                "POST", "/brain/dryrun", {"text": "think harder about pricing", "origin": "text"}
            )
            dryrun_data = dryrun.get("data")
            path = dryrun_data.get("path", []) if isinstance(dryrun_data, dict) else []
            report["dryrun"] = (
                "passed"
                if dryrun.get("ok")
                and isinstance(dryrun_data, dict)
                and dryrun_data.get("workflow_id") == "deep-think"
                and isinstance(path, list)
                and bool(path)
                else "failed"
            )
            report["dryrun_provider_called"] = False

            disabled_stream = self._host.stream_start(
                "/chat/stream",
                {
                    "message": "fix: verify disabled workflow guidance",
                    "conversation_id": "verify-off-" + uuid.uuid4().hex,
                    "origin": "text",
                },
            )
            off_message = False
            if disabled_stream.get("ok") is True and isinstance(disabled_stream.get("id"), str):
                stream_id = disabled_stream["id"]
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    batch = self._host.stream_next(stream_id)
                    events = batch.get("events", []) if isinstance(batch, dict) else []
                    for item in events if isinstance(events, list) else []:
                        if not isinstance(item, dict) or item.get("event") != "final_answer":
                            continue
                        payload = item.get("payload")
                        if isinstance(payload, dict):
                            off_message = payload.get("message") == (
                                "Fix code is off. Use Settings → APRIL Brain → Workflows → "
                                "Set up Fix code."
                            )
                    if isinstance(batch, dict) and batch.get("done") is True:
                        break
                    time.sleep(0.1)
            report["fix_code_off_message"] = "passed" if off_message else "failed"

            invalid = copy.deepcopy(config)
            fix = (
                next(
                    (item for item in invalid.get("workflows", []) if item.get("id") == "fix-code"),
                    None,
                )
                if isinstance(invalid, dict)
                else None
            )
            if isinstance(fix, dict):
                fix["nodes"] = [
                    node for node in fix.get("nodes", []) if node.get("type") != "dev.approval"
                ]
                fix["edges"] = [
                    edge
                    for edge in fix.get("edges", [])
                    if edge.get("from", {}).get("node") != "approval"
                    and edge.get("to", {}).get("node") != "approval"
                ]
                fix["edges"].append(
                    {
                        "id": "verify-no-approval",
                        "from": {"node": "diff", "port": "out"},
                        "to": {"node": "commit", "port": "in"},
                    }
                )
                rejected = self.request("PUT", "/brain", invalid)
                errors = (
                    rejected.get("data", {}).get("errors", [])
                    if isinstance(rejected.get("data"), dict)
                    else []
                )
                report["invalid_graph"] = (
                    "passed"
                    if not rejected.get("ok")
                    and (
                        rejected.get("error", {}).get("code") == "commit_requires_approval"
                        or any(
                            isinstance(error, dict)
                            and error.get("code") == "commit_requires_approval"
                            for error in errors
                        )
                    )
                    else "failed"
                )

            usage_before = self.request("GET", "/brain/usage").get("data", {})
            if report.get("chatgpt_connected") is True:
                started = time.monotonic()
                conversation_id = "verify-" + uuid.uuid4().hex
                stream = self.stream_start(
                    "/chat/stream",
                    {
                        "message": "Reply with exactly: APRIL_OK",
                        "conversation_id": conversation_id,
                        "origin": "text",
                    },
                )
                response_text = ""
                if stream.get("ok") and isinstance(stream.get("id"), str):
                    for _ in range(120):
                        batch = self.stream_next(stream["id"])
                        for item in batch.get("events", []):
                            if not isinstance(item, dict):
                                continue
                            payload = item.get("payload")
                            if not isinstance(payload, dict):
                                continue
                            piece = payload.get("text")
                            if item.get("event") in {"token", "final_answer"} and isinstance(
                                piece, str
                            ):
                                response_text += piece
                            message = payload.get("message")
                            if item.get("event") == "final_answer" and isinstance(message, str):
                                response_text += message
                        if batch.get("done"):
                            break
                report["text_turn"] = (
                    "passed"
                    if "APRIL_OK" in response_text
                    and report.get("everyday_provider") == "openai_chatgpt_plan"
                    else "failed"
                )
                report["text_lane"] = report.get("everyday_provider")
                report["latency_ms"] = round((time.monotonic() - started) * 1000)
                del response_text
            else:
                report["text_turn"] = "skipped"
                report["text_turn_reason"] = verify_outcomes.get(
                    "openai_chatgpt_plan", "verify_failed"
                )

            if verify_outcomes.get("codex_cli") != "connected":
                report["fix_code"] = "skipped"
                report["fix_code_reason"] = verify_outcomes.get("codex_cli", "verify_failed")
            elif verify_outcomes.get("claude_code_cli") != "connected":
                report["fix_code"] = "skipped"
                report["fix_code_reason"] = verify_outcomes.get("claude_code_cli", "verify_failed")
            else:
                fix_result = self._verify_scratch_fix_code(home)
                report["fix_code"] = fix_result.get("state", "failed")
                report["fix_code_reason"] = fix_result.get("reason")
                if isinstance(fix_result.get("branch"), str):
                    report["fix_code_branch"] = fix_result["branch"]
                report["fix_code_tests_passed"] = fix_result.get("tests_passed") is True
                report["fix_code_base_untouched"] = fix_result.get("base_untouched") is True
                report["fix_code_run_id"] = fix_result.get("run_id")
                report["fix_code_worktree_path"] = fix_result.get("worktree_path")
                report["fix_code_worktree_under_cache"] = (
                    fix_result.get("worktree_under_cache") is True
                )
                report["fix_code_coder_rounds"] = fix_result.get("coder_rounds", 0)
            usage_after = self.request("GET", "/brain/usage").get("data", {})
            report["usage_observed"] = usage_after != usage_before
            github_checks = self._verification_github_checks()
            if github_checks.get("enabled") is True:
                report["github_steps"] = {
                    step: github_checks.get(step, "skipped")
                    for step in ("status", "sync", "preview", "auto_resolve")
                }
                if github_checks.get("status") == "pass":
                    github_turn = self._verification_github_chat_turn()
                else:
                    github_turn = {
                        "state": "skipped",
                        "reason": github_checks.get("status_reason", "github_check_failed"),
                    }
                report["github_chat_turn"] = github_turn.get("state", "failed")
                report["github_chat_turn_reason"] = github_turn.get("reason")
                report["github_chat_reply_nonempty"] = github_turn.get("reply_nonempty") is True
        else:
            report["brain"] = "failed"

        encoded = json.dumps(report, sort_keys=True, separators=(",", ":")).encode("utf-8")
        fd, temporary = tempfile.mkstemp(prefix=".verify-", dir=result_path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as output:
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, result_path)
        finally:
            with suppress(OSError):
                os.unlink(temporary)
        return {"enabled": True, "recorded": True}

    def pick_project_folder(self) -> dict[str, object]:
        return self._host.pick_project_folder()

    def pick_worktree_folder(self) -> dict[str, object]:
        return self._host.pick_worktree_folder()

    def open_brain_worktree(self, run_id: str) -> bool:
        return self._host.open_brain_worktree(run_id)

    def request(
        self, method: str, path: str, body: Any = None, raw_type: str | None = None
    ) -> dict[str, Any]:
        result = self._host.request(method, path, body, raw_type)
        if method != "GET" or (isinstance(result, dict) and not result.get("ok", True)):
            # No request body, URL, identifiers or server message is logged.
            pathname = urlsplit(path).path if isinstance(path, str) else ""
            action = (
                "voice"
                if pathname.startswith("/voice/")
                else "connections"
                if pathname.startswith("/connections")
                else "projects"
                if pathname.startswith("/projects")
                else "chat"
                if pathname.startswith("/chat")
                else "inbox"
                if pathname.startswith("/work")
                else "other"
            )
            event(
                "core.request" if result.get("ok") else "core.failed",
                action=action,
                success=bool(result.get("ok")),
                http_status=result.get("status"),
            )
        return result

    def stream_start(self, path: str, body: Any) -> dict[str, Any]:
        return self._host.stream_start(path, body)

    def stream_next(self, stream_id: str) -> dict[str, Any]:
        return self._host.stream_next(stream_id)

    def stream_cancel(self, stream_id: str) -> None:
        self._host.stream_cancel(stream_id)

    def airpods_devices(self) -> dict[str, object]:
        """List only locally connected Bluetooth audio endpoints."""
        try:
            return self._host.airpods.available_devices()
        except Exception:
            event("airpods.error", state="failed", reason="app_exception")
            return {"supported": False, "devices": [], "status": {}}

    def airpods_status(self) -> dict[str, object]:
        """Poll the exact-UID activation state; never open the microphone."""
        try:
            return self._host.airpods.status()
        except Exception:
            event("airpods.error", state="failed", reason="app_exception")
            return {"enabled": False, "active": False, "mic_ready": False}

    def airpods_configure(self, uid: str, enabled: bool) -> dict[str, object]:
        """Explicit user enrollment or revocation from native Voice settings."""
        try:
            return self._host.airpods.configure(uid, enabled)
        except Exception:
            event("airpods.error", state="failed", reason="app_exception")
            return {"ok": False, "error": "device_configuration_failed"}

    def airpods_test_greeting(self) -> dict[str, object]:
        try:
            return self._host.airpods.test_greeting()
        except Exception:
            event("airpods.error", state="failed", reason="app_exception")
            return {"ok": False, "error": "greeting_failed"}

    def airpods_speak_reply(self, text: str) -> dict[str, object]:
        try:
            return self._host.airpods.speak_reply(text)
        except Exception:
            event("airpods.error", state="failed", reason="app_exception")
            return {"ok": False, "error": "speech_failed"}

    def mac_speech_status(self) -> dict[str, object]:
        """Read-only status for owner-selected system speech playback."""
        try:
            status = self._host.mac_speech.status()
            sequence = status.get("speech_done_seq", 0)
            if type(sequence) is int and sequence > self._speech_seq_seen:
                self._speech_seq_seen = sequence
                event("conversation.speech", state="finished", ms=0)
            return status
        except Exception:
            return {"ok": False, "speaking": False, "voice_installed": False}

    def conversation_settings(self) -> dict[str, object]:
        return self._host.conversation_settings.status()

    def conversation_diagnostic(self, state: str) -> bool:
        if state not in {"off", "ending", "listening", "transcribing", "thinking", "speaking"}:
            return False
        event("conversation.state", state=state, ms=0)
        return True

    def conversation_command_diagnostic(self, command: str) -> bool:
        if command not in {"show_chat", "hide_chat", "end_conversation"}:
            return False
        event("conversation.command", state="matched", action=command)
        return True

    def conversation_answer_diagnostic(self, state: str) -> bool:
        if state not in {"started", "finished"}:
            return False
        event("conversation.answer", state=state)
        return True

    def conversation_provider_diagnostic(self) -> bool:
        event("conversation.provider", state="started")
        return True

    def conversation_visibility_diagnostic(self, visible: bool) -> bool:
        if type(visible) is not bool:
            return False
        event(
            "conversation.command",
            state="visible" if visible else "hidden",
            action="show_chat" if visible else "hide_chat",
        )
        return True

    def conversation_configure(
        self,
        enabled: bool,
        microphone_consent: bool,
        silence_timeout: int,
        voice_brain: str,
        show_what_i_said: bool = False,
    ) -> dict[str, object]:
        ok = self._host.conversation_settings.configure(
            enabled=enabled,
            microphone_consent=microphone_consent,
            silence_timeout=silence_timeout,
            voice_brain=voice_brain,
            show_what_i_said=show_what_i_said,
        )
        return {"ok": ok, "settings": self._host.conversation_settings.status()}

    def conversation_status(self) -> dict[str, object]:
        return self._host.conversation_route_status()

    def conversation_listen(self) -> dict[str, object]:
        """Blocking native dictation; pywebview invokes this off the UI thread."""
        started = time.monotonic()
        event("conversation.listen", state="started", ms=0, text_bucket="0")
        result = self._host.voice_wake.dictate(timeout=32.0)
        elapsed = min(30_000, max(0, int((time.monotonic() - started) * 1000)))
        reasons = {
            "no_speech",
            "on_device_unavailable",
            "permission_denied",
            "audio_engine_failed",
            "cancelled",
            "timeout",
            "interrupted",
            "busy",
            "helper_unavailable",
        }
        if result.reason is None and isinstance(result.text, str):
            text = result.text[:2000]
            bucket = (
                "0"
                if not text
                else "1-20"
                if len(text) <= 20
                else "21-200"
                if len(text) <= 200
                else "200+"
            )
            event("conversation.listen", state="result", ms=elapsed, text_bucket=bucket)
            self._last_dictation_finished = time.monotonic()
            return {"ok": True, "text": text}
        reason = result.reason if result.reason in reasons else "helper_unavailable"
        event("conversation.listen", state="failed", reason=reason, ms=elapsed, text_bucket="0")
        return {"ok": False, "reason": reason}

    def conversation_cancel_listen(self) -> None:
        self._host.voice_wake.cancel_dictation()

    def conversation_start(self) -> dict[str, object]:
        host = self._host
        settings = host.conversation_settings
        if not settings.enabled or not settings.microphone_consent:
            return {"ok": False, "error": "conversation_consent_required"}
        status = host.conversation_route_status()
        event(
            "conversation.route",
            state="selected"
            if status.get("input_ready") and status.get("output_ready")
            else "unselected",
            input_route=status.get("input_route", "missing"),
            output_route=status.get("output_route", "missing"),
        )
        if not status.get("input_ready") or not status.get("output_ready"):
            return {"ok": False, "error": "audio_route_unavailable"}
        speech = host.mac_speech.status()
        if speech.get("speaking"):
            return {"ok": False, "error": "speech_in_progress"}
        host.voice_wake.set_conversation_active(True)
        if not host.voice_wake.pause_wake():
            host.voice_wake.set_conversation_active(False)
            return {"ok": False, "error": "helper_unavailable"}
        event("conversation.start", state="started")
        return {**status, "ok": True, "speech_done_seq": speech.get("speech_done_seq", 0)}

    def conversation_end(self, reason: str) -> dict[str, object]:
        if reason not in {
            "goodbye",
            "silence_timeout",
            "app_hidden",
            "route_changed",
            "stt_failure",
            "capture_error",
            "provider_unavailable",
            "turn_failed",
            "user_disabled",
            "system_error",
        }:
            return {"ok": False, "error": "invalid_conversation_end_reason"}
        self._host.voice_wake.cancel_dictation()
        self._host.voice_wake.set_conversation_active(False)
        event("conversation.end", state="stopped", reason=reason)
        return {"ok": True}

    def mac_speech_begin_reply(self, first_chunk: str) -> dict[str, object]:
        try:
            return self._host.mac_speech.begin_reply(first_chunk)
        except Exception:
            return {"ok": False, "error": "speech_failed"}

    def mac_speech_end_reply(self, delivery_id: str) -> dict[str, object]:
        if not isinstance(delivery_id, str) or not delivery_id.isdigit() or len(delivery_id) > 12:
            return {"ok": False, "error": "invalid_speech_delivery"}
        try:
            return self._host.mac_speech.end_reply(delivery_id)
        except Exception:
            return {"ok": False, "error": "speech_failed"}

    def mac_speak_reply(
        self,
        text: str,
        delivery_id: str | None = None,
    ) -> dict[str, object]:
        """Speak only a bounded reply on the current, checked CoreAudio route."""
        try:
            result = self._host.mac_speech.speak_reply(text, delivery_id)
            if result.get("ok") is True:
                elapsed = 0
                if self._last_dictation_finished:
                    elapsed = min(
                        300_000,
                        max(0, int((time.monotonic() - self._last_dictation_finished) * 1000)),
                    )
                event("conversation.speech", state="started", ms=elapsed)
            return result
        except Exception:
            return {"ok": False, "error": "speech_failed"}

    def mac_stop_reply(self) -> dict[str, object]:
        try:
            return self._host.mac_speech.stop_reply()
        except Exception:
            return {"ok": False, "error": "speech_stop_failed"}

    def reply_logging_status(self) -> dict[str, Any]:
        return self._host.reply_logging.status()

    def reply_logging_configure(self, enabled: bool) -> dict[str, Any]:
        return self._host.reply_logging.configure(enabled)

    def reply_logging_record(self, text: str) -> bool:
        """Accept only completed assistant text from trusted bundled shell.

        The owner must have opted in; log writes do not echo private text to
        Python stdout. Prompts and partial assistant tokens are never logged.
        """
        return self._host.reply_logging.record(text)

    def reply_logging_clear(self) -> dict[str, Any]:
        return self._host.reply_logging.clear()

    def voice_style_status(self) -> dict[str, object]:
        """Only public system-voice names and preset IDs cross the bridge."""
        try:
            return self._host.voice_style.status()
        except Exception:
            return {"ok": False, "error": "voice_settings_unavailable"}

    def voice_style_configure(self, preset_id: str) -> dict[str, object]:
        """Persist only an enumerated voice style, never audio or user text."""
        try:
            return self._host.voice_style.configure(preset_id)
        except Exception:
            return {"ok": False, "error": "voice_settings_unavailable"}

    def voice_style_delivery(
        self, voice: str | None = None, rate: int | None = None
    ) -> dict[str, object]:
        try:
            return self._host.voice_style.configure_delivery(voice=voice, rate=rate)
        except Exception:
            return {"ok": False, "error": "voice_settings_unavailable"}

    def voice_emotion_configure(self, emotion: str, intensity: str) -> dict[str, object]:
        """Only owner-selected, fixed emotional delivery profiles."""
        try:
            return self._host.voice_style.configure_emotion(emotion, intensity)
        except Exception:
            return {"ok": False, "error": "voice_settings_unavailable"}

    def voice_style_preview(self) -> dict[str, object]:
        """Play only a fixed demo phrase through an explicitly checked route."""
        try:
            voice, rate = self._host.voice_style.speech()
            if not voice:
                return {"ok": False, "error": "voice_not_installed"}
            snapshot = self._host.airpods._read_snapshot()
            device = snapshot.by_uid(snapshot.output_uid or "")
            if device is None:
                return {"ok": False, "error": "no_output_device"}
            if device.bluetooth and not self._host.airpods.status().get("active"):
                return {"ok": False, "error": "selected_airpods_not_active"}
            # The exact selected output device ID is passed to `say -a`.
            # Merely having a paired Bluetooth device cannot silence Mac speakers.
            # No actor audio clips. No text from the user, provider or chat.
            spoken, rate = self._host.voice_style.delivery(
                "Good evening, sir. All systems are ready."
            )
            command = [
                "/usr/bin/say",
                "-v",
                voice,
                "-r",
                str(rate),
                "-a",
                str(device.id),
                spoken,
            ]
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
            event("voice.preview", state="started")
            return {"ok": True}
        except (OSError, ValueError):
            event("voice.preview", state="failed")
            return {"ok": False, "error": "voice_preview_failed"}

    def voice_wake_status(self) -> dict[str, object]:
        return self._host.voice_wake.status()

    def voice_wake_configure(
        self, enabled: bool, at_login: bool = False, mode: str | None = None
    ) -> dict[str, object]:
        return self._host.voice_wake.configure(enabled, at_login, mode=mode)

    def voice_wake_diagnostics_configure(self, enabled: bool) -> dict[str, object]:
        return self._host.voice_wake.configure_recognition_diagnostics(enabled)

    def voice_wake_phrases_configure(self, phrases: list[str]) -> dict[str, object]:
        return self._host.voice_wake.configure_phrases(phrases)

    def open_macos_voice_control_settings(self) -> bool:
        """Open Apple's settings app; only the owner can change OS feedback."""
        if sys.platform != "darwin":
            return False
        try:
            subprocess.Popen(
                ["/usr/bin/open", "-a", "System Settings"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            return False

    def ui_status(self, stage: str) -> bool:
        """Log only a fixed boot stage; no prompts, tokens, or file paths."""
        mapping = {
            "bridge_ready": "webview.bridge_ready",
            "ui_ready": "webview.ui_ready",
            "ui_locked": "webview.ui_locked",
            "ui_boot_failed": "webview.ui_boot_failed",
        }
        if not isinstance(stage, str) or stage not in mapping:
            return False
        event(mapping[stage])
        if stage == "ui_ready":
            self._host.voice_wake.set_webview_ready()
        # Preserve the existing console-stage diagnostics for older smoke tests.
        print(f"APRIL desktop UI: {stage}", flush=True)
        return True

    def ui_event(self, kind: str, action: str) -> bool:
        """Native HTML reports only fixed UI action codes, never field values."""
        names = {
            "click": "ui.click",
            "change": "ui.change",
            "section": "ui.section",
            "error": "ui.error",
            "handsfree": "airpods.handsfree",
        }
        if (
            not isinstance(kind, str)
            or kind not in names
            or not isinstance(action, str)
            or action not in ACTIONS
        ):
            return False
        if kind == "handsfree":
            if action not in {"handsfree_on", "handsfree_off", "handsfree_error"}:
                return False
            state = {
                "handsfree_on": "active",
                "handsfree_off": "inactive",
                "handsfree_error": "failed",
            }[action]
            # The WebView owns hands-free capture. If it cannot transcribe,
            # the separately enabled on-device wake listener may reclaim only
            # the already enrolled AirPods microphone (never arbitrary audio).
            try:
                self._host.voice_wake.set_handsfree_state(action)
            except Exception:
                event("wake.error", state="failed", reason="app_exception")
            return event(names[kind], state=state, action=action)
        return event(names[kind], action=action)

    def open_external(self, url: str) -> bool:
        """OAuth links may open only in the system browser, never the WebView."""
        if not isinstance(url, str) or len(url) > 4096:
            return False
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or not target.hostname
            or target.username
            or target.password
            or any(ord(char) < 32 for char in url)
        ):
            return False
        return bool(webbrowser.open(url, new=2))


def launch_native(*, start_hidden: bool = False) -> None:
    """Launch packaged WebView; opt-in login assistant may start it hidden."""
    import webview

    # WKWebView's file:// origin can fail to load adjacent scripts/styles on
    # macOS. Assemble the fixed audited asset manifest directly into the HTML
    # passed to pywebview, with no local HTTP server or filesystem origin.
    document = bundled_desktop_html(_WEB_ROOT)
    host = DesktopHost()
    verify_profile = os.environ.get("APRIL_PROFILE") == "verify"
    if verify_profile and _verification_home(Path(host.settings.home)) is not None:
        document = document.replace("<head>", "<head>" + _VERIFY_JS_CAPTURE, 1)
    event("webview.assets_ready")
    host.start()
    try:
        window_size = {"width": 1440, "height": 900} if verify_profile else {}
        window = webview.create_window(
            "APRIL",
            html=document,
            js_api=NativeBridge(host),
            min_size=(860, 560),
            hidden=start_hidden,
            **window_size,
        )
        host._window = window
        event("webview.window_created", state="started")

        def after_window_start() -> None:
            host.voice_wake.start(window)
            try:
                loaded = window.events.loaded.wait(timeout=15)
                if loaded:
                    event("webview.loaded", state="ready")
                else:
                    event("webview.load_failed", state="failed", reason="webview_timeout")
            except Exception:
                event("webview.load_failed", state="failed", reason="unknown")

        webview.start(after_window_start)
    finally:
        host.stop()
