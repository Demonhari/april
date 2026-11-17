"""Offline tests for the single-process native desktop transport."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from apps.desktop.diagnostics import LiveDiagnostics
from apps.desktop.native_app import (
    DesktopHost,
    NativeBridge,
    _oauth_callback_body,
    _oauth_callback_failure,
    _safe_path,
    _verification_approval_run_id,
    _verification_run_failure_reason,
    _without_verify_scratch,
)
from services.april_runtime.client import RuntimeClient


@pytest.mark.parametrize("path", [
    "https://example.com", "//example.com", "relative", "/line\nbreak",
    "/" + "a" * 2200,
])
def test_native_transport_rejects_untrusted_destinations(path: str) -> None:
    with pytest.raises(ValueError, match="Invalid native"):
        _safe_path(path)


def test_verify_bridge_is_disabled_without_explicit_verify_profile() -> None:
    bridge = NativeBridge(object())  # type: ignore[arg-type]
    with patch.dict(os.environ, {}, clear=True):
        assert bridge.verification_open_screen() is None
        assert bridge.verification_run() == {"enabled": False}


@pytest.mark.parametrize(
    ("state", "reason", "expected"),
    [
        ("failed", "provider_unavailable", "provider_unavailable"),
        ("failed", "untrusted provider text", "provider_unavailable"),
        ("running", "provider_unavailable", "fix_run_timeout"),
    ],
)
def test_verify_run_failure_uses_fixed_reason_codes(
    state: object, reason: object, expected: str
) -> None:
    assert _verification_run_failure_reason(state, reason) == expected


def test_verify_scratch_cleanup_restores_projectless_disabled_preview() -> None:
    config: dict[str, object] = {
        "projects": [{"id": "verify-scratch", "repo_path": "/tmp/scratch"}],
        "workflows": [
            {
                "id": "fix-code",
                "enabled": True,
                "nodes": [
                    {"type": "dev.worktree_create", "config": {"project_id": "verify-scratch"}}
                ],
            }
        ],
    }
    restored = _without_verify_scratch(config)
    assert restored is not None
    assert restored["projects"] == []
    workflow = restored["workflows"][0]
    assert workflow["enabled"] is False
    assert workflow["nodes"][0]["config"] == {}
    assert config["projects"]
    assert config["workflows"][0]["enabled"] is True


def test_verify_auto_approval_selects_only_scratch_fix_code_run() -> None:
    assert _verification_approval_run_id(
        [
            {
                "run_id": "other",
                "project_id": "owner",
                "workflow_id": "fix-code",
                "state": "awaiting_approval",
            },
            {
                "run_id": "scratch",
                "project_id": "verify-scratch",
                "workflow_id": "fix-code",
                "state": "awaiting_approval",
            },
        ]
    ) == "scratch"
    assert _verification_approval_run_id(
        [
            {
                "run_id": "wrong",
                "project_id": "verify-scratch",
                "workflow_id": "other",
                "state": "awaiting_approval",
            }
        ]
    ) is None


def test_verify_reset_rejects_only_prior_pending_scratch_runs_first() -> None:
    bridge = NativeBridge(object())  # type: ignore[arg-type]
    calls: list[tuple[str, str]] = []

    def request(method: str, path: str, _body: object = None) -> dict[str, object]:
        calls.append((method, path))
        if method == "GET" and path == "/brain/runs":
            return {
                "ok": True,
                "data": {
                    "runs": [
                        {
                            "run_id": "scratch-pending",
                            "project_id": "verify-scratch",
                            "workflow_id": "fix-code",
                            "state": "needs_decision",
                        },
                        {
                            "run_id": "owner-run",
                            "project_id": "owner-project",
                            "workflow_id": "fix-code",
                            "state": "needs_decision",
                        },
                        {
                            "run_id": "scratch-finished",
                            "project_id": "verify-scratch",
                            "workflow_id": "fix-code",
                            "state": "rejected",
                        },
                    ]
                },
            }
        return {"ok": True, "data": {}}

    bridge.request = request  # type: ignore[method-assign]
    assert bridge._reset_verify_brain()
    assert calls == [
        ("GET", "/brain/runs"),
        ("POST", "/brain/runs/scratch-pending/reject"),
        ("POST", "/brain/reset"),
    ]


def test_verify_needs_decision_stops_polling_before_chat_stream_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    cache_root = tmp_path / "Library" / "Caches" / "APRIL-verify" / "worktrees"
    run_id = "run-needsdecision"
    worktree = cache_root / run_id
    worktree.mkdir(parents=True)
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    workflow = {
        "id": "fix-code",
        "nodes": [{"id": "worktree", "type": "dev.worktree_create", "config": {}}],
    }
    config: dict[str, object] = {"workflows": [workflow]}
    base = "a" * 40
    detail = {
        "state": "needs_decision",
        "branch": "april/verify-scratch",
        "worktree_path": str(worktree),
        "test_summary": {"passed": False},
        "steps": [
            {"node_type": "ai.ask_role", "state": "coding"} for _ in range(3)
        ],
    }
    bridge._host.stream_start = lambda *_args: {"ok": True, "id": "a" * 32}  # type: ignore[attr-defined]
    stream_calls: list[int] = []

    def stream_next(_stream_id: str) -> dict[str, object]:
        stream_calls.append(1)
        return {
            "events": [
                {
                    "event": "workflow_run",
                    "payload": {"run": {"run_id": run_id, "state": "needs_decision"}},
                }
            ],
            "done": False,
        }

    bridge._host.stream_next = stream_next  # type: ignore[attr-defined]

    def request(method: str, path: str, _body: object = None) -> dict[str, object]:
        if method == "GET" and path == "/brain":
            return {"ok": True, "data": {"config": config}}
        if method == "GET" and path == "/brain/runs":
            return {"ok": True, "data": {"runs": []}}
        if method == "GET" and path == f"/brain/runs/{run_id}":
            return {"ok": True, "data": detail}
        return {"ok": True, "data": {}}

    bridge.request = request  # type: ignore[method-assign]
    with patch("apps.desktop.native_app.subprocess.run") as git_run:
        git_run.return_value = SimpleNamespace(returncode=0, stdout=base + "\n")
        result = bridge._verify_scratch_fix_code(verify_home)
    assert result["state"] == "needs_decision"
    assert result["worktree_under_cache"] is True
    assert stream_calls == [1]
    assert _verification_approval_run_id(
        [
            {
                "run_id": "wrong",
                "project_id": "verify-scratch",
                "workflow_id": "fix-code",
                "state": "running",
            }
        ]
    ) is None


def test_verify_javascript_diagnostics_are_verify_only_and_redact_source_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    log_path = tmp_path / "Library" / "Logs" / "APRIL-verify" / "live.log"
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    monkeypatch.setenv("APRIL_LOG_PATH", str(log_path))
    assert bridge.verification_js_error(
        {
            "message": "render failed",
            "source": "/private/user/path/assistant.js",
            "line": 31,
            "column": 7,
            "stack": [
                "at render (file:///private/user/path/assistant.js:31:7)",
                "at boot (file:///private/user/path/panels.js:50:3)",
            ],
        }
    )
    row = json.loads(log_path.read_text(encoding="utf-8"))
    assert row["event"] == "verify.javascript"
    assert row["source"] == "assistant.js"
    assert row["stack"] == ["assistant.js:31:7", "panels.js:50:3"]
    assert "/private/user/path" not in log_path.read_text(encoding="utf-8")

    owner_log = tmp_path / "owner-live.log"
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    monkeypatch.setenv("APRIL_LOG_PATH", str(owner_log))
    assert not bridge.verification_js_error({"message": "owner-only error"})
    assert not owner_log.exists()


def test_verify_screen_readiness_is_fixed_and_owner_profile_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    assert not bridge.verification_screen_ready("brain.workflows", 0)
    assert bridge.verification_screen_ready("brain.workflows", 5)
    result = json.loads(
        (verify_home / "data" / "verify-live" / "screens" / "brain-workflows.json").read_text()
    )
    assert result == {"screen": "brain.workflows", "count": 5, "ready": True}
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    assert not bridge.verification_screen_ready("brain.workflows", 5)


def test_verify_run_card_selects_only_the_recorded_scratch_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    report = verify_home / "data" / "verify-live" / "core.json"
    report.parent.mkdir(parents=True)
    run_id = "a" * 32
    report.write_text(json.dumps({"fix_code_run_id": run_id}), encoding="utf-8")
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    requests: list[str] = []

    def request(method: str, path: str, _body: object = None) -> dict[str, object]:
        requests.append(path)
        assert method == "GET"
        return {
            "ok": True,
            "data": {
                "run_id": run_id,
                "project_id": "verify-scratch",
                "state": "needs_decision",
            },
        }

    bridge.request = request  # type: ignore[method-assign]
    assert bridge.verification_run_card() == {
        "ok": True,
        "run": {
            "run_id": run_id,
            "project_id": "verify-scratch",
            "state": "needs_decision",
        },
    }
    assert requests == [f"/brain/runs/{run_id}"]
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    assert bridge.verification_run_card() == {"ok": False}
    assert requests == [f"/brain/runs/{run_id}"]


def test_verify_ui_fixture_creation_is_isolated_to_verify_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    monkeypatch.setenv("APRIL_PROFILE", "owner")
    assert bridge.verification_prepare_ui() == {"ok": False}
    assert not (verify_home / "verify-ui").exists()
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    assert bridge.verification_open_screen() is None
    monkeypatch.setenv("APRIL_VERIFY_OPEN_SCREEN", "brain.setup")
    assert bridge.verification_open_screen() == "brain.setup"
    prepared = bridge.verification_prepare_ui()
    assert prepared["ok"] is True
    assert isinstance(prepared.get("repo_path"), str)
    assert Path(str(prepared["repo_path"])).is_dir()


def test_verify_bootstrap_copies_only_owner_model_choices_and_calls_ui_verify_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: tmp_path))
    owner_brain = (
        tmp_path
        / "Library"
        / "Application Support"
        / "APRIL"
        / "personal-preview"
        / "data"
        / "brain.json"
    )
    owner_brain.parent.mkdir(parents=True)
    owner_brain.write_text(
        json.dumps(
            {
                "roles": {
                    "everyday": {"provider": "openai_chatgpt_plan", "model": "fast-model"},
                    "deep_thinker": {"provider": "openai_chatgpt_plan", "model": "deep-model"},
                    "secret": "must-not-copy",
                },
                "credential": "must-not-copy",
            }
        )
    )
    owner_brain.chmod(0o600)
    verify_home = tmp_path / "Library" / "Application Support" / "APRIL-verify"
    bridge = NativeBridge(SimpleNamespace(settings=SimpleNamespace(home=verify_home)))  # type: ignore[arg-type]
    monkeypatch.setenv("APRIL_PROFILE", "verify")
    calls: list[tuple[str, str, object]] = []
    config = {
        "roles": {
            "everyday": {"provider": "openai_chatgpt_plan", "model": None},
            "deep_thinker": {"provider": "openai_chatgpt_plan", "model": None},
        }
    }

    def request(method: str, path: str, body: object = None, **_kwargs: object) -> dict[str, object]:
        calls.append((method, path, body))
        return {
            "ok": True,
            "data": {"config": config} if method == "GET" else {},
        }

    bridge.request = request  # type: ignore[method-assign]
    assert bridge._verify_connections(config) == {
        "openai_chatgpt_plan": "connected",
        "codex_cli": "connected",
        "claude_code_cli": "connected",
    }
    saved = next(body for method, path, body in calls if method == "PUT" and path == "/brain")
    assert saved == config
    assert config["roles"]["everyday"]["model"] == "fast-model"
    assert config["roles"]["deep_thinker"]["model"] == "deep-model"
    assert [path for method, path, _body in calls if method == "POST"] == [
        "/connections/openai_chatgpt_plan/verify",
        "/connections/codex_cli/verify",
        "/connections/claude_code_cli/verify",
    ]
    assert all("credential" not in str(body) for _method, _path, body in calls)


def test_long_oauth_callback_path_reaches_core_but_other_path_stays_limited() -> None:
    host = object.__new__(DesktopHost)
    seen: list[str] = []

    async def fake_request(
        method: str, path: str, _body: object, _raw_type: object
    ) -> dict[str, object]:
        assert method == "GET"
        seen.append(path)
        return {"ok": True, "status": 200, "data": {}, "error": None}

    host._request = fake_request  # type: ignore[method-assign]
    host._submit = lambda coroutine: asyncio.run(coroutine)
    callback = "/auth/callback?code=" + "c" * 2980
    assert len(callback) >= 3000
    assert host.request("GET", callback)["ok"]
    assert seen == [callback]

    rejected = host.request("GET", "/other?value=" + "x" * 3000)
    assert rejected["error"]["code"] == "invalid_path"
    assert seen == [callback]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("invalid_path", "callback_path_rejected"),
        ("native_unavailable", "native_unavailable"),
        ("native_error", "native_error"),
    ],
)
def test_native_oauth_failure_without_reason_gets_safe_reason(
    code: str, expected: str, tmp_path: Path
) -> None:
    log = LiveDiagnostics(tmp_path / "live.log", echo=False)
    outcome = {
        "ok": False,
        "error": {"code": code, "message": "fixed failure"},
    }
    with patch("apps.desktop.native_app.event", side_effect=log.emit):
        reason, error_type = _oauth_callback_failure(outcome)
    row = json.loads((tmp_path / "live.log").read_text(encoding="utf-8"))
    assert reason == expected
    assert error_type is None
    assert row["reason"] == expected
    assert f"reason: {expected}".encode() in _oauth_callback_body(False, reason)


def test_native_host_uses_embedded_apps_and_no_listening_ports() -> None:
    runtime = FastAPI()
    core = FastAPI()
    core.state.container = object()
    seen: list[str] = []
    callback_query_lengths: list[int] = []

    @core.get("/probe")
    async def probe(request: Request) -> dict[str, str | None]:
        seen.append("core")
        return {"auth": request.headers.get("authorization")}

    @core.get("/auth/callback")
    async def oauth_callback(request: Request) -> dict[str, str]:
        callback_query_lengths.append(len(request.url.query))
        return {"reached": "core"}

    @core.get("/capabilities")
    async def features() -> dict[str, object]:
        return {"features": {"events": True, "work": True}, "capabilities": []}

    @core.post("/chat/stream")
    async def chat_stream() -> StreamingResponse:
        async def events():
            yield ('event: token\ndata: {"request_id":"local","event":"token",'
                   '"payload":{"text":"Hello"}}\n\n')
            yield ('event: done\ndata: {"request_id":"local","event":"done",'
                   '"payload":{}}\n\n')
        return StreamingResponse(events(), media_type="text/event-stream")

    config = SimpleNamespace(
        runtime=SimpleNamespace(backend="hosted", request_timeout_seconds=5),
        api=SimpleNamespace(token="secret-on-python-side", port=18765),
    )
    with (
        patch("apps.desktop.native_app.get_settings", return_value=config),
        patch("apps.desktop.native_app.audit_startup_decision",
              return_value=SimpleNamespace(accepted=True)),
        patch("apps.desktop.native_app.create_runtime_app", return_value=runtime),
        patch("apps.desktop.native_app.create_application", return_value=core),
    ):
        host = DesktopHost()
        host.start()
        try:
            bridge = NativeBridge(host)
            assert not hasattr(bridge, "get_token")
            with patch("apps.desktop.native_app.webbrowser.open", return_value=True) as browser:
                assert bridge.open_external("https://example.com/oauth")
                assert not bridge.open_external("http://localhost:8765/")
                assert not bridge.open_external("javascript:alert(1)")
                browser.assert_called_once_with("https://example.com/oauth", new=2)
            assert bridge.request("GET", "/probe")["data"]["auth"] == (
                "Bearer secret-on-python-side"
            )
            long_callback = "/auth/callback?code=" + "c" * 3000
            result = bridge.request("GET", long_callback)
            assert result["ok"] is True
            assert result["data"]["reached"] == "core"
            assert callback_query_lengths == [len("code=" + "c" * 3000)]
            assert bridge.request("GET", "/capabilities")["data"]["features"]["events"] is False
            assert bridge.request("GET", "//evil")["status"] == 400
            stream = bridge.stream_start("/chat/stream", {"message": "Hi"})
            assert stream["ok"]
            received = []
            for _ in range(20):
                packet = bridge.stream_next(stream["id"])
                received.extend(packet["events"])
                if packet["done"]:
                    break
            assert [row["event"] for row in received] == ["token", "done"]
            assert seen == ["core"]
            assert host._oauth_server is None
        finally:
            host.stop()


@pytest.mark.asyncio
async def test_runtime_client_uses_in_process_httpx_transport() -> None:
    runtime = FastAPI()

    @runtime.get("/runtime/health")
    async def health(request: Request) -> dict[str, str]:
        return {
            "status": "ok", "backend": "hosted",
            "auth": request.headers.get("authorization", ""),
        }

    client = RuntimeClient(
        "http://runtime.internal", token="opaque-python-token",
        transport=httpx.ASGITransport(app=runtime),
    )
    result = await client.health()
    assert result["status"] == "ok"
    assert result["backend"] == "hosted"
    assert result["auth"] == "Bearer opaque-python-token"
