"""Bounded trusted subprocesses with cancellation; not an untrusted-code sandbox.

No agent, API, tool registry, or CLI exposes this helper in the current preview.
A future integration must use APRIL's authoritative permission and isolation paths.
"""

from __future__ import annotations

import math
import os
import selectors
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from services.developer.common import MAX_OUTPUT_BYTES, DeveloperError


@dataclass(frozen=True)
class Outcome:
    returncode: int
    stdout: str
    stderr: str


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    input_text: str = "",
    timeout: float = 900,
    cancel: threading.Event | None = None,
    output_limit: int = MAX_OUTPUT_BYTES,
) -> Outcome:
    if not argv or not Path(argv[0]).is_absolute():
        raise DeveloperError("An absolute executable path is required.")
    if not math.isfinite(timeout) or timeout <= 0 or output_limit <= 0:
        raise DeveloperError("Process limits must be finite and positive.")
    if cancel is not None and cancel.is_set():
        raise DeveloperError("Task cancelled.")
    process = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=dict(env),
        shell=False,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    data = input_text.encode()
    written = 0
    chunks: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            for name, pipe in (("stdout", process.stdout), ("stderr", process.stderr)):
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ, name)
            if data:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
            else:
                process.stdin.close()
            while selector.get_map():
                if cancel is not None and cancel.is_set():
                    raise DeveloperError("Task cancelled.", reason="cancelled")
                if time.monotonic() > deadline:
                    raise DeveloperError(
                        "Command timed out; APRIL did not retry it.", reason="cli_timeout"
                    )
                for key, _mask in selector.select(0.1):
                    if key.data == "stdin":
                        try:
                            written += os.write(key.fd, data[written : written + 16384])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            written = len(data)
                        if written == len(data):
                            selector.unregister(key.fileobj)
                            process.stdin.close()
                    else:
                        try:
                            block = os.read(key.fd, 16384)
                        except BlockingIOError:
                            continue
                        if not block:
                            selector.unregister(key.fileobj)
                            continue
                        chunks[key.data].extend(block)
                        if sum(map(len, chunks.values())) > output_limit:
                            raise DeveloperError(
                                "Command output exceeded the safety limit.",
                                reason="cli_output_too_large",
                            )
            while process.poll() is None:
                if (cancel is not None and cancel.is_set()) or time.monotonic() > deadline:
                    raise DeveloperError(
                        "Command interrupted before it exited.", reason="cli_interrupted"
                    )
                time.sleep(0.05)
        assert process.returncode is not None
        return Outcome(
            process.returncode,
            chunks["stdout"].decode("utf-8", "replace"),
            chunks["stderr"].decode("utf-8", "replace"),
        )
    finally:
        # Clean up this process group. A descendant can escape by starting a new
        # session: process-group cleanup is not a sandbox for untrusted code.
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=0.3)
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=2)
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()
