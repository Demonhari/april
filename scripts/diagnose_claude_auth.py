"""Compare Claude subscription status in Terminal and APRIL-like subprocess contexts.

No model calls, login, token reads, keychain inspection or account data output.
Print only classifications, whether the same binary was selected, and whether
a custom configuration-directory environment variable is present.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from services.developer.common import DeveloperError
from services.developer.process import run_process
from services.developer.providers import (
    classify_claude_auth_status,
    classify_claude_text_status,
    cli_environment,
    command_path,
    validated_claude_config_directory,
)


def check_login(binary: str | None, env: dict[str, str], directory: Path) -> dict[str, Any]:
    """Inspect status using the exact official Claude CLI, never shelling out."""
    if not binary:
        return {"authenticated": False, "reason": "cli_not_found"}
    try:
        result = run_process(
            [binary, "auth", "status"], cwd=directory, env=env, timeout=20, output_limit=16384
        )
        approved, reason = classify_claude_auth_status(result.stdout, result.returncode)
    except (DeveloperError, OSError, ValueError):
        approved, reason = False, "status_command_failed"
    if not approved and reason != "non_subscription_auth":
        try:
            text_result = run_process(
                [binary, "auth", "status", "--text"],
                cwd=directory,
                env=env,
                timeout=20,
                output_limit=16384,
            )
            text_ok, text_reason = classify_claude_text_status(
                text_result.stdout, text_result.returncode
            )
            if text_ok or text_reason == "non_subscription_auth":
                approved, reason = text_ok, text_reason
        except (DeveloperError, OSError, ValueError):
            pass
    return {"authenticated": approved, "reason": reason}


def examine() -> dict[str, Any]:
    safe_april_env = cli_environment()
    ordinary_env = dict(safe_april_env)
    ordinary_env["PATH"] = os.environ.get("PATH", safe_april_env["PATH"])
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    safe_dir = validated_claude_config_directory(configured, Path.home())
    if safe_dir:
        ordinary_env["CLAUDE_CONFIG_DIR"] = safe_dir

    terminal_found = shutil.which("claude", path=ordinary_env["PATH"])
    try:
        april_found = command_path("claude", safe_april_env)
    except (DeveloperError, OSError, ValueError):
        april_found = None
    same_binary = bool(
        terminal_found and april_found and Path(terminal_found).resolve() == Path(april_found)
    )
    # A disposable directory is safer than bringing project hooks into this test.
    with tempfile.TemporaryDirectory(prefix="april-claude-probe-") as workspace:
        directory = Path(workspace)
        return {
            "terminal_path_login": check_login(terminal_found, ordinary_env, directory),
            "april_path_login_from_terminal": check_login(april_found, safe_april_env, directory),
            "same_cli_binary": same_binary,
            "custom_config_directory_in_shell": bool(configured),
            "custom_config_directory_usable": bool(safe_dir),
            "model_calls": 0,
            "secrets_or_account_details_returned": False,
        }


if __name__ == "__main__":
    print(json.dumps(examine(), indent=2, sort_keys=True))
