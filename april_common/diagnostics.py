"""Owner-private, live diagnostic events for April's installed macOS desktop.

Only predefined event names and bounded, explicitly typed metadata are allowed.
Never log device UIDs, names, paths, OAuth links, prompt text, audio, tokens,
model responses, user input, exception messages, or biometric information.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


# Production launches share one owner-private log. Isolated test and verify
# profiles may provide a dedicated path so they can never touch that log.
def _default_log_path() -> Path:
    isolated = os.environ.get("APRIL_ENV") == "test" or os.environ.get("APRIL_PROFILE") == "verify"
    configured = os.environ.get("APRIL_LOG_PATH")
    if isolated and configured:
        return Path(configured).expanduser()
    if isolated:
        home = Path(os.environ.get("APRIL_HOME", Path.home() / ".april"))
        return home / "logs" / "live.log"
    return Path.home() / "Library" / "Logs" / "APRIL" / "live.log"


DEFAULT_LOG = _default_log_path()
MAX_LOG_BYTES = 2 * 1024 * 1024

EVENTS = frozenset(
    {
        "app.launch",
        "app.start",
        "app.ready",
        "app.stop",
        "app.failed",
        "webview.assets_ready",
        "webview.window_created",
        "webview.loaded",
        "webview.load_failed",
        "webview.bridge_ready",
        "webview.ui_ready",
        "webview.ui_locked",
        "webview.ui_boot_failed",
        "ui.click",
        "ui.change",
        "ui.section",
        "ui.error",
        "core.request",
        "core.failed",
        "voice.transcription",
        "voice.style",
        "voice.preview",
        "voice.emotion",
        "wake.permission",
        "assistant.reply_logging",
        "airpods.scan",
        "airpods.route",
        "airpods.enroll",
        "airpods.disable",
        "airpods.greeting",
        "airpods.handsfree",
        "airpods.error",
        "wake.greeting",
        "wake.voice",
        "wake.configure",
        "wake.listener",
        "wake.detected",
        "wake.error",
        "wake.route",
        "wake.recognition",
        "conversation.start",
        "conversation.listen",
        "conversation.end",
        "conversation.route",
        "conversation.speech",
        "conversation.state",
        "conversation.command",
        "conversation.answer",
        "conversation.provider",
        "chatgpt.signin",
        "chatgpt.models",
        "brain.save",
        "workflow.run",
        "workflow.heal",
        "workflow.land",
        "github.sync",
        "github.context",
        "github.materialize",
        "verify.github",
        "terminal.open",
        "terminal.failed",
    }
)
# All variable labels come only from these local, audit-reviewed identifiers.
ACTIONS = frozenset(
    {
        "other",
        "settings",
        "voice",
        "connections",
        "projects",
        "inbox",
        "conversations",
        "diagnostics",
        "advanced",
        "memory",
        "reminders",
        "routines",
        "usage",
        "mic",
        "send",
        "cancel",
        "close",
        "airpods_select",
        "airpods_enable",
        "airpods_update",
        "airpods_test",
        "airpods_disable",
        "handsfree_on",
        "handsfree_off",
        "handsfree_error",
        "wake_enable",
        "wake_update",
        "wake_disable",
        "wake_login",
        "read_aloud",
        "auto_send",
        "hide_orb",
        "voice_style",
        "voice_emotion",
        "reply_logging",
        "reply_clear",
        "friday_inspired",
        "british_calm",
        "classic_female",
        "chat",
        "show_chat",
        "hide_chat",
        "end_conversation",
        "approve",
        "deny",
        "open",
        "new",
        "click",
        "change",
    }
)
STATES = frozenset(
    {
        "started",
        "healing",
        "retry",
        "ready",
        "stopped",
        "failed",
        "selected",
        "unselected",
        "connected",
        "disconnected",
        "enabled",
        "disabled",
        "rejected",
        "success",
        "playback_completed",
        "error",
        "none",
        "idle",
        "listening",
        "transcribing",
        "result",
        "active",
        "inactive",
        "pending",
        "interrupted",
        "matched",
        "delivered",
        "window_activated",
        # Native wake helper lifecycle.
        "starting",
        "waiting_permission",
        "recognizing",
        "recovering",
        "backoff",
        "step",
        "finished",
        "created",
        "worktree",
        "coding",
        "testing",
        "reviewing",
        "fixing",
        "awaiting_approval",
        "awaiting_review_choice",
        "committing",
        "committed",
        "cancelled",
        "thinking",
        "speaking",
        "ending",
        "off",
        "visible",
        "hidden",
    }
)
REASONS = frozenset(
    {
        "none",
        "cli_timeout",
        "cli_failed",
        "cli_not_found",
        "cli_not_signed_in",
        "cli_output_invalid",
        "cli_output_too_large",
        "cli_interrupted",
        "cli_unsafe",
        "worktree_unavailable",
        "no_progress",
        "healing_budget_exhausted",
        "main_moved",
        "land_push_failed",
        "land_fetch_failed",
        "land_not_allowed",
        "checks_not_approved",
        "not_supported",
        "not_connected",
        "not_selected",
        "device_not_connected",
        "invalid_selection",
        "mic_not_ready",
        "selected_airpods_not_active",
        "bluetooth_device_not_connected",
        "greeting_in_progress",
        "speech_in_progress",
        "voice_not_installed",
        "say_failed",
        "say_timeout",
        "coreaudio_unavailable",
        "coreaudio_scan_failed",
        "audio_route_changed",
        "needs_enrollment",
        "enrollment_saved",
        "no_female_voice",
        "not_configured",
        "native_unavailable",
        "invalid_response",
        "permission_denied",
        "microphone_unavailable",
        "provider_unavailable",
        "rate_limited",
        "device_changed",
        "app_exception",
        "webview_timeout",
        "unknown",
        "invalid_option",
        "wake_configuration_failed",
        "macos_recognizer_unavailable",
        "native_stream_failed",
        "speech_not_configured",
        "speech_unavailable",
        "invalid_audio",
        "audio_too_large",
        "unauthorized",
        "connection_required",
        "model_required",
        "model_not_permitted",
        "model_discovery_failed",
        "http_status",
        "invalid_payload",
        "payload_too_large",
        "empty_list",
        "validation_failed",
        "not_runnable_until_b4",
        "step_limit",
        "project_required",
        "worktree_required",
        "cli_cannot_sandbox",
        "reviewer_limit_reached",
        "sensitive_file_blocked",
        "branch_exists",
        "project_run_active",
        "run_interrupted",
        "argv_invalid",
        "commit_branch_mismatch",
        "commit_invalid",
        "diff_failed",
        "git_add_failed",
        "git_commit_failed",
        "git_push_failed",
        "git_status_failed",
        "process_unavailable",
        "project_invalid",
        "push_branch_invalid",
        "run_exists",
        "run_id_invalid",
        "run_invalid",
        "test_command_invalid",
        "test_command_unsafe",
        "test_commands_invalid",
        "self_install_forbidden",
        "worktree_create_failed",
        "worktree_path_invalid",
        "worktree_remove_failed",
        "origin_invalid",
        "workflow_disabled",
        "trigger_mismatch",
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
        "storage_failed",
        "terminal_unavailable",
        "not_initiated_or_expired",
        "state_mismatch",
        "provider_declined",
        "code_missing",
        "client_id_missing",
        "client_id_changed",
        "token_exchange_failed",
        "token_response_invalid",
        "id_token_library_missing",
        "id_token_invalid",
        "identity_changed",
        "nonce_mismatch",
        "scope_missing",
        "token_type_invalid",
        "access_token_missing",
        "credential_file_invalid",
        "reconnect_unavailable",
        "network_failed",
        "credential_store_failed",
        "internal_error",
        "callback_path_rejected",
        "native_error",
        "other",
        "quiet_wake_unavailable",
        "quiet_wake_microphone_unavailable",
        "quiet_wake_interrupted",
        "on_device_speech_unavailable",
        "speech_permission_denied",
        "device_not_alive",
        "wake_phrase_nonexact",
        "wake_window_unavailable",
        "wake_window_failed",
        "wake_callback_failed",
        "voice_discovery_pending",
        "speech_service_unavailable",
        "webview_unavailable",
        "route_changed",
        "silence_timeout",
        "stt_failure",
        "goodbye",
        "capture_error",
        "turn_failed",
        "app_hidden",
        "user_disabled",
        "system_error",
        "no_speech",
        "on_device_unavailable",
        "audio_engine_failed",
        "cancelled",
        "timeout",
        "interrupted",
        "busy",
        "helper_unavailable",
        "unsupported_os",
        "prepare_failed",
        "compile_failed",
        "assets_unavailable",
        "locale_mismatch",
        "gh_missing",
        "gh_not_logged_in",
        "gh_unreachable",
        "gh_timeout",
        "gh_failed",
        "gh_output_too_large",
        "repo_not_found",
        "repo_archived",
        "path_denied",
        "project_limit_reached",
        "materialize_failed",
        "sync_unavailable",
        "no_match",
        "ambiguous",
        "github_check_failed",
        "event_missing",
        "prompt_too_large",
    }
)
ROUTES = frozenset({"built_in", "bluetooth", "other", "missing"})
RECOGNITION_KINDS = frozenset({"task", "partial", "final", "no_result", "error"})
PHRASE_CATEGORIES = frozenset(
    {
        "started",
        "exact_hey_april",
        "exact_april_wake_up",
        "phrase_with_extra_words",
        "partial_phrase",
        "wake_token_only",
        "other_speech",
        "empty",
        "callback_error",
    }
)
RECOGNITION_ERROR_CATEGORIES = frozenset(
    {
        "none",
        "assets_missing",
        "dictation_disabled",
        "recognizer_initialization_failed",
        "request_cancelled",
        "speech_service_failure",
        "task_already_active",
        "speech_service_invalidated",
        "speech_service_interrupted",
        "no_speech",
        "speech_not_authorized",
        "speech_framework_error",
        "speech_service_other",
        "recognizer_service_other",
        "unknown_error",
    }
)
TEXT_BUCKETS = frozenset({"0", "1-20", "21-200", "200+"})
LANGUAGE_MODEL_REASONS = frozenset(
    {"unsupported_os", "prepare_failed", "compile_failed", "assets_unavailable", "locale_mismatch"}
)
REQUEST_PROFILES = frozenset({"contextual_search", "contextual", "plain"})
WAKE_LOCALES = frozenset({"en_GB", "en_US", "en_IE", "en_IN", "en_AU"})
LANGUAGE_MODEL_STATES = frozenset({"preparing", "ready", "failed", "rejected"})
CHATGPT_MODEL_SIZE_BUCKETS = frozenset({"<1MB", "1-4MB", "4-8MB"})
GITHUB_CONTEXT_KINDS = frozenset({"catalog", "single", "multiple"})
GITHUB_CONTEXT_SIZE_BUCKETS = frozenset({"0", "1-1000", "1001-5000", "5001+"})
GITHUB_MATERIALIZE_KINDS = frozenset({"local", "managed"})
VERIFY_GITHUB_STEPS = frozenset({"status", "sync", "preview", "auto_resolve"})
_FIELDS = frozenset(
    {
        "action",
        "state",
        "reason",
        "enabled",
        "active",
        "mic_ready",
        "supported",
        "success",
        "count",
        "version",
        "http_status",
        "size_bucket",
        "kind",
        "step",
        "ready_seq",
        "enrolled_active",
        "reenroll_needed",
        "input_route",
        "output_route",
        "input_supported",
        "output_supported",
        "alive_unknown_count",
        "result_kind",
        "phrase_category",
        "task_generation",
        "callback_count",
        "task_age_ms",
        "word_count",
        "alternative_count",
        "alternative_wake_token",
        "diagnostics_active",
        "phrase_match",
        "detected_emitted",
        "latency_ms",
        "playback_ms",
        "phrase_index",
        "attempt",
        "ms",
        "text_bucket",
        "language_model_reason",
        "error_category",
        "error_code",
        "error_type",
        "request_profile",
        "wake_distance",
        "locale",
        "language_model",
        "workflow_index",
        "node_type",
    }
)
_ERROR_TYPE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")


def valid_error_type(value: object) -> bool:
    """Return whether a class-name token is safe for fixed diagnostics/UI."""
    return isinstance(value, str) and _ERROR_TYPE_PATTERN.fullmatch(value) is not None


def safe_error_type(value: object) -> str:
    """Reduce a class name to a bounded token, hiding malformed values."""
    if isinstance(value, str) and _ERROR_TYPE_PATTERN.fullmatch(value) is not None:
        return value
    return "Exception"


class LiveDiagnostics:
    """Thread-safe, bounded, append-only JSON lines and optional console echo."""

    def __init__(self, path: Path = DEFAULT_LOG, *, echo: bool = True) -> None:
        self.path = path
        self.echo = echo
        self._lock = threading.RLock()
        self._ready = False

    def _open_path(self) -> None:
        folder = self.path.parent
        if folder.is_symlink() or self.path.is_symlink():
            raise OSError("Unsafe diagnostics path.")
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        if folder.stat().st_uid != os.getuid():
            raise OSError("Diagnostics folder is not owned by this user.")
        folder.chmod(0o700)
        self._ready = True

    def _write(self, content: bytes) -> None:
        if not self._ready:
            self._open_path()
        # Rotation keeps local disk use bounded, without ever opening
        # world-readable logs or following symlinks.
        if self.path.is_symlink():
            raise OSError("Unsafe diagnostics file.")
        if self.path.exists():
            metadata = self.path.stat()
            if (
                metadata.st_uid != os.getuid()
                or metadata.st_nlink != 1
                or not stat.S_ISREG(metadata.st_mode)
            ):
                raise OSError("Unsafe diagnostics file ownership.")
            # An older tee-created log may be 0644. Restrict it *before*
            # rotating, so backup copies never expose activity metadata.
            self.path.chmod(0o600)
            if metadata.st_size > MAX_LOG_BYTES:
                backup = self.path.with_name("live.log.1")
                if backup.is_symlink():
                    raise OSError("Unsafe diagnostics backup.")
                os.replace(self.path, backup)
        fd = os.open(
            self.path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            metadata = os.fstat(fd)
            if (
                metadata.st_uid != os.getuid()
                or metadata.st_nlink != 1
                or not stat.S_ISREG(metadata.st_mode)
            ):
                raise OSError("Unsafe diagnostics file ownership.")
            os.fchmod(fd, 0o600)
            os.write(fd, content)
        finally:
            os.close(fd)

    @staticmethod
    def _fields(metadata: dict[str, Any], event_name: str | None = None) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        for key, value in metadata.items():
            if key not in _FIELDS:
                continue
            if event_name == "verify.github" and key == "count" and metadata.get("step") != "sync":
                continue
            if key in {
                "enabled",
                "active",
                "mic_ready",
                "supported",
                "success",
                "enrolled_active",
                "reenroll_needed",
                "input_supported",
                "output_supported",
                "alternative_wake_token",
                "diagnostics_active",
                "phrase_match",
                "detected_emitted",
            }:
                if type(value) is bool:
                    clean[key] = value
            elif key in {
                "count",
                "ready_seq",
                "http_status",
                "task_generation",
                "callback_count",
                "task_age_ms",
                "word_count",
                "alternative_count",
                "latency_ms",
                "playback_ms",
                "ms",
                "attempt",
                "phrase_index",
                "workflow_index",
                "exit_code",
            }:
                maximum = (
                    300_000
                    if key in {"task_age_ms", "playback_ms"}
                    else 30_000
                    if key == "ms"
                    else 100_000
                )
                if key == "phrase_index":
                    maximum = 7
                if key == "attempt":
                    maximum = 1000
                if key == "exit_code":
                    maximum = 255
                if type(value) is int and 0 <= value <= maximum:
                    clean[key] = value
            elif key == "version" and event_name == "brain.save":
                if type(value) is int and 1 <= value <= 100_000:
                    clean[key] = value
            elif key == "error_code":
                if type(value) is int and -100_000 <= value <= 100_000:
                    clean[key] = value
            elif key == "error_type":
                if event_name == "chatgpt.signin" and valid_error_type(value):
                    clean[key] = value
            elif key == "node_type" and event_name == "workflow.run":
                from services.brain.graph import PORTS

                if value in PORTS:
                    clean[key] = value
            elif isinstance(value, str) and (
                (key == "action" and value in ACTIONS)
                or (key == "state" and value in STATES)
                or (
                    key == "state"
                    and event_name == "verify.github"
                    and value in {"pass", "fail", "skipped"}
                )
                or (key == "reason" and value in REASONS)
                or (
                    key == "kind"
                    and event_name == "github.context"
                    and value in GITHUB_CONTEXT_KINDS
                )
                or (
                    key == "kind"
                    and event_name == "github.materialize"
                    and value in GITHUB_MATERIALIZE_KINDS
                )
                or (
                    key == "step" and event_name == "verify.github" and value in VERIFY_GITHUB_STEPS
                )
                or (key in {"input_route", "output_route"} and value in ROUTES)
                or (key == "result_kind" and value in RECOGNITION_KINDS)
                or (key == "phrase_category" and value in PHRASE_CATEGORIES)
                or (
                    key == "text_bucket"
                    and value in TEXT_BUCKETS
                    and event_name == "conversation.listen"
                )
                or (key == "language_model_reason" and value in LANGUAGE_MODEL_REASONS)
                or (key == "request_profile" and value in REQUEST_PROFILES)
                or (key == "locale" and value in WAKE_LOCALES)
                or (key == "language_model" and value in LANGUAGE_MODEL_STATES)
                or (
                    key == "size_bucket"
                    and event_name == "chatgpt.models"
                    and value in CHATGPT_MODEL_SIZE_BUCKETS
                )
                or (
                    key == "size_bucket"
                    and event_name == "github.context"
                    and value in GITHUB_CONTEXT_SIZE_BUCKETS
                )
            ):
                clean[key] = value
            elif key == "wake_distance":
                if type(value) is int and 0 <= value <= 20:
                    clean[key] = value
            elif (
                key == "error_category"
                and isinstance(value, str)
                and value in RECOGNITION_ERROR_CATEGORIES
            ) or (key == "alive_unknown_count" and type(value) is int and 0 <= value <= 100_000):
                clean[key] = value
        return clean

    def emit(self, event: str, **metadata: Any) -> bool:
        if not isinstance(event, str) or event not in EVENTS:
            return False
        payload = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "event": event,
            **self._fields(metadata, event),
        }
        line = json.dumps(payload, separators=(",", ":"), sort_keys=False)
        with self._lock:
            try:
                self._write((line + "\n").encode("utf-8"))
            except OSError:
                # Broken logging cannot make April crash or weaken approvals.
                return False
            if self.echo:
                print("APRIL EVENT " + line, file=sys.stdout, flush=True)
        return True


diagnostics = LiveDiagnostics()


def event(name: str, **metadata: Any) -> bool:
    """Emit only fixed, public diagnostic codes; never log arbitrary user data."""
    return diagnostics.emit(name, **metadata)
