"""Offline reason-code coverage for the owner-authorized ChatGPT OAuth flow."""

from __future__ import annotations

import asyncio
import builtins
import json
import time
from typing import cast
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.desktop.diagnostics import LiveDiagnostics
from apps.desktop.native_app import _oauth_callback_body
from april_common.credentials import CredentialKey, CredentialStore, CredentialStoreError
from services.api.routes.connections import register_connection_routes
from services.tri_triag.chatgpt_signin import (
    CHATGPT_ERROR_REASONS,
    SCOPE_REQUIRED,
    ChatGPTAccount,
    ChatGPTConnectionError,
    PendingAuthorization,
)


def _token_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id_token": "signed-id-token",
        "token_type": "Bearer",
        "scope": " ".join(sorted(SCOPE_REQUIRED)),
        "access_token": "access-secret",
        "refresh_token": "refresh-secret",
        "expires_in": 3600,
    }
    payload.update(overrides)
    return payload


async def _valid_claims(_token: str, _client_id: str, nonce: str | None) -> dict[str, object]:
    return {"sub": "account-subject", "nonce": nonce, "email": "private@example.test"}


def _pending(account: ChatGPTAccount, *, existing: bool = False) -> PendingAuthorization:
    account.begin(port=8792)
    assert account.pending is not None
    if existing:
        account.pending = replace(
            account.pending,
            client_id="oaiapp_existing",
            expected_subject="account-subject",
        )
    return account.pending


