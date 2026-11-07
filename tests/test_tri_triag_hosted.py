"""Hosted-only TRI-TRIAG tests with mock providers; no live account charges."""

from __future__ import annotations

import json
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.desktop.diagnostics import LiveDiagnostics
from services.api.routes.connections import register_connection_routes
from services.tri_triag.chatgpt_signin import (
    ChatGPTAccount,
    ChatGPTConnectionError,
)
from services.tri_triag.hosted_providers import (
    MAX_CHATGPT_MODELS_BYTES,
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
@pytest.mark.parametrize("status", [401, 404, 500])
async def test_chatgpt_model_discovery_failure_is_diagnostic_and_typed(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple[str, dict[str, object]]] = []

    class Account:
        async def access_token(self) -> str:
            return "secret-access-token"

    def record(name: str, **metadata: object) -> bool:
        events.append((name, metadata))
        return True

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(status, json={}))
    ) as client:
        providers = HostedProviders(account=Account(), http=client)
        monkeypatch.setattr("services.tri_triag.hosted_providers.event", record)
        with pytest.raises(HostedInferenceError) as error:
            await providers.chatgpt_models()
    assert error.value.reason == "model_discovery_failed"
    assert events == [
        (
            "chatgpt.models",
            {"state": "failed", "reason": "http_status", "http_status": status},
        )
    ]
    assert "secret-access-token" not in repr(events)


@pytest.mark.asyncio
async def test_empty_chatgpt_model_discovery_logs_only_empty_category(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class Account:
        async def access_token(self) -> str:
            return "private-token"

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={"models": [{"slug": "private-model-slug", "visibility": "internal"}]},
            )
        )
    ) as client:
        providers = HostedProviders(account=Account(), http=client)
        diagnostics = LiveDiagnostics(tmp_path / "live.log", echo=False)
        monkeypatch.setattr("services.tri_triag.hosted_providers.event", diagnostics.emit)
        with pytest.raises(HostedInferenceError) as error:
            await providers.chatgpt_models()
    assert error.value.reason == "model_discovery_failed"
    log_text = diagnostics.path.read_text(encoding="utf-8")
    record = json.loads(log_text)
    assert record["event"] == "chatgpt.models"
    assert record["reason"] == "empty_list"
    assert "private-token" not in log_text
    assert "private-model-slug" not in log_text


