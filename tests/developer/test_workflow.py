"""Offline developer-mode acceptance: no paid services or code execution."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from services.api.routes.developer import _require_local
from services.developer.common import DeveloperError
from services.developer.process import Outcome
from services.developer.providers import (
    Providers,
    classify_claude_auth_status,
    classify_claude_text_status,
    cli_environment,
    parse_claude,
    parse_codex,
)
from services.developer.workflow import (
    Workflow,
    git_snapshot,
    public_task,
    validate_files,
)


class FakeProviders:
    def __init__(self, *, invalid_backend: bool = False) -> None:
        self.calls: list[str] = []
        self.invalid_backend = invalid_backend

    def generate(
        self,
        provider: str,
        prompt: str,
        schema: dict[str, object],
        cancelled: threading.Event,
    ) -> dict[str, object]:
        self.calls.append(provider)
        if cancelled.is_set():
            raise DeveloperError("Task cancelled.")
        if "plan" in schema["required"]:
            return {
                "plan": "Demo website",
                "api_contract": "GET /api/hello -> JSON",
                "frontend_task": "Build frontend",
                "backend_task": "Build backend",
            }
        if "files" in schema["required"]:
            if provider == "codex":
                return {
                    "summary": "Backend proposal",
                    "files": [
                        {
                            "path": "secrets/outside.py"
                            if self.invalid_backend
                            else "backend/app.py",
                            "content": "def hello():\n    return {'hello': 'world'}\n",
                        }
                    ],
                }
            return {
                "summary": "Frontend proposal",
                "files": [
                    {
                        "path": "frontend/index.html",
                        "content": "<html><body>Hello</body></html>\n",
                    }
                ],
            }
        return {
            "review": "Review endpoints against the contract.",
            "test_instructions": "Run backend and browser integration tests.",
        }


def create_repo(root: Path) -> Path:
    repo = root / "sample"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "README.md").write_text("# Harmless demo\n")
    (repo / "frontend").mkdir()
    (repo / "frontend/index.html").write_text("<h1>Existing page</h1>\n")
    subprocess.run(["git", "-C", str(repo), "add", "README.md", "frontend/index.html"], check=True)
    return repo


def test_request_requires_exact_owner_approval(tmp_path: Path) -> None:
    repo = create_repo(tmp_path)
    providers = FakeProviders()
    workflow = Workflow(tmp_path / "state", providers=providers)
    try:
        task = workflow.request(str(repo), "Build the sample website with an API")
        assert task["state"] == "pending_approval"
        assert not providers.calls
        assert "files" not in task["payload"]["source"]
        assert task["payload"]["source"]["manifest"]
        with pytest.raises(DeveloperError):
            workflow.approve(task["id"], "incorrect")
        assert not providers.calls
    finally:
        workflow.close()


def test_review_proposal_does_not_touch_original_repo(tmp_path: Path) -> None:
    repo = create_repo(tmp_path)
    providers = FakeProviders()
    workflow = Workflow(tmp_path / "state", providers=providers)
    try:
        task = workflow.request(str(repo), "Create a complete demo website with API")
        workflow.approve(task["id"], task["digest"])
        assert workflow.worker is not None
        workflow.worker.join(timeout=15)
        assert not workflow.worker.is_alive()
        report = workflow.store.get(task["id"])
        assert report["state"] == "review", report["error"]
        assert providers.calls == ["claude", "codex", "claude", "claude"]
        assert report["result"]["provider_calls"] == 4
        assert report["result"]["tests"] == "not_run"
        assert report["result"]["original_repository_modified"] is False
        assert (repo / "frontend/index.html").read_text() == "<h1>Existing page</h1>\n"
        assert not (repo / "backend").exists()
        artifact = Path(report["result"]["artifact_directory"])
        assert (artifact / "preview/backend/app.py").is_file()
        assert (artifact / "changes.patch").is_file()
        assert public_task(report)["payload"]["source"]["manifest"]
    finally:
        workflow.close()


def test_provider_cannot_write_outside_its_owned_directory(tmp_path: Path) -> None:
    repo = create_repo(tmp_path)
    workflow = Workflow(tmp_path / "state", providers=FakeProviders(invalid_backend=True))
    try:
        task = workflow.request(str(repo), "Build harmless demo backend and frontend")
        workflow.approve(task["id"], task["digest"])
        assert workflow.worker is not None
        workflow.worker.join(timeout=15)
        assert workflow.store.get(task["id"])["state"] == "failed"
        assert not (repo / "secrets").exists()
    finally:
        workflow.close()


def test_generated_files_are_path_bounded() -> None:
    value = {
        "summary": "bad",
        "files": [{"path": "frontend/../../secrets.py", "content": "print(1)"}],
    }
    with pytest.raises(DeveloperError):
        validate_files(value, "frontend")


def test_cancel_before_approval_makes_no_calls(tmp_path: Path) -> None:
    repo = create_repo(tmp_path)
    providers = FakeProviders()
    workflow = Workflow(tmp_path / "state", providers=providers)
    try:
        task = workflow.request(str(repo), "Create a harmless example website")
        workflow.cancel(task["id"])
        assert workflow.store.get(task["id"])["state"] == "cancelled"
        assert not providers.calls
    finally:
        workflow.close()


def test_untrusted_filenames_omitted_from_approved_snapshot(tmp_path: Path) -> None:
    repo = create_repo(tmp_path)
    (repo / ".env").write_text("OPENAI_API_KEY=NEVER_SHARE")
    subprocess.run(["git", "-C", str(repo), "add", "-f", ".env"], check=True)
    snapshot = git_snapshot(str(repo))
    assert ".env" not in snapshot["files"]
    assert snapshot["omitted"] > 0


def test_auth_parsers_are_fail_closed(tmp_path: Path) -> None:
    assert parse_claude(json.dumps({"is_error": False, "structured_output": {"ok": True}})) == {
        "ok": True
    }
    (tmp_path / "response.json").write_text('{"ok": true}')
    assert parse_codex(tmp_path / "response.json") == {"ok": True}
    with pytest.raises(DeveloperError):
        parse_claude('{"is_error":true}')
    with pytest.raises(DeveloperError):
        parse_codex(tmp_path / "not-found.json")


def test_external_api_key_environment_is_not_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unwanted")
    monkeypatch.setenv("OPENAI_API_KEY", "unwanted")
    monkeypatch.setenv("X_API_KEY", "unwanted")
    env = cli_environment()
    assert not any(name.endswith("_API_KEY") for name in env)
    assert "OPENAI_API_KEY" not in env
    assert "ANTHROPIC_API_KEY" not in env


def test_second_process_cannot_take_local_developer_lock(tmp_path: Path) -> None:
    flow = Workflow(tmp_path / "state", providers=FakeProviders())
    try:
        with pytest.raises(DeveloperError, match="already running"):
            Workflow(tmp_path / "state", providers=FakeProviders())
    finally:
        flow.close()


def test_local_only_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = SimpleNamespace(
        environment="development",
        api=SimpleNamespace(host="127.0.0.1", cors_enabled=False),
    )
    active = SimpleNamespace(settings=settings)
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/developer/status",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8765")],
        "server": ("127.0.0.1", 8765),
        "client": ("127.0.0.1", 12345),
    }
    request = Request(scope)
    monkeypatch.delenv("APRIL_DEVELOPER_ENABLED", raising=False)
    monkeypatch.delenv("APRIL_CLOUD_CONFIG", raising=False)
    with pytest.raises(HTTPException):
        _require_local(request, active)
    monkeypatch.setenv("APRIL_DEVELOPER_ENABLED", "1")
    _require_local(request, active)
    scope["client"] = ("203.0.113.10", 12345)
    with pytest.raises(HTTPException):
        _require_local(Request(scope), active)
    scope["client"] = ("127.0.0.1", 12345)
    monkeypatch.setenv("APRIL_CLOUD_CONFIG", "/private/cloud.yaml")
    with pytest.raises(HTTPException):
        _require_local(Request(scope), active)


@pytest.mark.parametrize(
    ("method", "expected_authenticated", "expected_state"),
    [
        ("claude.ai", True, "claude_oauth"),
        ("oauth_token", True, "claude_oauth"),
        ("api_key", False, "non_subscription_auth"),
        ("api_key_helper", False, "non_subscription_auth"),
        ("third_party", False, "non_subscription_auth"),
        ("none", False, "not_signed_in"),
        ("unexpected", False, "unsupported_auth_method"),
    ],
)
def test_claude_auth_method_classification(
    method: str,
    expected_authenticated: bool,
    expected_state: str,
) -> None:
    raw = json.dumps(
        {
            "loggedIn": True,
            "authMethod": method,
            "email": "should-not-be-exposed@example.invalid",
        }
    )
    assert classify_claude_auth_status(raw, 0) == (expected_authenticated, expected_state)


def test_claude_auth_status_requires_login_and_valid_json() -> None:
    assert classify_claude_auth_status(
        json.dumps({"loggedIn": False, "authMethod": "claude.ai"}), 1
    ) == (False, "not_signed_in")
    assert classify_claude_auth_status("invalid-json", 0) == (False, "status_unavailable")
    assert classify_claude_auth_status("[]", 0) == (False, "status_unavailable")


def test_claude_subscription_check_uses_documented_status_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")
    observed: list[list[str]] = []

    def fake_process(
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: int,
        output_limit: int,
    ) -> Outcome:
        observed.append(argv)
        return Outcome(
            0,
            json.dumps(
                {
                    "loggedIn": True,
                    "authMethod": "oauth_token",
                    "email": "private@example.invalid",
                }
            ),
            "",
        )

    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )
    monkeypatch.setattr("services.developer.providers.run_process", fake_process)
    status = provider.status("claude")
    assert observed == [["/usr/local/bin/claude", "auth", "status"]]
    assert status["installed"] is True
    assert status["subscription_authenticated"] is True
    assert status["authentication_state"] == "claude_oauth"
    assert "private@example.invalid" not in json.dumps(status)


def test_worktree_reviewer_has_bounded_turns_for_read_only_review_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")
    invocations: list[list[str]] = []
    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda _name, _env: "/usr/local/bin/claude",
    )

    def fake_process(argv: list[str], **_kwargs: object) -> Outcome:
        invocations.append(argv)
        if argv[1:] == ["auth", "status"]:
            return Outcome(0, '{"loggedIn":true,"authMethod":"oauth_token"}', "")
        return Outcome(
            0,
            json.dumps({"structured_output": {"answer": "review complete"}}),
            "",
        )

    monkeypatch.setattr("services.developer.providers.run_process", fake_process)
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    result = provider.generate(
        "claude",
        "review prompt",
        schema,
        threading.Event(),
        allow_bridge=False,
        cwd=tmp_path,
        mode="read_only",
    )
    invocation = invocations[-1]
    assert result["answer"] == "review complete"
    assert invocation[invocation.index("--permission-mode") + 1] == "plan"
    assert invocation[invocation.index("--tools") + 1] == "Read,Glob,Grep"
    assert invocation[invocation.index("--max-turns") + 1] == "4"


def test_claude_auth_command_error_is_not_mistaken_for_missing_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")
    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )
    monkeypatch.setattr(
        "services.developer.providers.run_process",
        lambda *args, **kwargs: Outcome(2, "unknown option --json", ""),
    )
    status = provider.status("claude")
    assert status["installed"] is True
    assert status["subscription_authenticated"] is False
    assert status["authentication_state"] == "status_unavailable"


@pytest.mark.parametrize(
    ("method", "verified", "reason"),
    [
        ("Claude Pro account", True, "claude_subscription_text"),
        ("Claude Max account", True, "claude_subscription_text"),
        ("Claude Team account", True, "claude_subscription_text"),
        ("Claude Enterprise account", True, "claude_subscription_text"),
        ("API key", False, "non_subscription_auth"),
        ("Anthropic Console account", False, "non_subscription_auth"),
        ("Claude Free account", False, "unsupported_login_method"),
    ],
)
def test_explicit_claude_text_login(
    method: str,
    verified: bool,
    reason: str,
) -> None:
    output = (
        f"Login method: {method}\\n"
        "Organization: private@example.invalid's Organization\\n"
        "Email: private@example.invalid\\n"
    ).replace("\\n", "\n")
    assert classify_claude_text_status(output, 0) == (verified, reason)
    assert classify_claude_text_status(output, 1) == (False, "text_status_failed")


def test_claude_text_login_rejects_ambiguous_status() -> None:
    assert classify_claude_text_status("Email: private@example.invalid", 0) == (
        False,
        "text_status_unrecognised",
    )
    assert classify_claude_text_status(
        "Login method: Claude Pro account\nLogin method: API key", 0
    ) == (False, "text_status_unrecognised")


def test_claude_pro_fallback_when_json_schema_is_unrecognised(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")
    invocations: list[list[str]] = []

    def probe(argv: list[str], **kwargs: object) -> Outcome:
        invocations.append(argv)
        if argv[-1] == "--text":
            return Outcome(
                0,
                (
                    "Login method: Claude Pro account\n"
                    "Organization: private@example.invalid\n"
                    "Email: private@example.invalid\n"
                ),
                "",
            )
        return Outcome(0, '{"loggedIn":true,"authMethod":"new_schema"}', "")

    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )
    monkeypatch.setattr("services.developer.providers.run_process", probe)
    status = provider.status("claude")
    assert invocations == [
        ["/usr/local/bin/claude", "auth", "status"],
        ["/usr/local/bin/claude", "auth", "status", "--text"],
    ]
    assert status["subscription_authenticated"] is True
    assert status["authentication_state"] == "claude_subscription_text"
    assert "private@example.invalid" not in json.dumps(status)


def test_api_key_json_status_blocks_pro_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")
    calls: list[list[str]] = []

    def probe(argv: list[str], **kwargs: object) -> Outcome:
        calls.append(argv)
        return Outcome(0, '{"loggedIn":true,"authMethod":"api_key"}', "")

    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )
    monkeypatch.setattr("services.developer.providers.run_process", probe)
    status = provider.status("claude")
    assert status["subscription_authenticated"] is False
    assert status["authentication_state"] == "non_subscription_auth"
    assert calls == [["/usr/local/bin/claude", "auth", "status"]]


def test_pro_fallback_when_json_probe_exits_with_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "cli")

    def probe(argv: list[str], **kwargs: object) -> Outcome:
        if argv[-1] != "--text":
            raise DeveloperError("JSON probe failed")
        return Outcome(0, "Login method: Claude Pro account\n", "")

    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )
    monkeypatch.setattr("services.developer.providers.run_process", probe)
    assert provider.status("claude")["subscription_authenticated"] is True


def test_trusted_claude_config_folder_accepts_only_owner_home(
    tmp_path: Path,
) -> None:
    from services.developer.providers import validated_claude_config_directory

    home = tmp_path / "owner"
    home.mkdir()
    folder = home / "claude-profile"
    folder.mkdir()
    assert validated_claude_config_directory(str(folder), home) == str(folder)
    assert validated_claude_config_directory("/tmp", home) is None
    assert validated_claude_config_directory(str(home), home) is None
    assert validated_claude_config_directory("relative", home) is None
    assert validated_claude_config_directory(str(home / ".."), home) is None
    link = home / "link"
    link.symlink_to(folder, target_is_directory=True)
    assert validated_claude_config_directory(str(link), home) is None


def test_claude_status_details_never_reveal_email(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Providers(tmp_path / "provider")
    monkeypatch.setattr(
        "services.developer.providers.command_path",
        lambda name, env: "/usr/local/bin/claude",
    )

    def probe(argv: list[str], **kwargs: object) -> Outcome:
        if "--text" in argv:
            return Outcome(1, "Login method: none\\nEmail: hidden@example.invalid\\n", "")
        return Outcome(
            1, '{"loggedIn":false,"authMethod":"none","email":"hidden@example.invalid"}', ""
        )

    monkeypatch.setattr("services.developer.providers.run_process", probe)
    result = provider.status("claude")
    assert result["installed"] is True
    assert result["subscription_authenticated"] is False
    assert result["probe_states"]["json_status"] == "not_signed_in"
    assert result["probe_states"]["text_status"] == "text_status_failed"
    assert "hidden@example.invalid" not in json.dumps(result)
