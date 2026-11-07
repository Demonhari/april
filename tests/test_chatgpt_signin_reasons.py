"""Offline reason-code coverage for the owner-authorized ChatGPT OAuth flow."""

from __future__ import annotations

import builtins
import json
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.desktop.diagnostics import LiveDiagnostics
from apps.desktop.native_app import _oauth_callback_body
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
        ("expires", "token_response_invalid"),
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
    elif failure == "expires":
        response_body["expires_in"] = float("inf")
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


def test_callback_route_logs_only_fixed_reason_metadata(tmp_path: Path) -> None:
    app = FastAPI()

    class CallbackAccount:
        fail = False

        async def finish(self, **_kwargs: object) -> dict[str, object]:
            if self.fail:
                raise ChatGPTConnectionError(
                    "generic connection failure", "id_token_library_missing"
                )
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
        account.fail = True
        failed = client.get(
            "/auth/callback",
            params={
                "state": "state-secret",
                "code": "code-secret",
                "client_id": "client-secret",
            },
        )

    assert success.status_code == 200
    assert failed.status_code == 400
    assert failed.json()["detail"] == "connection_required"
    assert failed.headers["X-APRIL-Auth-Reason"] == "id_token_library_missing"
    lines = log_path.read_text(encoding="utf-8")
    assert "state-secret" not in lines
    assert "code-secret" not in lines
    assert "client-secret" not in lines
    events = [json.loads(line) for line in lines.splitlines()]
    assert [(row["event"], row["state"]) for row in events] == [
        ("chatgpt.signin", "success"),
        ("chatgpt.signin", "failed"),
    ]
    assert events[1]["reason"] == "id_token_library_missing"
    assert set(events[1]) == {"ts", "event", "state", "reason"}


def test_native_callback_page_escapes_and_allowlists_reason() -> None:
    assert b"reason: id_token_library_missing" in _oauth_callback_body(
        False, "id_token_library_missing"
    )
    page = _oauth_callback_body(False, "<script>alert(1)</script>").decode("utf-8")
    assert "reason: other" in page
    assert "<script>" not in page
    assert "&lt;script&gt;" not in page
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
                "other",
            }
        )
        == CHATGPT_ERROR_REASONS
    )
