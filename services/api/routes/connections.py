"""Core-owned AI connection management; no credential values leave these routes.

Production credentials are stored through APRIL's existing macOS Keychain
adapter. OAuth credentials use the same injected store and never appear in JSON
responses or the general Core database.
"""
from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from april_common.diagnostics import event, safe_error_type
from april_common.credentials import (
    CredentialKey,
    CredentialStore,
    CredentialStoreError,
    select_credential_store,
)
from april_common.time import utc_now_iso
from services.api.dependencies import ApiContainer
from services.tri_triag.chatgpt_signin import ChatGPTAccount, ChatGPTConnectionError
from services.tri_triag.hosted_providers import HostedInferenceError, HostedProviders
from services.tri_triag.paid_ledger import PaidUsageLedger
from services.tri_triag.policy import ConnectionLane, Role

_KEYS = {
    "claude_api": CredentialKey.CLAUDE_API_KEY,
    "openai_api": CredentialKey.OPENAI_API_KEY,
    "free_helper": CredentialKey.FREE_HELPER_KEY,
    "speech_stt": CredentialKey.SPEECH_API_KEY,
    "speech_tts": CredentialKey.SPEECH_API_KEY,
}
_LABELS = {
    "claude_api": ("Claude API", "chat", True),
    "claude_code_cli": ("Claude Code", "developer", False),
    "openai_chatgpt_plan": ("ChatGPT plan", "chat", False),
    "codex_cli": ("Codex", "developer", False),
    "openai_api": ("OpenAI API", "chat", True),
    "free_helper": ("Free provider helper", "helper", False),
    "speech_stt": ("Speech to text", "speech", False),
    "speech_tts": ("Text to speech", "speech", False),
}
_MODEL_STATE = "assistant.connection.model."
_VERIFIED_STATE = "assistant.connection.verified."
_PAID_REQUEST_BUDGET = "assistant.usage.max_single_paid_request_usd"
_CHAT_PRIMARY_STATE = "assistant.connection.chat_primary"


class CredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret: str = Field(min_length=1, max_length=8192)
    model: str | None = Field(default=None, max_length=128)


class ConsentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: bool


class ChatGPTStart(BaseModel):
    returning: bool = False


class ChatPrimarySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lane: Literal["claude_api", "claude_code_cli"]


class ModelSelection(BaseModel):
    model: str = Field(min_length=1, max_length=128)


def _store(app: FastAPI, active: ApiContainer) -> CredentialStore:
    store: CredentialStore | None = getattr(app.state, "assistant_credential_store", None)
    if store is None:
        store = select_credential_store(
            backend=active.settings.security.credential_store,
            environment=active.settings.environment,
            repository_root=active.settings.home,
            file_path=active.settings.security.credential_file_path,
        )
        app.state.assistant_credential_store = store
    return store


def _oauth(app: FastAPI, active: ApiContainer) -> ChatGPTAccount:
    account: ChatGPTAccount | None = getattr(app.state, "assistant_chatgpt_account", None)
    if account is None:
        account = ChatGPTAccount(
            active.settings.home / "data" / "hosted" / "oauth",
            credential_store=_store(app, active),
        )
        app.state.assistant_chatgpt_account = account
    return account


async def _lane(
    app: FastAPI, active: ApiContainer, name: str,
) -> dict[str, Any]:
    label, scope, paid = _LABELS[name]
    try:
        store = _store(app, active)
        if name == "openai_chatgpt_plan":
            configured = bool(_oauth(app, active).status().get("plan_usage_enabled"))
        elif name in _KEYS:
            configured = store.exists(_KEYS[name])
        else:
            # A verified CLI result remains a persisted receipt, not a login token.
            configured = False
        verified = await active.memory.get_scheduler_state(_VERIFIED_STATE + name)
        if name in {"claude_code_cli", "codex_cli"} and verified:
            from services.developer.providers import Providers

            try:
                status = await asyncio.to_thread(
                    Providers(active.settings.home / "data" / "developer-preview" / "cli").status,
                    "claude" if name == "claude_code_cli" else "codex",
                )
                configured = bool(status.get("subscription_authenticated"))
            except Exception:
                configured = False
        model = await active.memory.get_scheduler_state(_MODEL_STATE + name)
    except (CredentialStoreError, ChatGPTConnectionError):
        configured, verified, model = False, None, None
    state = (
        "connected"
        if configured and verified
        else "needs_attention"
        if configured
        else "not_connected"
    )
    detail = (
        "Verified external provider response."
        if state == "connected" else
        "Configured, but a live request has not been verified."
        if configured else "Connect this provider to use it."
    )
    return {
        "id": name, "label": label, "scope": scope, "state": state,
        "paid": paid, "detail": detail, "model": model or None,
        "verified_at": verified or None,
    }


