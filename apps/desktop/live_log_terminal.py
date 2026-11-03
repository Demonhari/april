"""Open one dedicated macOS Terminal log window for a foreground APRIL launch.

The command and destination are fixed and controlled by APRIL, never by chat,
model output or a selected device. No shell=True or dynamic AppleScript values.
Background wake-at-login launches deliberately do not open Terminal.
"""

from __future__ import annotations

import subprocess
import sys
import threading

from apps.desktop.diagnostics import event

# AppleScript string quotes contain only a fixed, audited shell command. The
# $HOME expansion happens in the new Terminal shell, not in Python or osascript.
LOG_FOLLOW_COMMAND = 'tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"'
APPLE_SCRIPT = (
    'tell application "Terminal"',
    'do script "tail -n 80 -F \\"$HOME/Library/Logs/APRIL/live.log\\""',
    "end tell",
)


def _open_window() -> None:
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", *[arg for line in APPLE_SCRIPT for arg in ("-e", line)]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
        event(
            "terminal.open" if result.returncode == 0 else "terminal.failed",
            state="success" if result.returncode == 0 else "failed",
        )
    except (OSError, subprocess.TimeoutExpired):
        event("terminal.failed", state="failed", reason="terminal_unavailable")


def start_terminal_log_window() -> bool:
    """Dispatch nonblocking Terminal automation on foreground macOS launches."""
    if sys.platform != "darwin":
        return False
    try:
        threading.Thread(
            target=_open_window,
            name="april-live-terminal-launch",
            daemon=True,
        ).start()
    except RuntimeError:
        event("terminal.failed", state="failed", reason="terminal_unavailable")
        return False
    return True
