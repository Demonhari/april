"""Owner-local Terminal-launched Claude worker for macOS Keychain process ancestry.

Use only when macOS APRIL.app cannot authenticate Claude Code under launchd.
The official Claude CLI stays in the same Terminal-descended process tree.
No TCP, token export, arbitrary shell commands, or autonomous Git changes.
"""

from __future__ import annotations

import json
import os
import socket
import socketserver
import stat
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from services.developer.common import DeveloperError, private_dir

PROTOCOL_VERSION = 1
MAX_REQUEST = 1024 * 1024
MAX_REPLY = 1024 * 1024
SOCKET_SUBDIRECTORY = "claude-terminal-worker"


def default_socket_path() -> Path:
    return Path.home() / "Library/Application Support/APRIL" / SOCKET_SUBDIRECTORY / "claude.sock"


def _socket_is_owner_only(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (
        stat.S_ISSOCK(info.st_mode)
        and info.st_uid == os.getuid()
        and not (stat.S_IMODE(info.st_mode) & 0o077)
    )


def _send_request(
    payload: dict[str, Any],
    *,
    path: Path,
    timeout: float,
    cancelled: threading.Event | None = None,
) -> dict[str, Any] | None:
    """Return None only when the private Terminal worker is unavailable."""
    if not _socket_is_owner_only(path):
        return None
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    if len(encoded) > MAX_REQUEST:
        raise DeveloperError("Claude Terminal worker request exceeds its size limit.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2)
        try:
            client.connect(str(path))
        except OSError:
            return None
        client.sendall(encoded)
        client.settimeout(0.25)
        received = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            if cancelled is not None and cancelled.is_set():
                raise DeveloperError("Claude Terminal worker task cancelled.")
            if time.monotonic() > deadline:
                raise DeveloperError("Claude Terminal worker response timed out.")
            try:
                chunk = client.recv(16384)
            except TimeoutError:
                continue
            except OSError as exc:
                raise DeveloperError("Claude Terminal worker connection failed.") from exc
            if not chunk:
                raise DeveloperError("Claude Terminal worker disconnected unexpectedly.")
            received.extend(chunk)
            if len(received) > MAX_REPLY:
                raise DeveloperError("Claude Terminal worker response was too large.")
            if b"\n" in chunk:
                break
    try:
        raw = received.partition(b"\n")[0]
        response = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise DeveloperError("Claude Terminal worker returned invalid JSON.") from exc
    if not isinstance(response, dict) or response.get("version") != PROTOCOL_VERSION:
        raise DeveloperError("Claude Terminal worker protocol version mismatch.")
    return response


def request_terminal_worker(
    operation: str,
    *,
    prompt: str = "",
    schema: dict[str, Any] | None = None,
    cancelled: threading.Event | None = None,
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Ask a Terminal worker for status or a bounded, tool-free generation."""
    if operation not in {"status", "generate"}:
        raise DeveloperError("Unsupported Claude Terminal worker operation.")
    message: dict[str, Any] = {"version": PROTOCOL_VERSION, "operation": operation}
    if operation == "generate":
        if not isinstance(prompt, str) or len(prompt.encode("utf-8")) > 750000:
            raise DeveloperError("Claude prompt exceeds the Terminal worker limit.")
        if not isinstance(schema, dict):
            raise DeveloperError("Claude generation requires an output schema.")
        message.update({"id": uuid.uuid4().hex, "prompt": prompt, "schema": schema})
    target = path or default_socket_path()
    try:
        return _send_request(
            message,
            path=target,
            timeout=930 if operation == "generate" else 30,
            cancelled=cancelled,
        )
    except DeveloperError:
        if cancelled is not None and cancelled.is_set() and operation == "generate":
            with suppress(DeveloperError):
                _send_request(
                    {"version": PROTOCOL_VERSION, "operation": "cancel", "id": message["id"]},
                    path=target,
                    timeout=3,
                )
        raise


class _TerminalServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = False
    request_queue_size = 4

    def __init__(self, path: Path, providers: Any):
        self.providers = providers
        self.active: dict[str, threading.Event] = {}
        self.active_lock = threading.Lock()
        super().__init__(str(path), _TerminalRequestHandler)

    def handle_command(self, request: dict[str, Any]) -> dict[str, Any]:
        if request.get("version") != PROTOCOL_VERSION:
            return {"version": PROTOCOL_VERSION, "ok": False, "error": "protocol_mismatch"}
        operation = request.get("operation")
        if operation == "status":
            status = self.providers.status("claude", allow_bridge=False)
            return {"version": PROTOCOL_VERSION, "ok": True, "result": status}
        if operation == "cancel":
            request_id = request.get("id")
            with self.active_lock:
                flag = self.active.get(request_id) if isinstance(request_id, str) else None
                if flag is not None:
                    flag.set()
            return {"version": PROTOCOL_VERSION, "ok": True, "cancelled": flag is not None}
        if operation != "generate":
            return {"version": PROTOCOL_VERSION, "ok": False, "error": "unsupported_operation"}

        request_id = request.get("id")
        prompt = request.get("prompt")
        schema = request.get("schema")
        if (
            not isinstance(request_id, str)
            or len(request_id) != 32
            or not isinstance(prompt, str)
            or len(prompt.encode("utf-8")) > 750000
            or not isinstance(schema, dict)
        ):
            return {"version": PROTOCOL_VERSION, "ok": False, "error": "invalid_generation_request"}
        event = threading.Event()
        with self.active_lock:
            if self.active:
                return {"version": PROTOCOL_VERSION, "ok": False, "error": "worker_busy"}
            self.active[request_id] = event
        try:
            result = self.providers.generate("claude", prompt, schema, event, allow_bridge=False)
            if event.is_set():
                return {"version": PROTOCOL_VERSION, "ok": False, "error": "cancelled"}
            if not isinstance(result, dict):
                raise DeveloperError("Claude Terminal worker produced an invalid response.")
            return {"version": PROTOCOL_VERSION, "ok": True, "result": result}
        except (DeveloperError, ValueError, OSError):
            # Keep provider text, prompts and CLI errors out of the worker socket.
            kind = "cancelled" if event.is_set() else "generation_failed"
            return {"version": PROTOCOL_VERSION, "ok": False, "error": kind}
        finally:
            with self.active_lock:
                self.active.pop(request_id, None)

    def shutdown_active(self) -> None:
        with self.active_lock:
            for event in self.active.values():
                event.set()


class _TerminalRequestHandler(socketserver.StreamRequestHandler):
    server: _TerminalServer

    def handle(self) -> None:
        self.connection.settimeout(12)
        try:
            payload = self.rfile.readline(MAX_REQUEST + 1)
            if not payload.endswith(b"\n") or len(payload) > MAX_REQUEST:
                response: dict[str, Any] = {
                    "version": PROTOCOL_VERSION,
                    "ok": False,
                    "error": "invalid_request_size",
                }
            else:
                parsed = json.loads(payload)
                if not isinstance(parsed, dict):
                    response = {
                        "version": PROTOCOL_VERSION,
                        "ok": False,
                        "error": "invalid_request",
                    }
                else:
                    self.connection.settimeout(None)
                    response = self.server.handle_command(parsed)
        except (ValueError, OSError):
            response = {"version": PROTOCOL_VERSION, "ok": False, "error": "invalid_request"}
        encoded = json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n"
        if len(encoded) > MAX_REPLY:
            encoded = (
                json.dumps(
                    {"version": PROTOCOL_VERSION, "ok": False, "error": "output_limit"}
                ).encode()
                + b"\n"
            )
        try:
            self.wfile.write(encoded)
            self.wfile.flush()
        except (BrokenPipeError, OSError):
            pass


def create_terminal_server(path: Path, providers: Any) -> _TerminalServer:
    """Create a private Unix socket; refuse replacing a live or foreign endpoint."""
    # macOS Unix socket names have a much shorter byte limit than pytest's
    # ordinary /private/var/folders/... temporary directories. Keep the
    # production boundary and give a clear error instead of truncating paths.
    if len(os.fsencode(path)) > 99:
        raise DeveloperError("Terminal worker Unix socket path is too long.")
    directory = private_dir(path.parent)
    if path.parent.resolve() != directory:
        raise DeveloperError("Unsupported Terminal worker socket directory.")
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise DeveloperError("Refusing to replace an unsafe Terminal worker socket.")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(0.5)
            try:
                peer.connect(str(path))
            except OSError:
                path.unlink()
            else:
                raise DeveloperError("A Claude Terminal worker is already running.")
    old_umask = os.umask(0o077)
    try:
        server = _TerminalServer(path, providers)
        path.chmod(0o600)
    finally:
        os.umask(old_umask)
    return server


def main() -> None:
    import sys

    from services.developer.providers import Providers

    if sys.platform != "darwin":
        print("APRIL Claude Terminal worker is designed for macOS.", file=sys.stderr)
        raise SystemExit(1)
    if os.getuid() == 0:
        print("Run the Claude worker as your Mac user, without sudo.", file=sys.stderr)
        raise SystemExit(1)
    path = default_socket_path()
    provider_root = private_dir(path.parent / "provider")
    try:
        server = create_terminal_server(path, Providers(provider_root))
    except (DeveloperError, OSError) as exc:
        print("APRIL Claude worker cannot start: " + str(exc), file=sys.stderr)
        raise SystemExit(1) from None
    print("APRIL Claude Terminal worker active. Keep this Terminal open; Ctrl+C stops it.")
    print("Only local APRIL development proposals can use this worker; no tokens are copied.")
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("Stopping APRIL Claude Terminal worker.")
    finally:
        server.shutdown_active()
        server.server_close()
        if path.exists() and _socket_is_owner_only(path):
            path.unlink()


if __name__ == "__main__":
    main()
