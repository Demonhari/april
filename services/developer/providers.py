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
from typing import Any

from services.developer.common import DeveloperError, private_dir, redact
from services.developer.process import run_process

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
    return env


def command_path(name: str, env: dict[str, str]) -> str:
    found = shutil.which(name, path=env["PATH"])
    if not found:
        raise DeveloperError(f"{name} CLI is not available to the installed APRIL app.")
    path = Path(found).resolve(strict=True)
    info = path.stat()
    if not path.is_file() or info.st_uid not in {os.getuid(), 0} or info.st_mode & 0o022:
        raise DeveloperError(f"Unsafe permissions for the {name} executable.")
    return str(path)


def parse_claude(stdout: str) -> dict[str, Any]:
    try:
        envelope = json.loads(stdout)
        if envelope.get("is_error"):
            raise DeveloperError("Claude returned an error; no fallback was attempted.")
        value = envelope.get("structured_output")
        if value is None:
            value = json.loads(envelope.get("result", ""))
        if not isinstance(value, dict):
            raise ValueError("Claude's structured response is not an object.")
        return value
    except (ValueError, TypeError) as exc:
        raise DeveloperError("Claude did not return valid structured JSON.") from exc


def parse_codex(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeveloperError("Codex did not produce valid structured JSON.") from exc
    if not isinstance(value, dict):
        raise DeveloperError("Codex response is not an object.")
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


class Providers:
    """Run only reviewed argument lists in a private cwd; no arbitrary command tool."""

    def __init__(self, directory: Path) -> None:
        self.directory = private_dir(directory)

    def status(self, name: str) -> dict[str, Any]:
        if name not in AUTH_NAMES:
            raise DeveloperError("Unknown coding provider.")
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

        # Claude auth status itself emits JSON; --json is not a documented
        # argument for this subcommand and may fail on installed CLI versions.
        args = [binary, "auth", "status"] if name == "claude" else [
            binary, "login", "status"
        ]
        try:
            result = run_process(
                args, cwd=self.directory, env=env, timeout=20, output_limit=16384
            )
        except (DeveloperError, OSError, ValueError):
            return {
                "installed": True,
                "subscription_authenticated": False,
                "provider": name,
                "authentication_state": "status_command_failed",
                "action": "Check the official CLI status in Terminal.",
            }

        if name == "claude":
            authenticated, state = classify_claude_auth_status(
                result.stdout, result.returncode
            )
            if authenticated:
                action = (
                    "Claude.ai OAuth login detected. Plan tier and remaining "
                    "usage are not checked."
                )
            elif state == "non_subscription_auth":
                action = (
                    "Claude uses API-key or third-party authentication. "
                    "Sign in to Claude Code with your Claude subscription."
                )
            elif state == "not_signed_in":
                action = (
                    "Run 'claude auth login' in Terminal and choose "
                    "Claude account with subscription."
                )
            else:
                action = (
                    "Run 'claude auth status' in Terminal. APRIL could not "
                    "interpret the CLI response; no login was changed."
                )
        else:
            authenticated = (
                result.returncode == 0
                and "chatgpt" in (result.stdout + result.stderr).casefold()
            )
            state = "chatgpt_login" if authenticated else "not_verified"
            action = (
                "ChatGPT login detected. Plan tier and remaining usage are not checked."
                if authenticated else "Run 'codex login status' in Terminal."
            )
        return {
            "installed": True,
            "subscription_authenticated": authenticated,
            "provider": name,
            "authentication_state": state,
            "action": action,
        }

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
    ) -> dict[str, Any]:
        if name not in AUTH_NAMES:
            raise DeveloperError("Unknown coding provider.")
        if cancelled.is_set():
            raise DeveloperError("Task cancelled.")
        if not self.status(name)["subscription_authenticated"]:
            raise DeveloperError(
                f"{name} must be signed in with its subscription, not a paid API key."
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
                args = [
                    binary,
                    "-p",
                    "--tools",
                    "",
                    "--strict-mcp-config",
                    "--mcp-config",
                    str(mcp_file),
                    "--max-turns",
                    "1",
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
                    "read-only",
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
                cwd=cwd,
                env=env,
                input_text=prompt,
                timeout=900,
                cancel=cancelled,
                output_limit=1024 * 1024,
            )
            if result.returncode:
                # Provider logs may contain proprietary source or credentials.
                raise DeveloperError(
                    f"{name} failed (exit {result.returncode}): "
                    + redact((result.stderr or "")[-300:])
                )
            return parse_claude(result.stdout) if name == "claude" else parse_codex(output)