async def _provider_env(app: FastAPI, active: ApiContainer) -> dict[str, str]:
    store = _store(app, active)
    env = {**os.environ, "APRIL_HOME": str(active.settings.home)}
    env["APRIL_ENV"] = active.settings.environment
    for lane, key_name, var in (
        ("claude_api", CredentialKey.CLAUDE_API_KEY, "ANTHROPIC_API_KEY"),
        ("openai_api", CredentialKey.OPENAI_API_KEY, "OPENAI_API_KEY"),
        ("free_helper", CredentialKey.FREE_HELPER_KEY, "APRIL_FREE_LLM_KEY"),
    ):
        secret = store.get(key_name)
        if secret:
            env[var] = secret
        model = await active.memory.get_scheduler_state(_MODEL_STATE + lane)
        if model:
            env[{
                "claude_api": "APRIL_CLAUDE_MODEL",
                "openai_api": "APRIL_OPENAI_MODEL",
                "free_helper": "APRIL_FREE_MODEL",
            }[lane]] = model
    selected = await active.memory.get_scheduler_state(_MODEL_STATE + "openai_chatgpt_plan")
    if selected:
        env["APRIL_CHATGPT_MODEL"] = selected
    max_request = await active.memory.get_scheduler_state(_PAID_REQUEST_BUDGET)
    if max_request:
        env["APRIL_MAX_SINGLE_PAID_REQUEST_USD"] = max_request
    return env


