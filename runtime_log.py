"""Local, content-free diagnostics for interactive APRIL launches."""
from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time

_lock = threading.Lock()
_stream = None
_last = {}
_MAX_BYTES = 2 * 1024 * 1024


def _location(exc):
    # Never format an exception, its arguments, local variables or source lines.
    kind = type(exc).__name__
    if not re.fullmatch(r"[A-Za-z_]{1,64}", kind):
        kind = "Exception"
    tb = exc.__traceback__
    where = []
    while tb:
        code = tb.tb_frame.f_code
        filename = Path(code.co_filename).name
        if re.fullmatch(r"[A-Za-z0-9_]+\.py", filename):
            where.append(f"{filename}:{tb.tb_lineno}")
        tb = tb.tb_next
    return " ".join([kind, *where[-5:]])


def event(label, *, error=None, once=False):
    """Only pass application constants or validated operation names as labels."""
    if _stream is None:
        return
    try:
        message = label if error is None else f"{label} | {_location(error)}"
        with _lock:
            if _stream is None:
                return
            now = time.monotonic()
            if once and now - _last.get(message, -60) < 60:
                return
            if once:
                _last[message] = now
            if _stream.tell() >= _MAX_BYTES:
                _stream.seek(0)
                _stream.truncate()
            _stream.write(f"{datetime.now().isoformat(timespec='seconds')}  {message}\n")
            _stream.flush()
    except (OSError, ValueError):
        pass  # Logging must never break a bridge operation.


def _open_terminal(command):
    try:
        subprocess.run(["/usr/bin/open", "-g", "-b", "com.apple.Terminal", str(command)],
                       check=True, timeout=10, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        event("Terminal launch failed", error=exc)


def _terminal_script(path):
    # Only a fixed viewer runs in Terminal. No application data becomes shell code.
    return f"""#!/bin/sh
printf '\\033]0;APRIL live log\\007'
/usr/bin/tail -n +1 -f {shlex.quote(str(path))} &
viewer=$!
trap 'kill "$viewer" 2>/dev/null || true' EXIT
trap 'exit 0' HUP INT TERM
while [ -f "$0" ] && kill -0 {os.getpid()} 2>/dev/null && kill -0 "$viewer" 2>/dev/null; do
    /bin/sleep 1
done
"""


@contextmanager
def live_log(directory=None):
    """Start one viewer after taking the profile lock. Retain just two sessions."""
    global _stream
    directory = directory or Path.home() / "Library" / "Logs" / "APRIL"
    temporary = None
    try:
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                raise OSError("Unsafe log directory")
            directory.chmod(0o700)
            path = directory / "session.log"
            if path.exists() and not path.is_symlink() and path.is_file():
                path.replace(directory / "previous.log")
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            _stream = os.fdopen(fd, "w", encoding="utf-8")
            _last.clear()
            event("APRIL starting")
            temporary = tempfile.TemporaryDirectory(prefix="april-log-")
            command = Path(temporary.name) / "APRIL Live Log.command"
            command.write_text(_terminal_script(path), encoding="utf-8")
            command.chmod(0o700)
            threading.Thread(target=_open_terminal, args=(command,), daemon=True).start()
        except (OSError, RuntimeError) as exc:
            event("Log viewer unavailable", error=exc)
        try:
            yield
        except Exception as exc:
            event("Application failed", error=exc)
            raise
    finally:
        event("APRIL stopped")
        with _lock:
            stream, _stream = _stream, None
        if stream:
            try:
                stream.close()
            except OSError:
                pass
        if temporary:
            try:
                temporary.cleanup()
            except OSError:
                pass