@pytest.mark.asyncio
async def test_chatgpt_model_discovery_logs_network_failure_category(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, dict[str, object]]] = []

    class Account:
        async def access_token(self) -> str:
            return "private-token"

    def record(name: str, **metadata: object) -> bool:
        events.append((name, metadata))
        return True

    def unavailable(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private network detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
        providers = HostedProviders(account=Account(), http=client)
        monkeypatch.setattr("services.tri_triag.hosted_providers.event", record)
        with pytest.raises(HostedInferenceError) as error:
            await providers.chatgpt_models()
    assert error.value.reason == "model_discovery_failed"
    assert events == [("chatgpt.models", {"state": "failed", "reason": "network_failed"})]
    assert "private-token" not in repr(events)


@pytest.mark.asyncio
async def test_chatgpt_realistic_large_model_list_is_trimmed_and_ordered(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    token = "large-fixture-token"
    payload = {
        "models": [
            {
                "slug": f"model-{index}",
                "display_name": f"Model {index}",
                "visibility": "list" if index % 2 == 0 else "hide",
                "base_instructions": f"private payload marker {index} " + ("x" * 150_000),
            }
            for index in range(10)
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    assert 1_500_000 < len(body) < MAX_CHATGPT_MODELS_BYTES

    class Account:
        async def access_token(self) -> str:
            return token

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body))
    ) as client:
        providers = HostedProviders(account=Account(), http=client)
        diagnostics = LiveDiagnostics(tmp_path / "live.log", echo=False)
        monkeypatch.setattr("services.tri_triag.hosted_providers.event", diagnostics.emit)
        models = await providers.chatgpt_models()

    assert models == [
        {"slug": f"model-{index}", "display_name": f"Model {index}"} for index in (0, 2, 4, 6, 8)
    ]
    log_text = diagnostics.path.read_text(encoding="utf-8")
    record = json.loads(log_text)
    assert record["event"] == "chatgpt.models"
    assert record["state"] == "success"
    assert record["count"] == 5
    assert record["size_bucket"] == "1-4MB"
    assert token not in log_text
    assert "model-0" not in log_text
    assert "private payload marker" not in log_text


@pytest.mark.asyncio
async def test_chatgpt_model_list_size_and_shape_failures_are_distinct(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    diagnostics = LiveDiagnostics(tmp_path / "live.log", echo=False)

    class Account:
        async def access_token(self) -> str:
            return "private-token"

    cases = [
        (b" " * (MAX_CHATGPT_MODELS_BYTES + 1), "payload_too_large", "payload_too_large"),
        (
            json.dumps([{"slug": "not-an-object"}]).encode(),
            "model_discovery_failed",
            "invalid_payload",
        ),
        (json.dumps({"data": []}).encode(), "model_discovery_failed", "invalid_payload"),
    ]

    for body, error_reason, diagnostic_reason in cases:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request, response_body=body: httpx.Response(200, content=response_body)
            )
        ) as client:
            providers = HostedProviders(account=Account(), http=client)
            monkeypatch.setattr("services.tri_triag.hosted_providers.event", diagnostics.emit)
            with pytest.raises(HostedInferenceError) as error:
                await providers.chatgpt_models()
        assert error.value.reason == error_reason
        records = [json.loads(line) for line in diagnostics.path.read_text().splitlines()]
        assert records[-1]["reason"] == diagnostic_reason
        assert "private-token" not in diagnostics.path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_chatgpt_model_cache_is_subject_scoped_refreshable_and_cleared(
    tmp_path: Path,
) -> None:
    model_requests = 0

    async def validate(_token: str, _client_id: str, nonce: str | None) -> dict[str, object]:
        return {"sub": "subject-a", "nonce": nonce}

    def response(request: httpx.Request) -> httpx.Response:
        nonlocal model_requests
        if request.url.host == "auth.openai.com":
            return httpx.Response(
                200,
                json={
                    "id_token": "signed",
                    "token_type": "Bearer",
                    "access_token": "access-token",
                    "refresh_token": "refresh-token",
                    "scope": (
                        "openid profile email offline_access resource.invoke "
                        "chatgpt.tokens.use.direct"
                    ),
                    "expires_in": 3600,
                },
            )
        if request.method == "GET":
            model_requests += 1
            return httpx.Response(
                200,
                json={"models": [{"slug": "plan-model", "visibility": "list"}]},
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text='data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
            'data: {"type":"response.completed","response":{}}\n\n',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        account = ChatGPTAccount(tmp_path / "account", http=client, id_token_validator=validate)
        authorize_url = account.begin(port=8792)
        await account.finish(
            state=parse_qs(urlsplit(authorize_url).query)["state"][0],
            code="code",
            returned_client_id="oaiapp_test",
        )
        providers = HostedProviders(
            account=account,
            http=client,
            env={"APRIL_CHATGPT_MODEL": "plan-model"},
        )
        await providers._openai("Test", "First", chatgpt_plan=True)
        await providers._openai("Test", "Second", chatgpt_plan=True)
        assert model_requests == 1
        expiry = account._chatgpt_model_cache["subject-a"][0]
        assert 590 < expiry - time.monotonic() <= 600
        assert account.cached_models("subject-a", now=expiry - 0.001) is not None
        assert account.cached_models("subject-a", now=expiry) is None

        await providers.chatgpt_models(force_refresh=True)
        assert model_requests == 2

        # Simulate a stored account switch that bypasses this object's login hook.
        changed = account.read()
        assert changed is not None
        changed["subject"] = "subject-b"
        account.identity_path.write_text(json.dumps(changed), encoding="utf-8")
        await providers.chatgpt_models()
        assert model_requests == 3

        account.begin(port=8792, returning=True)
        assert account._chatgpt_model_cache == {}
        await providers.chatgpt_models()
        assert model_requests == 4

        account.identity_path.unlink()
        assert account.status()["connected"] is False
        assert account._chatgpt_model_cache == {}


def test_chatgpt_verify_route_reports_model_state_codes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from services.api.routes import connections as connection_routes

    class Account:
        async def access_token(self) -> str:
            return "test-token"

        def status(self) -> dict[str, bool]:
            return {"plan_usage_enabled": True}

    responses: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return responses.pop(0)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text='data: {"type":"response.output_text.delta","delta":"ready"}\n\n'
            'data: {"type":"response.completed","response":{}}\n\n',
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    selected_model = ""
    force_refresh_calls: list[bool] = []

    class TrackingProviders(HostedProviders):
        async def chatgpt_models(self, *, force_refresh: bool = False) -> list[dict[str, str]]:
            force_refresh_calls.append(force_refresh)
            return await super().chatgpt_models(force_refresh=force_refresh)

    class Memory:
        async def set_scheduler_state(self, *_args: object) -> None:
            return None

    active = SimpleNamespace(
        memory=Memory(),
        settings=SimpleNamespace(home=Path("/tmp")),
        approvals=SimpleNamespace(audit=SimpleNamespace(write=lambda _record: None)),
    )
    app = FastAPI()

    async def authorized() -> object:
        return active

    async def provider_env(_app: FastAPI, _active: object) -> dict[str, str]:
        return {"APRIL_CHATGPT_MODEL": selected_model} if selected_model else {}

    async def lane(_app: FastAPI, _active: object, _name: str) -> dict[str, str]:
        return {"state": "connected"}

    monkeypatch.setattr(connection_routes, "_provider_env", provider_env)
    monkeypatch.setattr(connection_routes, "_oauth", lambda _app, _active: Account())
    monkeypatch.setattr(connection_routes, "_lane", lane)
    monkeypatch.setattr(
        connection_routes,
        "HostedProviders",
        lambda **kwargs: TrackingProviders(
            account=kwargs["account"], http=client, env=kwargs["env"]
        ),
    )
    diagnostics = LiveDiagnostics(tmp_path / "live.log", echo=False)
    monkeypatch.setattr(connection_routes, "event", diagnostics.emit)
    monkeypatch.setattr("services.tri_triag.hosted_providers.event", diagnostics.emit)
    register_connection_routes(app, authorized)

    try:
        with TestClient(app) as web:
            missing = web.post("/connections/openai_chatgpt_plan/verify")
            assert missing.status_code == 409
            assert missing.json()["detail"] == "model_required"
            selected_model = "allowed-model"

            responses.append(
                httpx.Response(
                    200,
                    json={"models": [{"slug": "allowed-model", "visibility": "list"}]},
                )
            )
            picker_models = web.get("/connections/chatgpt/models")
            assert picker_models.status_code == 200
            assert picker_models.json()["models"] == [
                {"slug": "allowed-model", "label": "allowed-model"}
            ]
            assert force_refresh_calls == [True]

            for status in (401, 404, 500):
                responses.append(httpx.Response(status, json={}))
                unavailable = web.post("/connections/openai_chatgpt_plan/verify")
                assert unavailable.status_code == 409
                assert unavailable.json()["detail"] == "model_discovery_failed"
            records = [json.loads(line) for line in diagnostics.path.read_text().splitlines()]
            assert [row["http_status"] for row in records if "http_status" in row] == [
                401,
                404,
                500,
            ]
            assert all(row["event"] == "chatgpt.models" for row in records)

            responses.append(
                httpx.Response(
                    200,
                    json={"models": [{"slug": "different-model", "visibility": "list"}]},
                )
            )
            not_permitted = web.post("/connections/openai_chatgpt_plan/verify")
            assert not_permitted.status_code == 409
            assert not_permitted.json()["detail"] == "model_not_permitted"

            responses.append(
                httpx.Response(
                    200,
                    json={"models": [{"slug": "allowed-model", "visibility": "list"}]},
                )
            )
            success = web.post("/connections/openai_chatgpt_plan/verify")
            assert success.status_code == 200
            assert success.json()["state"] == "connected"
        log_text = diagnostics.path.read_text(encoding="utf-8")
        records = [json.loads(line) for line in log_text.splitlines()]
        assert [row["count"] for row in records if row.get("state") == "success"] == [1, 1, 1]
        assert "test-token" not in log_text
        assert "allowed-model" not in log_text
        assert "different-model" not in log_text
    finally:
        import asyncio

        asyncio.run(client.aclose())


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
