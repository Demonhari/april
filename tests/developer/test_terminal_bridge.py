"""Offline Unix socket and terminal-context Claude proposal tests."""

from __future__ import annotations

import os
import stat
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from services.developer.common import DeveloperError
from services.developer.providers import Providers
from services.developer.terminal_bridge import (
    PROTOCOL_VERSION,
    create_terminal_server,
    request_terminal_worker,
)


@pytest.fixture
def short_socket_path() -> Iterator[Path]:
    """Create a 0700 socket directory whose name fits macOS's AF_UNIX limit.

    pytest's default tmp_path can exceed 99 UTF-8 bytes on macOS, so these
    tests must not weaken the production path-length check.
    """
    with tempfile.TemporaryDirectory(prefix="april-ipc-", dir="/tmp") as directory:
        path = Path(directory) / "claude.sock"
        assert len(os.fsencode(path)) <= 99
        yield path


class FakeClaude:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def status(self, name: str, *, allow_bridge: bool = True) -> dict[str, object]:
        assert name == "claude"
        assert allow_bridge is False
        self.calls.append("status")
        return {
            "provider": "claude",
            "installed": True,
            "subscription_authenticated": True,
            "authentication_state": "claude_oauth",
        }

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, object],
        cancelled: threading.Event,
        *,
        allow_bridge: bool = True,
    ) -> dict[str, object]:
        assert name == "claude"
        assert allow_bridge is False
        assert not cancelled.is_set()
        assert prompt == "sample prompt"
        assert schema == {"type": "object"}
        self.calls.append("generate")
        return {"result": "reviewed proposal"}


def test_private_bridge_status_and_generation(short_socket_path: Path) -> None:
    path = short_socket_path
    fake = FakeClaude()
    server = create_terminal_server(path, fake)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        info = path.stat()
        assert stat.S_ISSOCK(info.st_mode)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_uid == os.getuid()
        response = request_terminal_worker("status", path=path)
        assert response is not None
        assert response["ok"] is True
        assert response["result"]["subscription_authenticated"] is True
        result = request_terminal_worker(
            "generate",
            prompt="sample prompt",
            schema={"type": "object"},
            path=path,
        )
        assert result == {
            "version": PROTOCOL_VERSION,
            "ok": True,
            "result": {"result": "reviewed proposal"},
        }
        assert fake.calls == ["status", "generate"]
        with pytest.raises(DeveloperError, match="already running"):
            create_terminal_server(path, FakeClaude())
    finally:
        server.shutdown_active()
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        path.unlink(missing_ok=True)


def test_bridge_absent_or_unsupported_is_not_authentication(tmp_path: Path) -> None:
    assert request_terminal_worker("status", path=tmp_path / "missing.sock") is None
    with pytest.raises(DeveloperError, match="Unsupported"):
        request_terminal_worker("shell", path=tmp_path / "missing.sock")
    with pytest.raises(DeveloperError, match="limit"):
        request_terminal_worker(
            "generate",
            prompt="x" * 800000,
            schema={"type": "object"},
            path=tmp_path / "missing.sock",
        )


def test_bridge_rejects_regular_file(short_socket_path: Path) -> None:
    path = short_socket_path
    path.write_text("not a socket", encoding="utf-8")
    with pytest.raises(DeveloperError, match="unsafe"):
        create_terminal_server(path, FakeClaude())
    assert path.read_text(encoding="utf-8") == "not a socket"
    assert request_terminal_worker("status", path=path) is None


def test_provider_status_prefers_verified_terminal_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "provider")
    response = {
        "version": PROTOCOL_VERSION,
        "ok": True,
        "result": {
            "provider": "claude",
            "installed": True,
            "subscription_authenticated": True,
            "authentication_state": "claude_oauth",
            "action": "raw email should never be forwarded",
        },
    }
    monkeypatch.setattr(
        "services.developer.providers.request_terminal_worker",
        lambda op, **kwargs: response,
    )
    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: (_ for _ in ()).throw(AssertionError("Direct Claude CLI must not run")),
    )
    result = provider.status("claude")
    assert result["subscription_authenticated"] is True
    assert result["execution_context"] == "terminal_worker"
    assert "raw email" not in str(result)


def test_provider_generation_uses_terminal_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "provider")
    calls: list[str] = []

    def fake_request(operation: str, **kwargs: object) -> dict[str, object]:
        calls.append(operation)
        return {
            "version": PROTOCOL_VERSION,
            "ok": True,
            "result": {"summary": "proposed frontend"},
        }

    monkeypatch.setattr("services.developer.providers.request_terminal_worker", fake_request)
    answer = provider.generate("claude", "sample prompt", {"type": "object"}, threading.Event())
    assert answer == {"summary": "proposed frontend"}
    assert calls == ["generate"]


def test_terminal_server_rejects_unknown_actions(short_socket_path: Path) -> None:
    path = short_socket_path
    server = create_terminal_server(path, FakeClaude())
    try:
        unknown = server.handle_command({"version": PROTOCOL_VERSION, "operation": "shell"})
        assert unknown["error"] == "unsupported_operation"
        invalid = server.handle_command(
            {
                "version": PROTOCOL_VERSION,
                "operation": "generate",
                "id": "invalid",
                "prompt": "x",
                "schema": {},
            }
        )
        assert invalid["error"] == "invalid_generation_request"
    finally:
        server.server_close()
        path.unlink(missing_ok=True)


def test_overlong_socket_path_is_rejected_without_weakening_limit(tmp_path: Path) -> None:
    # The condition that caused macOS pytest failures must remain disallowed.
    path = tmp_path / ("long-" + "x" * 101) / "claude.sock"
    assert len(os.fsencode(path)) > 99
    with pytest.raises(DeveloperError, match="socket path is too long"):
        create_terminal_server(path, FakeClaude())
    assert not path.exists()