@pytest.mark.parametrize(
    ("failure", "expected_reason"),
    [
        ("not_started", "not_initiated_or_expired"),
        ("expired", "not_initiated_or_expired"),
        ("state", "state_mismatch"),
        ("declined", "provider_declined"),
        ("code", "code_missing"),
        ("client_missing", "client_id_missing"),
        ("client_changed", "client_id_changed"),
        ("exchange", "token_exchange_failed"),
        ("token_json", "token_response_invalid"),
        ("token_payload", "token_response_invalid"),
        ("expires", "token_response_invalid"),
        ("token_type_none", "token_type_invalid"),
        ("scope_none", "token_response_invalid"),
        ("jwt_missing", "id_token_library_missing"),
        ("jwt_invalid", "id_token_invalid"),
        ("identity", "identity_changed"),
        ("nonce", "nonce_mismatch"),
        ("scope", "scope_missing"),
        ("token_type", "token_type_invalid"),
        ("access_token", "access_token_missing"),
    ],
)
@pytest.mark.asyncio
async def test_finish_failures_have_fixed_reason_codes(
    failure: str,
    expected_reason: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response_body = _token_payload()
    status = 200
    validator = _valid_claims
    if failure == "exchange":
        status = 503
    elif failure == "token_json":
        response_body = {}
    elif failure == "token_payload":
        response_body = []  # type: ignore[assignment]
    elif failure == "expires":
        response_body["expires_in"] = float("inf")
    elif failure == "token_type_none":
        response_body["token_type"] = None
    elif failure == "scope_none":
        response_body["scope"] = None
    elif failure == "jwt_missing":
        validator = None  # type: ignore[assignment]
        real_import = builtins.__import__

        def block_jwt(name: str, *args: object, **kwargs: object) -> object:
            if name == "jwt":
                raise ImportError("private import details")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", block_jwt)
    elif failure == "jwt_invalid":

        async def invalid_claims(
            _token: str, _client_id: str, _nonce: str | None
        ) -> dict[str, object]:
            raise RuntimeError("private verifier details")

        validator = invalid_claims
    elif failure == "identity":

        async def changed_identity(
            _token: str, _client_id: str, nonce: str | None
        ) -> dict[str, object]:
            return {"sub": "different-subject", "nonce": nonce}

        validator = changed_identity
    elif failure == "nonce":

        async def wrong_nonce(
            _token: str, _client_id: str, _nonce: str | None
        ) -> dict[str, object]:
            return {"sub": "account-subject", "nonce": "different-nonce"}

        validator = wrong_nonce
    elif failure == "scope":
        response_body["scope"] = "openid profile"
    elif failure == "token_type":
        response_body["token_type"] = "basic"
    elif failure == "access_token":
        response_body["access_token"] = ""

    def respond(_request: httpx.Request) -> httpx.Response:
        if failure == "token_json":
            return httpx.Response(status, content=b"not-json")
        if failure == "expires":
            return httpx.Response(
                status, content=json.dumps(response_body, allow_nan=True).encode()
            )
        return httpx.Response(status, json=response_body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        account = ChatGPTAccount(tmp_path / failure, http=client, id_token_validator=validator)
        pending = (
            None
            if failure == "not_started"
            else _pending(account, existing=failure in {"client_changed", "identity"})
        )
        if failure == "expired":
            assert pending is not None
            account.pending = replace(pending, expires_at=time.monotonic() - 1)
            pending = account.pending
        state = "wrong-state" if failure == "state" else pending.state if pending else "unused"
        code = None if failure == "code" else "authorization-code"
        returned_client_id = (
            None
            if failure == "client_missing"
            else "oaiapp_changed"
            if failure == "client_changed"
            else "oaiapp_existing"
            if failure == "identity"
            else "oaiapp_test"
        )
        with pytest.raises(ChatGPTConnectionError) as caught:
            await account.finish(
                state=state,
                code=code,
                returned_client_id=returned_client_id,
                error="access_denied" if failure == "declined" else None,
            )
    assert caught.value.reason == expected_reason
    assert str(caught.value) not in {"private import details", "private verifier details"}


@pytest.mark.asyncio
async def test_successful_finish_with_injected_validator_persists_owner_record(
    tmp_path: Path,
) -> None:
    captured: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=_token_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        account = ChatGPTAccount(
            tmp_path / "success", http=client, id_token_validator=_valid_claims
        )
        pending = _pending(account)
        result = await account.finish(
            state=pending.state,
            code="authorization-code",
            returned_client_id="oaiapp_test",
        )
        saved = account.read()

    assert result["connected"] is True
    assert result["plan_usage_enabled"] is True
    assert saved is not None
    assert saved["subject"] == "account-subject"
    assert saved["access_token"] == "access-secret"
    assert len(captured) == 1


@pytest.mark.asyncio
async def test_finish_network_failure_has_network_reason(tmp_path: Path) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("private connection detail", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        account = ChatGPTAccount(
            tmp_path / "network", http=client, id_token_validator=_valid_claims
        )
        pending = _pending(account)
        with pytest.raises(ChatGPTConnectionError) as caught:
            await account.finish(
                state=pending.state,
                code="authorization-code",
                returned_client_id="oaiapp_test",
            )
    assert caught.value.reason == "network_failed"


@pytest.mark.asyncio
async def test_finish_credential_store_failure_has_store_reason(tmp_path: Path) -> None:
    class BrokenStore:
        backend_name = "test"

        def get(self, _key: object) -> None:
            return None

        def set(self, _key: object, _value: str) -> None:
            raise CredentialStoreError("private keychain detail")

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_token_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        account = ChatGPTAccount(
            tmp_path / "store",
            http=client,
            id_token_validator=_valid_claims,
            credential_store=BrokenStore(),  # type: ignore[arg-type]
        )
        pending = _pending(account)
        with pytest.raises(ChatGPTConnectionError) as caught:
            await account.finish(
                state=pending.state,
                code="authorization-code",
                returned_client_id="oaiapp_test",
            )
    assert caught.value.reason == "credential_store_failed"


@pytest.mark.asyncio
async def test_access_token_failures_have_reason_codes(tmp_path: Path) -> None:
    account = ChatGPTAccount(tmp_path / "empty")
    with pytest.raises(ChatGPTConnectionError) as missing:
        await account.access_token()
    assert missing.value.reason == "reconnect_unavailable"

    account = ChatGPTAccount(tmp_path / "scope")
    account._save_record({"scopes": [], "expires_at": time.time() + 1000})
    with pytest.raises(ChatGPTConnectionError) as scope:
        await account.access_token()
    assert scope.value.reason == "scope_missing"

    account = ChatGPTAccount(tmp_path / "expired")
    account._save_record(
        {
            "scopes": sorted(SCOPE_REQUIRED),
            "expires_at": time.time() - 1,
        }
    )
    with pytest.raises(ChatGPTConnectionError) as expired:
        await account.access_token()
    assert expired.value.reason == "reconnect_unavailable"


@pytest.mark.asyncio
async def test_refresh_rotation_is_shared_across_profiles_and_serialized(tmp_path: Path) -> None:
    class SharedStore:
        value: str | None = None

        @property
        def backend_name(self) -> str:
            return "fake"

        def get(self, key: CredentialKey) -> str | None:
            assert key is CredentialKey.CHATGPT_OAUTH
            return self.value

        def set(self, key: CredentialKey, value: str) -> None:
            assert key is CredentialKey.CHATGPT_OAUTH
            self.value = value

        def delete(self, key: CredentialKey) -> None:
            assert key is CredentialKey.CHATGPT_OAUTH
            self.value = None

        def exists(self, key: CredentialKey) -> bool:
            return self.get(key) is not None

        def rotate(self, key: CredentialKey, value: str) -> str | None:
            previous = self.get(key)
            self.set(key, value)
            return previous

    shared = SharedStore()
    shared.set(
        CredentialKey.CHATGPT_OAUTH,
        json.dumps(
            {
                "subject": "shared-subject",
                "client_id": "oaiapp_test",
                "access_token": "old-access",
                "refresh_token": "old-refresh",
                "scopes": sorted(SCOPE_REQUIRED),
                "expires_at": time.time() - 10,
            }
        ),
    )
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "scope": " ".join(sorted(SCOPE_REQUIRED)),
                "access_token": "rotated-access",
                "refresh_token": "rotated-refresh",
                "expires_in": 3600,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        account_a = ChatGPTAccount(
            tmp_path / "verify", http=client, credential_store=cast(CredentialStore, shared)
        )
        account_b = ChatGPTAccount(
            tmp_path / "owner", http=client, credential_store=cast(CredentialStore, shared)
        )
        token_a = await account_a.access_token()
        token_b = await account_b.access_token()
        assert token_a == token_b == "rotated-access"
        assert len(requests) == 1

        shared.set(
            CredentialKey.CHATGPT_OAUTH,
            json.dumps(
                {
                    "subject": "shared-subject",
                    "client_id": "oaiapp_test",
                    "access_token": "old-access",
                    "refresh_token": "old-refresh",
                    "scopes": sorted(SCOPE_REQUIRED),
                    "expires_at": time.time() - 10,
                }
            ),
        )
        requests.clear()
        token_a, token_b = await asyncio.gather(
            account_a.access_token(), account_b.access_token()
        )
        latest = account_b.read()

    assert token_a == token_b == "rotated-access"
    assert len(requests) == 1
    assert "old-refresh" in requests[0]
    assert latest is not None
    assert latest["refresh_token"] == "rotated-refresh"


def test_callback_route_logs_only_fixed_reason_metadata(tmp_path: Path) -> None:
    app = FastAPI()

    class CallbackAccount:
        failure: Exception | None = None

        async def finish(self, **_kwargs: object) -> dict[str, object]:
            if self.failure is not None:
                raise self.failure
            return {"connected": True, "plan_usage_enabled": True}

    account = CallbackAccount()
    app.state.container = object()
    app.state.assistant_chatgpt_account = account

    async def authorized() -> None:
        return None

    register_connection_routes(app, authorized)
    log_path = tmp_path / "live.log"
    diagnostics = LiveDiagnostics(log_path, echo=False)
    from unittest.mock import patch

    with (
        patch("services.api.routes.connections.event", side_effect=diagnostics.emit),
        TestClient(app) as client,
    ):
        success = client.get(
            "/auth/callback", params={"state": "state-secret", "code": "code-secret"}
        )
        account.failure = ChatGPTConnectionError(
            "generic connection failure", "id_token_library_missing"
        )
        failed = client.get(
            "/auth/callback",
            params={
                "state": "state-secret",
                "code": "code-secret",
                "client_id": "client-secret",
            },
        )
        account.failure = RuntimeError("secret exception text")
        internal = client.get(
            "/auth/callback",
            params={"state": "state-internal", "code": "code-internal"},
        )

        odd_error = type("Bad-Class!", (RuntimeError,), {})
        account.failure = odd_error("secret odd exception text")
        odd = client.get(
            "/auth/callback",
            params={"state": "state-odd", "code": "code-odd", "client_id": "client-odd"},
        )

    assert success.status_code == 200
    assert failed.status_code == 400
    assert failed.json()["detail"] == "connection_required"
    assert failed.headers["X-APRIL-Auth-Reason"] == "id_token_library_missing"
    assert internal.status_code == 400
    assert internal.headers["X-APRIL-Auth-Reason"] == "internal_error"
    assert internal.headers["X-APRIL-Auth-Error-Type"] == "RuntimeError"
    assert odd.status_code == 400
    assert odd.headers["X-APRIL-Auth-Error-Type"] == "Exception"
    lines = log_path.read_text(encoding="utf-8")
    assert "state-secret" not in lines
    assert "code-secret" not in lines
    assert "client-secret" not in lines
    assert "secret exception text" not in lines
    assert "secret odd exception text" not in lines
    events = [json.loads(line) for line in lines.splitlines()]
    assert [(row["event"], row["state"]) for row in events] == [
        ("chatgpt.signin", "success"),
        ("chatgpt.signin", "failed"),
        ("chatgpt.signin", "failed"),
        ("chatgpt.signin", "failed"),
    ]
    assert events[1]["reason"] == "id_token_library_missing"
    assert set(events[1]) == {"ts", "event", "state", "reason"}
    assert events[2]["reason"] == "internal_error"
    assert events[2]["error_type"] == "RuntimeError"
    assert events[3]["error_type"] == "Exception"
    assert events[2]["reason"] == events[3]["reason"] == "internal_error"


def test_native_callback_page_escapes_and_allowlists_reason() -> None:
    assert b"reason: id_token_library_missing" in _oauth_callback_body(
        False, "id_token_library_missing"
    )
    page = _oauth_callback_body(False, "<script>alert(1)</script>").decode("utf-8")
    assert "reason: other" in page
    assert "<script>" not in page
    assert "&lt;script&gt;" not in page
    assert b"reason: internal_error, KeyError" in _oauth_callback_body(
        False, "internal_error", "KeyError"
    )
    assert b"reason: internal_error)" in _oauth_callback_body(False, "internal_error", "Bad-Class!")
    assert (
        frozenset(
            {
                "not_initiated_or_expired",
                "state_mismatch",
                "provider_declined",
                "code_missing",
                "client_id_missing",
                "client_id_changed",
                "token_exchange_failed",
                "token_response_invalid",
                "id_token_library_missing",
                "id_token_invalid",
                "identity_changed",
                "nonce_mismatch",
                "scope_missing",
                "token_type_invalid",
                "access_token_missing",
                "credential_file_invalid",
                "reconnect_unavailable",
                "network_failed",
                "credential_store_failed",
                "internal_error",
                "callback_path_rejected",
                "native_unavailable",
                "native_error",
                "other",
            }
        )
        == CHATGPT_ERROR_REASONS
    )
