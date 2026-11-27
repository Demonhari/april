"""Subscription-first, proposal-only adapters for locally installed official CLIs.

No API keys are sent, no arbitrary shell is offered, and model-generated tool
execution is disabled/limited. This is a personal preview, not a security sandbox.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Literal

from services.developer.common import DeveloperError, private_dir, redact
from services.developer.process import run_process
from services.developer.terminal_bridge import request_terminal_worker

AUTH_NAMES = ("claude", "codex")
# Only pass platform settings required for the user's signed-in CLIs.
# Environment variables from projects and other connected apps are untrusted.
CLI_ENV_KEYS = frozenset(
    {
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "TERM",
        "TMPDIR",
        "XDG_CONFIG_HOME",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)


def validated_claude_config_directory(raw: str | None, home: Path) -> str | None:
    """Allow only an explicit, existing, owner-controlled configuration folder.

    Never access credentials here. This only selects which directory the official
    Claude executable will use if the operator already configured one.
    """
    if not raw or len(raw) > 4096:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute() or ".." in candidate.parts:
        return None
    try:
        canonical = candidate.resolve(strict=True)
        root = home.resolve(strict=True)
        if (
            canonical != candidate
            or not canonical.is_relative_to(root)
            or canonical == root
            or not canonical.is_dir()
            or canonical.stat().st_uid != os.getuid()
        ):
            return None
    except (OSError, RuntimeError):
        return None
    return str(canonical)


def cli_environment() -> dict[str, str]:
    """Do not inherit API keys, tokens or arbitrary host settings."""
    env = {key: value for key, value in os.environ.items() if key in CLI_ENV_KEYS}
    path = [
        str(Path.home() / ".local/bin"),
        str(Path.home() / ".cargo/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    for folder in sorted((Path.home() / ".nvm/versions/node").glob("*/bin")):
        path.append(str(folder))
    env["HOME"] = str(Path.home())
    env["PATH"] = os.pathsep.join(path)
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    selected = validated_claude_config_directory(os.environ.get("CLAUDE_CONFIG_DIR"), Path.home())
    if selected is not None:
        env["CLAUDE_CONFIG_DIR"] = selected
    return env


def command_path(name: str, env: dict[str, str]) -> str:
    found = shutil.which(name, path=env["PATH"])
    if not found:
        raise DeveloperError(
            f"{name} CLI is not available to the installed APRIL app.", reason="cli_not_found"
        )
    path = Path(found).resolve(strict=True)
    info = path.stat()
    if not path.is_file() or info.st_uid not in {os.getuid(), 0} or info.st_mode & 0o022:
        raise DeveloperError(f"Unsafe permissions for the {name} executable.", reason="cli_unsafe")
    return str(path)


def parse_claude(stdout: str) -> dict[str, Any]:
    try:
        envelope = json.loads(stdout)
        if envelope.get("is_error"):
            raise DeveloperError(
                "Claude returned an error; no fallback was attempted.", reason="cli_failed"
            )
        value = envelope.get("structured_output")
        if value is None:
            value = json.loads(envelope.get("result", ""))
        if not isinstance(value, dict):
            raise ValueError("Claude's structured response is not an object.")
        return value
    except (ValueError, TypeError) as exc:
        raise DeveloperError(
            "Claude did not return valid structured JSON.", reason="cli_output_invalid"
        ) from exc


def parse_codex(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeveloperError(
            "Codex did not produce valid structured JSON.", reason="cli_output_invalid"
        ) from exc
    if not isinstance(value, dict):
        raise DeveloperError("Codex response is not an object.", reason="cli_output_invalid")
    return value


def classify_claude_auth_status(stdout: str, returncode: int) -> tuple[bool, str]:
    """Interpret the documented Claude CLI JSON without exposing account details.

    OAuth methods are evidence of Claude.ai authentication, not proof of a
    particular plan tier, account quota, or the success of a future inference.
    API key and third-party methods must not be mistaken for subscription login.
    """
    try:
        info = json.loads(stdout)
    except (ValueError, TypeError):
        return False, "status_unavailable"
    if not isinstance(info, dict):
        return False, "status_unavailable"
    if returncode != 0 or info.get("loggedIn") is not True:
        return False, "not_signed_in"
    method = info.get("authMethod")
    if method in {"claude.ai", "oauth_token", "subscription"}:
        return True, "claude_oauth"
    if method in {"api_key", "api_key_helper", "third_party"}:
        return False, "non_subscription_auth"
    if method == "none":
        return False, "not_signed_in"
    return False, "unsupported_auth_method"


def classify_claude_text_status(stdout: str, returncode: int) -> tuple[bool, str]:
    """Classify only the explicit account login line; never expose account details."""
    if returncode != 0:
        return False, "text_status_failed"
    methods = [
        line.partition(":")[2].strip().casefold()
        for line in stdout.splitlines()
        if line.strip().casefold().startswith("login method:")
    ]
    if len(methods) != 1:
        return False, "text_status_unrecognised"
    if methods[0] in {
        "claude pro account",
        "claude max account",
        "claude team account",
        "claude enterprise account",
    }:
        return True, "claude_subscription_text"
    if methods[0] in {"api key", "anthropic api key", "anthropic console account"}:
        return False, "non_subscription_auth"
    return False, "unsupported_login_method"


class Providers:
    """Run only reviewed argument lists in a private cwd; no arbitrary command tool."""

    def __init__(self, directory: Path) -> None:
        self.directory = private_dir(directory)

    def status(self, name: str, *, allow_bridge: bool = True) -> dict[str, Any]:
        if name not in AUTH_NAMES:
            raise DeveloperError("Unknown coding provider.")
        if name == "claude" and allow_bridge:
            try:
                bridged = request_terminal_worker("status")
            except DeveloperError:
                bridged = None
            if bridged is not None and bridged.get("ok"):
                remote = bridged.get("result")
                if (
                    isinstance(remote, dict)
                    and remote.get("provider") == "claude"
                    and isinstance(remote.get("subscription_authenticated"), bool)
                ):
                    bridge_status = dict(remote)
                    bridge_status["execution_context"] = "terminal_worker"
                    bridge_status["action"] = (
                        "Claude is authenticated in the APRIL Terminal worker. "
                        "Keep its Terminal session open while using Developer Mode."
                        if bridge_status["subscription_authenticated"]
                        else "Sign in to the official Claude CLI from Terminal. "
                        "Do not export or paste OAuth tokens."
                    )
                    return bridge_status
        env = cli_environment()
        try:
            binary = command_path(name, env)
        except (DeveloperError, OSError, ValueError):
            return {
                "installed": False,
                "subscription_authenticated": False,
                "provider": name,
                "authentication_state": "cli_unavailable",
                "action": "Check the official CLI installation in Terminal.",
            }

        # Use JSON first; older or newer official CLIs may return a different
        # schema. The --text probe is only accepted for an exact Pro/Max/Team/
        # Enterprise account login and cannot override an explicit API-key login.
        binary_args = (
            [binary, "auth", "status"] if name == "claude" else [binary, "login", "status"]
        )
        try:
            result = run_process(
                binary_args, cwd=self.directory, env=env, timeout=20, output_limit=16384
            )
        except (DeveloperError, OSError, ValueError):
            result = None

        probe_states: dict[str, str | bool] = {}
        if name == "claude":
            authenticated, state = (
                classify_claude_auth_status(result.stdout, result.returncode)
                if result is not None
                else (False, "status_command_failed")
            )
            probe_states = {
                "json_status": state,
                "text_status": "not_run",
                "explicit_config_directory": "CLAUDE_CONFIG_DIR" in env,
            }
            if not authenticated and state != "non_subscription_auth":
                try:
                    text_result = run_process(
                        [binary, "auth", "status", "--text"],
                        cwd=self.directory,
                        env=env,
                        timeout=20,
                        output_limit=16384,
                    )
                except (DeveloperError, OSError, ValueError):
                    text_result = None
                if text_result is not None:
                    text_ok, text_state = classify_claude_text_status(
                        text_result.stdout, text_result.returncode
                    )
                    probe_states["text_status"] = text_state
                    if text_ok or text_state == "non_subscription_auth":
                        authenticated, state = text_ok, text_state
                    elif (
                        state in {"status_unavailable", "unsupported_auth_method"}
                        and text_state != "text_status_failed"
                    ):
                        state = text_state
                else:
                    probe_states["text_status"] = "command_unavailable"
                    if state == "status_command_failed":
                        state = "auth_probe_unavailable"
            if authenticated:
                action = (
                    "Claude account login detected. Plan tier, quota and live "
                    "inference have not been verified."
                )
            elif state == "non_subscription_auth":
                action = (
                    "Claude is using API-key or Console authentication, not "
                    "Claude subscription login."
                )
            else:
                action = (
                    "Claude is not authenticated in APRIL's app process. "
                    "On macOS, from the APRIL source checkout run "
                    "'./start-claude-bridge.sh' in Terminal, keep it open, "
                    "then check provider sign-in again. No login or token export required."
                )
        else:
            authenticated = bool(
                result is not None
                and result.returncode == 0
                and "chatgpt" in (result.stdout + result.stderr).casefold()
            )
            state = "chatgpt_login" if authenticated else "not_verified"
            action = (
                "ChatGPT login detected. Plan tier and remaining usage are not checked."
                if authenticated
                else "Run 'codex login status' in Terminal."
            )
        return {
            "installed": True,
            "subscription_authenticated": authenticated,
            "provider": name,
            "authentication_state": state,
            "action": action,
            "probe_states": probe_states if name == "claude" else {},
        }

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
        *,
        allow_bridge: bool = True,
        cwd: Path | None = None,
        mode: Literal["write_worktree", "read_only"] = "read_only",
    ) -> dict[str, Any]:
        if name not in AUTH_NAMES:
            raise DeveloperError("Unknown coding provider.")
        if cancelled.is_set():
            raise DeveloperError("Task cancelled.")
        if mode not in {"write_worktree", "read_only"}:
            raise DeveloperError("Invalid CLI permission mode.")
        workdir: Path | None = None
        if cwd is not None:
            try:
                workdir = cwd.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise DeveloperError(
                    "CLI worktree is unavailable.", reason="worktree_unavailable"
                ) from exc
            if not workdir.is_dir():
                raise DeveloperError("CLI worktree is unavailable.", reason="worktree_unavailable")
            if mode == "write_worktree" and name != "codex":
                raise DeveloperError("cli_cannot_sandbox")
        elif mode == "write_worktree":
            raise DeveloperError("cli_cannot_sandbox")
        if name == "claude" and allow_bridge and cwd is None:
            response = request_terminal_worker(
                "generate", prompt=prompt, schema=schema, cancelled=cancelled
            )
            if response is not None:
                if response.get("ok") is not True:
                    raise DeveloperError(
                        "Claude Terminal worker rejected generation: "
                        + str(response.get("error", "unknown"))[:80]
                    )
                payload = response.get("result")
                if not isinstance(payload, dict):
                    raise DeveloperError("Claude Terminal worker returned an invalid object.")
                return payload
        if not self.status(name, allow_bridge=False)["subscription_authenticated"]:
            raise DeveloperError(
                f"{name} must be signed in with its subscription, not a paid API key.",
                reason="cli_not_signed_in",
            )
        env = cli_environment()
        binary = command_path(name, env)
        with tempfile.TemporaryDirectory(prefix="agent-", dir=self.directory) as temporary:
            cwd = Path(temporary)
            cwd.chmod(0o700)
            schema_file = cwd / "response-schema.json"
            schema_file.write_text(json.dumps(schema), encoding="utf-8")
            schema_file.chmod(0o600)
            if name == "claude":
                # A tool-free, non-persistent read-only planning session.
                mcp_file = cwd / "mcp.json"
                mcp_file.write_text('{"mcpServers":{}}', encoding="utf-8")
                # A reviewer may need one or more Read/Glob/Grep calls before
                # producing its required structured verdict. Keep the budget
                # small but allow those reads and the final answer.
                max_turns = "4" if workdir is not None and mode == "read_only" else "1"
                args = [
                    binary,
                    "-p",
                    "--tools",
                    "Read,Glob,Grep" if workdir is not None and mode == "read_only" else "",
                    *(["--permission-mode", "plan"] if workdir is not None else []),
                    "--strict-mcp-config",
                    "--mcp-config",
                    str(mcp_file),
                    "--max-turns",
                    max_turns,
                    "--no-session-persistence",
                    "--output-format",
                    "json",
                    "--json-schema",
                    json.dumps(schema),
                ]
            else:
                output = cwd / "response.json"
                args = [
                    binary,
                    "exec",
                    "--sandbox",
                    "workspace-write" if mode == "write_worktree" else "read-only",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--ignore-user-config",
                    "--output-schema",
                    str(schema_file),
                    "--output-last-message",
                    str(output),
                    "-",
                ]
            result = run_process(
                args,
                cwd=workdir or cwd,
                env=env,
                input_text=prompt,
                timeout=900,
                cancel=cancelled,
                output_limit=1024 * 1024,
            )
            if result.returncode:
                # Provider logs may contain proprietary source or credentials.
                failure_text = (result.stderr or "").casefold()
                if any(
                    marker in failure_text
                    for marker in ("rate limit", "rate-limit", "too many requests", "429")
                ):
                    raise DeveloperError(
                        f"{name} CLI request was rate limited.", reason="rate_limited"
                    )
                raise DeveloperError(
                    f"{name} failed (exit {result.returncode}): "
                    + redact((result.stderr or "")[-300:]),
                    reason="cli_failed",
                )
            return parse_claude(result.stdout) if name == "claude" else parse_codex(output)