def register_connection_routes(app: FastAPI, authorized: Callable[..., Any]) -> None:
    @app.get("/connections")
    async def connections(active: ApiContainer = Depends(authorized)) -> dict[str, Any]:
        ledger = PaidUsageLedger(active.settings.home / "data" / "hosted" / "usage.db")
        lanes = [await _lane(app, active, name) for name in _LABELS]
        selected = await active.memory.get_scheduler_state(_CHAT_PRIMARY_STATE)
        return {
            "paid_api_allowed": ledger.policy()["allowed"],
            "chat_primary": "claude_code_cli" if selected == "claude_code_cli" else "claude_api",
            "lanes": lanes,
        }

    @app.put("/connections/chat-primary")
    async def select_chat_primary(
        selection: ChatPrimarySelection,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, str]:
        # Developer and cloud HTTP endpoints cannot enable the personal Mac lane.
        if os.environ.get("APRIL_PERSONAL_MAC_DESKTOP") != "1":
            raise HTTPException(403, "personal_mac_only")
        selected = selection.lane
        if not await active.memory.get_scheduler_state(_VERIFIED_STATE + selected):
            raise HTTPException(409, "connection_required")
        await active.memory.set_scheduler_state(_CHAT_PRIMARY_STATE, selected)
        active.approvals.audit.write({
            "event_type": "chat_primary_changed",
            "actor": "local-user", "lane": selected,
        })
        return {"chat_primary": selected}

    @app.put("/connections/{lane}/credential", status_code=204)
    async def put_credential(
        lane: str, data: CredentialUpdate,
        active: ApiContainer = Depends(authorized),
    ) -> Response:
        if lane not in _KEYS:
            raise HTTPException(404, "unknown_connection")
        store = _store(app, active)
        try:
            await asyncio.to_thread(store.set, _KEYS[lane], data.secret)
        except CredentialStoreError as exc:
            raise HTTPException(503, "credential_store_unavailable") from exc
        if data.model is not None:
            await active.memory.set_scheduler_state(_MODEL_STATE + lane, data.model)
        await active.memory.set_scheduler_state(_VERIFIED_STATE + lane, "")
        active.approvals.audit.write({
            "event_type": "connection_credential_changed",
            "actor": "local-user", "lane": lane,
        })
        return Response(status_code=204)

    @app.delete("/connections/{lane}/credential", status_code=204)
    async def delete_credential(
        lane: str, active: ApiContainer = Depends(authorized),
    ) -> Response:
        if lane not in _KEYS:
            raise HTTPException(404, "unknown_connection")
        try:
            await asyncio.to_thread(_store(app, active).delete, _KEYS[lane])
        except CredentialStoreError as exc:
            raise HTTPException(503, "credential_store_unavailable") from exc
        await active.memory.set_scheduler_state(_VERIFIED_STATE + lane, "")
        active.approvals.audit.write({
            "event_type": "connection_credential_deleted",
            "actor": "local-user", "lane": lane,
        })
        return Response(status_code=204)

    @app.put("/connections/paid-consent")
    async def paid_consent(
        data: ConsentUpdate, active: ApiContainer = Depends(authorized),
    ) -> dict[str, bool]:
        ledger = PaidUsageLedger(active.settings.home / "data" / "hosted" / "usage.db")
        ledger.consent(data.allowed)
        active.approvals.audit.write({
            "event_type": "paid_consent_changed",
            "actor": "local-user", "allowed": data.allowed,
        })
        return {"paid_api_allowed": data.allowed}

    @app.post("/connections/{lane}/verify")
    async def verify_connection(
        lane: str, active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        if lane not in _LABELS:
            raise HTTPException(404, "unknown_connection")
        env = await _provider_env(app, active)
        provider = HostedProviders(
            account=_oauth(app, active), env=env,
        )
        try:
            if lane == "claude_api":
                await provider._claude("APRIL connection check.", "Reply: ready")
            elif lane == "openai_api":
                await provider._openai(
                    "APRIL connection check.", "Reply: ready", chatgpt_plan=False
                )
            elif lane == "openai_chatgpt_plan":
                from services.brain.config import BrainConfigStore

                brain_path = active.settings.home / "data" / "brain.json"
                model_override = env.get("APRIL_CHATGPT_MODEL")
                if brain_path.is_file():
                    brain = BrainConfigStore(
                        active.settings.home,
                        database_path=getattr(
                            active.settings,
                            "database_path",
                            active.settings.home / "data" / "april.db",
                        ),
                        paid_authorized=provider.paid_allowed,
                    ).load()
                    everyday = brain.roles["everyday"]
                    if everyday.provider == "openai_chatgpt_plan":
                        model_override = everyday.model or ""
                await provider._openai(
                    "APRIL connection check.", "Reply: ready", chatgpt_plan=True,
                    model_override=model_override,
                )
            elif lane in {"claude_code_cli", "codex_cli"}:
                provider.env["APRIL_PERSONAL_CLI_ENABLED"] = "1"
                await provider.generate(
                    role=Role.BRAIN if lane == "claude_code_cli" else Role.BACKEND,
                    system="APRIL personal coding connection check.",
                    prompt="Reply with a short confirmation.",
                    developer=True,
                    required_lane=(
                        ConnectionLane.CLAUDE_CODE_CLI
                        if lane == "claude_code_cli" else ConnectionLane.CODEX_CLI
                    ),
                )
            else:
                # Do not claim a speech/free account verified without a real
                # supported provider-specific call.
                raise HTTPException(409, "connection_not_verified")
        except (HostedInferenceError, ChatGPTConnectionError) as exc:
            if lane == "openai_chatgpt_plan" and isinstance(exc, HostedInferenceError):
                detail: str | None = exc.reason
                if detail == "payload_too_large":
                    detail = "model_discovery_failed"
                elif detail not in {
                    "model_required",
                    "model_not_permitted",
                    "model_discovery_failed",
                }:
                    detail = None
                if detail:
                    raise HTTPException(409, detail) from exc
            raise HTTPException(
                409,
                "spend_cap_reached"
                if "spend_cap_reached" in str(exc)
                else "paid_consent_required"
                if "paid_consent_required" in str(exc)
                else "connection_required",
            ) from exc
        await active.memory.set_scheduler_state(_VERIFIED_STATE + lane, utc_now_iso())
        active.approvals.audit.write({
            "event_type": "connection_verified",
            "actor": "local-user", "lane": lane,
        })
        return await _lane(app, active, lane)

    @app.post("/connections/chatgpt/start")
    async def chatgpt_start(
        data: ChatGPTStart, active: ApiContainer = Depends(authorized),
    ) -> dict[str, str]:
        try:
            return {"authorization_url": _oauth(app, active).begin(
                port=active.settings.api.port, returning=data.returning
            )}
        except ChatGPTConnectionError as exc:
            raise HTTPException(409, "connection_required") from exc

    @app.get("/auth/callback")
    async def oauth_callback(
        state: str = "", code: str | None = None,
        client_id: str | None = None, error: str | None = None,
    ) -> dict[str, Any]:
        active: ApiContainer = app.state.container
        if active is None:
            raise HTTPException(503, "core_unavailable")
        try:
            result = await _oauth(app, active).finish(
                state=state, code=code, returned_client_id=client_id, error=error,
            )
        except ChatGPTConnectionError as exc:
            event("chatgpt.signin", state="failed", reason=exc.reason)
            raise HTTPException(
                400,
                "connection_required",
                headers={"X-APRIL-Auth-Reason": exc.reason},
            ) from exc
        except Exception as exc:
            error_type = safe_error_type(type(exc).__name__)
            event(
                "chatgpt.signin",
                state="failed",
                reason="internal_error",
                error_type=error_type,
            )
            raise HTTPException(
                400,
                "connection_required",
                headers={
                    "X-APRIL-Auth-Reason": "internal_error",
                    "X-APRIL-Auth-Error-Type": error_type,
                },
            ) from exc
        event("chatgpt.signin", state="success")
        return {"connected": bool(result.get("connected")), "plan_usage_enabled":
                bool(result.get("plan_usage_enabled"))}

    @app.get("/connections/chatgpt/models")
    async def chatgpt_models(
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        providers = HostedProviders(
            account=_oauth(app, active), env=await _provider_env(app, active)
        )
        try:
            models = await providers.chatgpt_models(force_refresh=True)
        except (HostedInferenceError, ChatGPTConnectionError) as exc:
            detail = (
                "model_discovery_failed"
                if isinstance(exc, HostedInferenceError)
                and exc.reason in {"model_discovery_failed", "payload_too_large"}
                else "connection_required"
            )
            raise HTTPException(409, detail) from exc
        return {"models": [{"slug": row["slug"], "label": row["display_name"]} for row in models]}

    @app.put("/connections/chatgpt/model")
    async def select_chatgpt_model(
        data: ModelSelection,
        active: ApiContainer = Depends(authorized),
    ) -> dict[str, Any]:
        providers = HostedProviders(
            account=_oauth(app, active), env=await _provider_env(app, active)
        )
        try:
            allowed = {row["slug"] for row in await providers.chatgpt_models()}
        except (HostedInferenceError, ChatGPTConnectionError) as exc:
            detail = (
                "model_discovery_failed"
                if isinstance(exc, HostedInferenceError)
                and exc.reason in {"model_discovery_failed", "payload_too_large"}
                else "connection_required"
            )
            raise HTTPException(409, detail) from exc
        if data.model not in allowed:
            raise HTTPException(409, "model_not_permitted")
        await active.memory.set_scheduler_state(_MODEL_STATE + "openai_chatgpt_plan", data.model)
        await active.memory.set_scheduler_state(_VERIFIED_STATE + "openai_chatgpt_plan", "")
        return await _lane(app, active, "openai_chatgpt_plan")
