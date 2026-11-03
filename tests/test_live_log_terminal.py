"""Terminal automation for APRIL's live log is fixed, bounded and nonblocking."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

from apps.desktop.live_log_terminal import (
    APPLE_SCRIPT,
    LOG_FOLLOW_COMMAND,
    _open_window,
    start_terminal_log_window,
)


def test_terminal_uses_fixed_apple_script_and_no_shell_or_user_paths() -> None:
    assert LOG_FOLLOW_COMMAND == (
        'tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"'
    )
    assert APPLE_SCRIPT[0] == 'tell application "Terminal"'
    assert APPLE_SCRIPT[-1] == "end tell"
    assert "do script" in APPLE_SCRIPT[1]
    assert "tail -n 80 -F" in APPLE_SCRIPT[1]
    for token in ("{{", "{user}", "prompt", "device_uid"):
        assert token not in "".join(APPLE_SCRIPT)

    with (
        patch("apps.desktop.live_log_terminal.subprocess.run") as run,
        patch("apps.desktop.live_log_terminal.event") as logged,
    ):
        run.return_value = MagicMock(returncode=0)
        _open_window()
        argv = run.call_args.args[0]
        assert argv[0] == "/usr/bin/osascript"
        assert argv[1:] == [
            "-e", APPLE_SCRIPT[0],
            "-e", APPLE_SCRIPT[1],
            "-e", APPLE_SCRIPT[2],
        ]
        assert run.call_args.kwargs["check"] is False
        assert run.call_args.kwargs["timeout"] == 20
        assert "shell" not in run.call_args.kwargs
        logged.assert_called_once_with("terminal.open", state="success")


def test_terminal_automation_failure_is_logged_without_crashing() -> None:
    with (
        patch("apps.desktop.live_log_terminal.subprocess.run") as run,
        patch("apps.desktop.live_log_terminal.event") as logged,
    ):
        run.return_value = MagicMock(returncode=1)
        _open_window()
        logged.assert_called_once_with("terminal.failed", state="failed")

        logged.reset_mock()
        run.side_effect = subprocess.TimeoutExpired("osascript", timeout=20)
        _open_window()
        logged.assert_called_once_with(
            "terminal.failed", state="failed", reason="terminal_unavailable"
        )


def test_terminal_start_is_background_thread_and_only_on_macos() -> None:
    with (
        patch("apps.desktop.live_log_terminal.sys.platform", "darwin"),
        patch("apps.desktop.live_log_terminal.threading.Thread") as thread,
    ):
        assert start_terminal_log_window()
        thread.assert_called_once()
        assert thread.call_args.kwargs["daemon"] is True
        assert thread.call_args.kwargs["target"] is _open_window
        thread.return_value.start.assert_called_once()

    with (
        patch("apps.desktop.live_log_terminal.sys.platform", "linux"),
        patch("apps.desktop.live_log_terminal.threading.Thread") as thread,
    ):
        assert not start_terminal_log_window()
        thread.assert_not_called()
