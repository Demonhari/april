"""Hosted-only TRI-TRIAG tests with mock providers; no live account charges."""

from __future__ import annotations

import json
import stat
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from services.tri_triag.chatgpt_signin import (
    ChatGPTAccount,
    ChatGPTConnectionError,
)
from services.tri_triag.hosted_providers import (
    HostedInferenceError,
    HostedProviders,
    InferenceResult,
)
from services.tri_triag.hosted_server import HostedSettings, create_hosted_application
from services.tri_triag.hosted_tasks import HostedTaskStore
from services.tri_triag.policy import ConnectionLane, Provider, Role, WorkKind


@pytest.mark.asyncio
async def test_chatgpt_pkce_scope_identity_and_private_credentials(tmp_path: Path) -> None:
    captured = []

    def exchange(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.url.path == "/api/accounts/oauth/token"
        assert b"code_verifier=" in request.content
        assert b"dynamic_agent_client" not in request.content
        return httpx.Response(
            200,
            json={
                "token_type": "Bearer",
                "scope": (
                    "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
                ),
                "id_token": "signed-test-id",
                "access_token": "access-test",
                "refresh_token": "refresh-test",
                "expires_in": 3600,
            },
        )

    async def validate(_token: str, audience: str, nonce: str | None):
        assert audience == "oaiapp_testclient"
        return {"sub": "subscriber-1", "email": "unit@example.test", "nonce": nonce}

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        account = ChatGPTAccount(tmp_path / "oauth", http=client, id_token_validator=validate)
        url = account.begin(port=8792)
        params = parse_qs(urlsplit(url).query)
        assert params["client_id"] == ["dynamic_agent_client"]
        assert params["code_challenge_method"] == ["S256"]
        assert params["scope"][0].find("chatgpt.tokens.use.direct") >= 0
        state = params["state"][0]
        result = await account.finish(
            state=state, code="sample-code", returned_client_id="oaiapp_testclient"
        )
        assert result["plan_usage_enabled"] is True
        assert result["access_token_valid"] is True
        assert await account.access_token() == "access-test"
        assert len(captured) == 1
        assert stat.S_IMODE(account.identity_path.stat().st_mode) == 0o600
        assert not (json.dumps(result)).find("access-test") >= 0


@pytest.mark.asyncio
async def test_chatgpt_login_rejects_bad_state_and_missing_scope(tmp_path: Path) -> None:
    async def validate(_token: str, _client_id: str, nonce: str | None):
        return {"sub": "subscriber-1", "nonce": nonce}

    def exchange(_request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "id_token": "signed",
                "token_type": "Bearer",
                "access_token": "test",
                "scope": "openid profile email",
                "expires_in": 3600,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        account = ChatGPTAccount(tmp_path, http=client, id_token_validator=validate)
        account.begin(port=8792)
        with pytest.raises(ChatGPTConnectionError, match="state"):
            await account.finish(state="attacker", code="x", returned_client_id="oaiapp_ok")
        assert account.read() is None
        url = account.begin(port=8792)
        state = parse_qs(urlsplit(url).query)["state"][0]
        with pytest.raises(ChatGPTConnectionError, match="consent"):
            await account.finish(state=state, code="x", returned_client_id="oaiapp_ok")
        assert account.read() is None


@pytest.mark.asyncio
async def test_chatgpt_model_selection_and_completed_stream(tmp_path: Path) -> None:
    async def validate(_token: str, _client_id: str, nonce: str | None):
        return {"sub": "subscriber-1", "nonce": nonce}

    async def signed_in(account: ChatGPTAccount):
        url = account.begin(port=8792)
        await account.finish(
            state=parse_qs(urlsplit(url).query)["state"][0],
            code="x",
            returned_client_id="oaiapp_ok",
        )

    def handler(request: httpx.Request):
        if request.url.host == "auth.openai.com":
            return httpx.Response(
                200,
                json={
                    "id_token": "signed",
                    "token_type": "Bearer",
                    "access_token": "access",
                    "refresh_token": "refresh",
                    "scope": (
                        "openid profile email offline_access resource.invoke "
                        "chatgpt.tokens.use.direct"
                    ),
                    "expires_in": 3600,
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": "test-model", "display_name": "Test", "visibility": "list"},
                        {"slug": "hidden-model", "visibility": "internal"},
                    ]
                },
            )
        assert request.url.path == "/v1/responses"
        request_body = json.loads(request.content)
        assert request_body["store"] is False
        assert request_body["stream"] is True
        assert request_body["model"] == "test-model"
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text=(
                'data: {"type":"response.output_text.delta","delta":"Hello"}\n\n'
                'data: {"type":"response.output_text.delta","delta":" April"}\n\n'
                'data: {"type":"response.completed","response":{"usage":{"total_tokens":9}}}\n\n'
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        account = ChatGPTAccount(tmp_path, http=client, id_token_validator=validate)
        await signed_in(account)
        providers = HostedProviders(
            account=account, http=client, env={"APRIL_CHATGPT_MODEL": "test-model"}
        )
        assert await providers.chatgpt_models() == [{"slug": "test-model", "display_name": "Test"}]
        response = await providers.generate(
            role=Role.BACKEND, system="Backend guidance", prompt="Implement API"
        )
        assert response.content == "Hello April"
        assert response.lane is ConnectionLane.OPENAI_CHATGPT_PLAN
        assert response.usage == {"total_tokens": 9}


@pytest.mark.asyncio
async def test_chatgpt_interrupted_sse_is_not_success(tmp_path: Path) -> None:
    class Account:
        def status(self):
            return {"plan_usage_enabled": True}

        async def access_token(self):
            return "access"

    def handler(request: httpx.Request):
        if request.method == "GET":
            return httpx.Response(200, json={"models": [{"slug": "model", "visibility": "list"}]})
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text='data: {"type":"response.output_text.delta","delta":"partial"}\n\n',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = HostedProviders(
            account=Account(), http=client, env={"APRIL_CHATGPT_MODEL": "model"}
        )
        with pytest.raises(HostedInferenceError, match=r"without response\.completed"):
            await providers.generate(role=Role.BACKEND, system="Test", prompt="Test")


@pytest.mark.asyncio
async def test_claude_paid_api_is_explicit_and_returns_usage() -> None:
    class Account:
        def status(self):
            return {"plan_usage_enabled": False}

    def handler(request: httpx.Request):
        assert request.url.host == "api.anthropic.com"
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Claude plan"}],
                "usage": {"input_tokens": 20, "output_tokens": 10},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = HostedProviders(
            account=Account(),
            http=client,
            env={"ANTHROPIC_API_KEY": "paid", "APRIL_CLAUDE_MODEL": "configured"},
        )
        with pytest.raises(HostedInferenceError, match="No approved"):
            await providers.generate(role=Role.BRAIN, system="Brain", prompt="Task")
        providers.env["APRIL_ALLOW_PAID_AI"] = "1"
        result = await providers.generate(role=Role.BRAIN, system="Brain", prompt="Task")
        assert result.content == "Claude plan"
        assert result.provider == Provider.CLAUDE
        assert result.usage["input_tokens"] == 20


@pytest.mark.asyncio
async def test_free_pool_checks_actual_routing_label() -> None:
    class Account:
        def status(self):
            return {"plan_usage_enabled": False}

    def handler(request: httpx.Request):
        return httpx.Response(
            200,
            headers={"x-routed-via": "paid-provider/model"},
            json={"choices": [{"message": {"content": "answer"}}]},
        )

    env = {
        "APRIL_FREE_POOL_CONFIRMED": "1",
        "APRIL_FREE_LLM_URL": "http://127.0.0.1:3001/v1",
        "APRIL_FREE_LLM_KEY": "free-key",
        "APRIL_FREE_MODEL": "auto:april-free",
        "APRIL_FREE_ALLOWED_ROUTES": "free-provider/model",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = HostedProviders(account=Account(), http=client, env=env)
        with pytest.raises(HostedInferenceError, match="unapproved"):
            await providers.free_helper("Summarize")
        env["APRIL_FREE_ALLOWED_ROUTES"] = "paid-provider/model"
        providers.env.update(env)
        result = await providers.free_helper("Summarize")
        assert result.routed_via == "paid-provider/model"
    # This test checks route-identity enforcement, not actual billing eligibility.


@pytest.mark.asyncio
async def test_personal_cli_lanes_are_used_only_for_development(tmp_path: Path) -> None:
    class Account:
        def status(self):
            return {"plan_usage_enabled": False}

    class FakeCLI:
        def status(self, name: str):
            return {"subscription_authenticated": True, "provider": name}

        def generate(self, name: str, prompt: str, schema: dict, cancelled: threading.Event):
            assert "instruction" in prompt
            assert name in {"claude", "codex"}
            return {"answer": name + " result"}

    providers = HostedProviders(
        account=Account(), env={"APRIL_PERSONAL_CLI_ENABLED": "1"}, cli=FakeCLI()
    )
    result = await providers.generate(
        role=Role.BRAIN, system="instruction", prompt="Test", developer=True
    )
    assert result.lane is ConnectionLane.CLAUDE_CODE_CLI
    result = await providers.generate(
        role=Role.BACKEND, system="instruction", prompt="Test", developer=True
    )
    assert result.lane is ConnectionLane.CODEX_CLI
    with pytest.raises(HostedInferenceError, match="No approved"):
        await providers.generate(role=Role.BRAIN, system="instruction", prompt="Test")


def test_task_store_recovers_running_without_replay(tmp_path: Path) -> None:
    store = HostedTaskStore(tmp_path / "tasks.db")
    record = store.create(
        kind=WorkKind.BACKEND,
        brief="Build an API",
        developer=False,
        ask_second=False,
        free_helper=False,
    )
    store.update(record["id"], state="running")
    new_store = HostedTaskStore(tmp_path / "tasks.db")
    assert new_store.get(record["id"])["state"] == "interrupted"
    new_store.resume(record["id"])
    assert new_store.get(record["id"])["state"] == "queued"


def test_hosted_api_owner_auth_and_mock_run(tmp_path: Path) -> None:
    class Account:
        def status(self):
            return {"connected": False, "plan_usage_enabled": False}

    class FakeProviders:
        async def generate(
            self, *, role, system, prompt, developer=False, opinion_provider=Provider.OPENAI
        ):
            actual = (
                Provider.OPENAI
                if role is Role.BACKEND
                or (role is Role.SECOND_OPINION and opinion_provider is Provider.OPENAI)
                else Provider.CLAUDE
            )
            return InferenceResult(
                "proposal from " + actual.value,
                actual,
                "mock",
                "none",
                {"known": False},
            )

    settings = HostedSettings(home=tmp_path, owner_token="x" * 48)
    app = create_hosted_application(settings, account=Account(), providers=FakeProviders())
    headers = {"Authorization": "Bearer " + settings.owner_token}
    with TestClient(app) as client:
        assert client.get("/health").json()["local_inference"] is False
        assert client.get("/hosted/tasks").status_code == 401
        created = client.post(
            "/hosted/tasks",
            headers=headers,
            json={
                "kind": "fullstack",
                "brief": "Build a frontend and backend dashboard",
            },
        )
        assert created.status_code == 202, created.text
        task_id = created.json()["id"]
        final = {}
        for _ in range(100):
            final = client.get("/hosted/tasks/" + task_id, headers=headers).json()
            if final["state"] == "completed":
                break
            time.sleep(0.01)
        assert final["state"] == "completed", final
        assert final["output"]["plan"].startswith("proposal")
        assert final["output"]["backend_proposal"].startswith("proposal")
        assert final["output"]["frontend_proposal"].startswith("proposal")
        assert final["output"]["verification"]["status"] == "not_run"
        review = client.post(
            "/hosted/tasks/" + task_id + "/review",
            headers=headers,
            json={"decision": "reviewed", "notes": "looks good"},
        )
        assert review.status_code == 200
        assert review.json()["execution_approved"] is False
        resume_response = client.post("/hosted/tasks/" + task_id + "/resume", headers=headers)
        assert resume_response.status_code == 409


def test_hosted_setting_prevents_network_bind(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APRIL_HOSTED_OWNER_TOKEN", "x" * 48)
    monkeypatch.setenv("APRIL_HOSTED_BIND", "0.0.0.0")
    with pytest.raises(RuntimeError, match=r"127\.0\.0\.1"):
        HostedSettings.from_env()
