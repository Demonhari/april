"""Hosted inference and approved personal CLI lanes for APRIL.

No model loader, inference package, browser scraping or implicit paid fallback.
FreeLLMAPI is an optional helper, never a replacement for the selected Brain role.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

import httpx

from april_common.diagnostics import event
from services.tri_triag.chatgpt_signin import (
    CHATGPT_MODEL_CACHE_SECONDS,
    ChatGPTAccount,
    ChatGPTConnectionError,
)
from services.tri_triag.paid_ledger import PaidUsageLedger, SpendCapReached
from services.tri_triag.policy import (
    ConnectionLane,
    ConnectionUnavailable,
    Provider,
    Role,
    choose_connection,
)

MAX_PROMPT_CHARS = 24000
MAX_REPLY_CHARS = 50000
MAX_CHATGPT_MODELS_BYTES = 8_000_000
CHATGPT_MODEL_SIZE_BUCKETS = frozenset({"<1MB", "1-4MB", "4-8MB"})
HOSTED_INFERENCE_REASONS = frozenset(
    {
        "other",
        "model_required",
        "model_not_permitted",
        "model_discovery_failed",
        "payload_too_large",
        "prompt_too_large",
        "connection_required",
        "paid_consent_required",
        "spend_cap_reached",
        "provider_unavailable",
        "rate_limited",
        "cli_cannot_sandbox",
    }
)


class HostedInferenceError(RuntimeError):
    """An inference request failed without exposing credentials or raw prompts."""

    def __init__(self, message: str, *, reason: str = "other") -> None:
        if reason not in HOSTED_INFERENCE_REASONS:
            raise ValueError("Invalid hosted inference reason.")
        super().__init__(message)
        self.reason = reason


def _chatgpt_model_size_bucket(size_bytes: int) -> str:
    if size_bytes < 1_000_000:
        return "<1MB"
    if size_bytes < 4_000_000:
        return "1-4MB"
    return "4-8MB"


@dataclass(frozen=True, slots=True)
class InferenceResult:
    content: str
    provider: Provider | str
    lane: ConnectionLane | str
    model: str
    usage: dict[str, object]
    routed_via: str | None = None
    fallback_notice: str | None = None


def _valid_text(value: str, *, name: str, limit: int) -> None:
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        reason = (
            "prompt_too_large"
            if name == "prompt" and isinstance(value, str) and len(value) > limit
            else "other"
        )
        raise HostedInferenceError(f"{name} must contain 1..{limit} characters.", reason=reason)


def _free_endpoint(url: str) -> str:
    """Allow an explicitly chosen HTTPS gateway or a loopback-only HTTP one."""
    parts = urlsplit(url)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise HostedInferenceError("Invalid FreeLLMAPI base URL.")
    if parts.scheme == "https" and parts.hostname and parts.port in (None, 443):
        return url.rstrip("/")
    if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1") and parts.port is not None:
        return url.rstrip("/")
    raise HostedInferenceError("FreeLLMAPI needs HTTPS or explicit loopback HTTP.")


class CodingCLI(Protocol):
    """Only the reviewed subscription CLI surfaces this adapter calls."""

    def status(self, name: str) -> dict[str, Any]: ...

    def generate(
        self,
        name: str,
        prompt: str,
        schema: dict[str, Any],
        cancelled: threading.Event,
        *,
        cwd: Path | None = None,
        mode: Literal["write_worktree", "read_only"] = "read_only",
    ) -> dict[str, Any]: ...


class HostedProviders:
    """Provider calls are typed by *actual* authorization/billing lane.

    Paid API availability requires APRIL_ALLOW_PAID_AI=1. The approved CLI
    surface uses the repository's existing reviewed subscription CLI bridge.
    FreeLLMAPI requires a separately curated, free-only routing profile.
    """

    def __init__(
        self,
        *,
        account: ChatGPTAccount,
        http: httpx.AsyncClient | None = None,
        env: dict[str, str] | None = None,
        cli: CodingCLI | None = None,
    ) -> None:
        self.account = account
        self.env = dict(os.environ if env is None else env)
        self.http = http
        self.cli = cli

    @property
    def paid_allowed(self) -> bool:
        if self.env.get("APRIL_ENV") == "test":
            return self.env.get("APRIL_ALLOW_PAID_AI") == "1"
        home = self.env.get("APRIL_HOME")
        if home:
            policy = PaidUsageLedger(Path(home) / "data" / "hosted" / "usage.db").policy()
            return bool(policy["allowed"] and policy["daily_usd"] > 0 and policy["monthly_usd"] > 0)
        # Isolated mocked provider tests specify only an explicit environment.
        return self.env.get("APRIL_ALLOW_PAID_AI") == "1"

    def _reserve_paid(self, lane: str) -> int | None:
        if self.env.get("APRIL_ENV") == "test" or not self.env.get("APRIL_HOME"):
            return None
        raw = self.env.get("APRIL_MAX_SINGLE_PAID_REQUEST_USD", "")
        try:
            budget = float(raw)
            if budget != budget or budget <= 0 or budget > 1000:
                raise ValueError("bad budget")
            return PaidUsageLedger(
                Path(self.env["APRIL_HOME"]) / "data" / "hosted" / "usage.db"
            ).reserve(lane, budget)
        except (ValueError, SpendCapReached) as exc:
            raise HostedInferenceError(
                "The configured paid request limit was reached.",
                reason="spend_cap_reached",
            ) from exc

    def _record_usage(self, lane: str, reservation: int | None, usage: dict[str, object]) -> None:
        if reservation is None or not self.env.get("APRIL_HOME"):
            return
        record = PaidUsageLedger(Path(self.env["APRIL_HOME"]) / "data" / "hosted" / "usage.db")
        tokens_in = usage.get("input_tokens")
        tokens_out = usage.get("output_tokens")
        record.record(
            lane,
            paid=True,
            input_tokens=tokens_in if isinstance(tokens_in, int) else None,
            output_tokens=tokens_out if isinstance(tokens_out, int) else None,
            reservation_id=reservation,
        )

    async def _client(self) -> httpx.AsyncClient:
        if self.http is not None:
            return self.http
        # A fresh client per operation is deliberately simple and cannot retain
        # an accidental provider credential from a previous lane.
        return httpx.AsyncClient(timeout=90, trust_env=False, follow_redirects=False)

    async def _available(
        self,
        *,
        developer: bool,
        owner_subscription_lane: ConnectionLane | None = None,
    ) -> set[ConnectionLane]:
        active: set[ConnectionLane] = set()
        if self.paid_allowed and self.env.get("ANTHROPIC_API_KEY"):
            active.add(ConnectionLane.CLAUDE_API)
        if self.paid_allowed and self.env.get("OPENAI_API_KEY"):
            active.add(ConnectionLane.OPENAI_API)
        if self.account.status().get("plan_usage_enabled"):
            # Access may need refresh; exact allowance is checked by provider.
            active.add(ConnectionLane.OPENAI_CHATGPT_PLAN)
        cli_requested = (
            developer and self.env.get("APRIL_PERSONAL_CLI_ENABLED") == "1"
        ) or owner_subscription_lane is ConnectionLane.CODEX_CLI
        if cli_requested:
            from services.developer.providers import Providers

            cli = self.cli or Providers(
                Path(self.env.get("APRIL_HOSTED_CLI_DIR", str(Path.home() / ".april" / "cli")))
            )
            self.cli = cli
            for name, lane in (
                ("claude", ConnectionLane.CLAUDE_CODE_CLI),
                ("codex", ConnectionLane.CODEX_CLI),
            ):
                status = await asyncio.to_thread(cli.status, name)
                if status.get("subscription_authenticated"):
                    active.add(lane)
        return active

    async def generate(
        self,
        *,
        role: Role,
        system: str,
        prompt: str,
        developer: bool = False,
        opinion_provider: Provider = Provider.OPENAI,
        required_lane: ConnectionLane | None = None,
        owner_subscription_lane: ConnectionLane | None = None,
        model_override: str | None = None,
        cwd: Path | None = None,
        mode: Literal["write_worktree", "read_only"] = "read_only",
    ) -> InferenceResult:
        _valid_text(prompt, name="prompt", limit=MAX_PROMPT_CHARS)
        _valid_text(system, name="system", limit=8000)
        if model_override:
            _valid_text(model_override, name="model override", limit=128)
        available = await self._available(
            developer=developer,
            owner_subscription_lane=owner_subscription_lane,
        )
        try:
            # A user-selected personal CLI lane MUST NOT be replaced by a
            # paid API (or another account) when sign-in expires.
            eligible = {required_lane} & available if required_lane is not None else available
            if owner_subscription_lane is not None:
                eligible = {owner_subscription_lane} & available
            lane = choose_connection(
                role,
                eligible,
                development_task=developer,
                paid_api_authorized=self.paid_allowed,
                second_opinion_provider=opinion_provider,
                owner_subscription_lane=owner_subscription_lane,
            )
        except ConnectionUnavailable as exc:
            raise HostedInferenceError(str(exc), reason="provider_unavailable") from exc
        if lane in (ConnectionLane.CLAUDE_CODE_CLI, ConnectionLane.CODEX_CLI):
            return await self._cli(lane, system, prompt, cwd=cwd, mode=mode)
        if lane is ConnectionLane.CLAUDE_API:
            return await self._claude(system, prompt, model_override=model_override)
        return await self._openai(
            system,
            prompt,
            chatgpt_plan=lane is ConnectionLane.OPENAI_CHATGPT_PLAN,
            model_override=model_override,
        )

    async def _cli(
        self,
        lane: ConnectionLane,
        system: str,
        prompt: str,
        *,
        cwd: Path | None = None,
        mode: Literal["write_worktree", "read_only"] = "read_only",
    ) -> InferenceResult:
        from services.developer.providers import Providers

        cli = self.cli or Providers(
            Path(self.env.get("APRIL_HOSTED_CLI_DIR", str(Path.home() / ".april" / "cli")))
        )
        self.cli = cli
        name = "claude" if lane is ConnectionLane.CLAUDE_CODE_CLI else "codex"
        schema = {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
            "additionalProperties": False,
        }
        try:
            arguments = (name, system + "\n\n" + prompt, schema, threading.Event())
            if cwd is None:
                result = await asyncio.to_thread(cli.generate, *arguments)
            else:
                result = await asyncio.to_thread(cli.generate, *arguments, cwd=cwd, mode=mode)
        except Exception as exc:
            if str(exc) == "cli_cannot_sandbox":
                raise HostedInferenceError(
                    "The selected CLI cannot be restricted to this workflow.",
                    reason="cli_cannot_sandbox",
                ) from None
            raise HostedInferenceError(f"{name} CLI generation failed or was unavailable.") from exc
        answer = result.get("answer") if isinstance(result, dict) else None
        if not isinstance(answer, str):
            raise HostedInferenceError("CLI output must contain text.")
        _valid_text(answer, name="CLI output", limit=MAX_REPLY_CHARS)
        return InferenceResult(
            answer,
            Provider.CLAUDE if name == "claude" else Provider.OPENAI,
            lane,
            "official-cli",
            {"known": False},
        )

    async def _claude(
        self, system: str, prompt: str, *, model_override: str | None = None
    ) -> InferenceResult:
        key = self.env.get("ANTHROPIC_API_KEY", "")
        model = model_override or self.env.get("APRIL_CLAUDE_MODEL", "")
        if not self.paid_allowed or not key or not model:
            raise HostedInferenceError("Claude API billing/model is not authorized.")
        reservation = self._reserve_paid("claude_api")
        client = await self._client()
        try:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 2048,
                    "system": system,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            if response.status_code != 200 or len(response.content) > 512000:
                raise HostedInferenceError(
                    "Claude is unavailable or returned an invalid response.",
                    reason=(
                        "rate_limited" if response.status_code == 429 else "provider_unavailable"
                    ),
                )
            try:
                body = response.json()
                answer = "".join(
                    part["text"]
                    for part in body["content"]
                    if part.get("type") == "text" and isinstance(part.get("text"), str)
                )
                _valid_text(answer, name="Claude response", limit=MAX_REPLY_CHARS)
            except (KeyError, ValueError, TypeError) as exc:
                raise HostedInferenceError("Claude response schema was invalid.") from exc
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else {"known": False}
            self._record_usage("claude_api", reservation, usage)
            return InferenceResult(
                answer,
                Provider.CLAUDE,
                ConnectionLane.CLAUDE_API,
                model,
                usage,
            )
        except httpx.HTTPError as exc:
            raise HostedInferenceError(
                "Claude network error; task is preserved.", reason="provider_unavailable"
            ) from exc
        finally:
            if self.http is None:
                await client.aclose()

    async def chatgpt_models(self, *, force_refresh: bool = False) -> list[dict[str, str]]:
        token = await self.account.access_token()
        read_record = getattr(self.account, "read", None)
        record = read_record() if callable(read_record) else None
        subject = record.get("subject") if record is not None else None
        read_cache = getattr(self.account, "cached_models", None)
        if isinstance(subject, str) and subject:
            cached = read_cache(subject, now=time.monotonic()) if callable(read_cache) else None
            if cached is not None and not force_refresh:
                return cached
        client = await self._client()
        try:
            response = await client.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": "Bearer " + token},
            )
            if response.status_code != 200:
                event(
                    "chatgpt.models",
                    state="failed",
                    reason="http_status",
                    http_status=response.status_code,
                )
                raise HostedInferenceError(
                    "ChatGPT model discovery unavailable.", reason="model_discovery_failed"
                )
            if len(response.content) > MAX_CHATGPT_MODELS_BYTES:
                event("chatgpt.models", state="failed", reason="payload_too_large")
                raise HostedInferenceError(
                    "ChatGPT model discovery unavailable.", reason="payload_too_large"
                )
            try:
                payload = response.json()
            except (ValueError, json.JSONDecodeError) as exc:
                event("chatgpt.models", state="failed", reason="invalid_payload")
                raise HostedInferenceError(
                    "ChatGPT model discovery failed.", reason="model_discovery_failed"
                ) from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
                event("chatgpt.models", state="failed", reason="invalid_payload")
                raise HostedInferenceError(
                    "ChatGPT model discovery failed.", reason="model_discovery_failed"
                )
            models: list[dict[str, str]] = []
            for row in payload["models"]:
                if not isinstance(row, dict) or row.get("visibility") != "list":
                    continue
                slug = row.get("slug")
                if not isinstance(slug, str) or not slug:
                    continue
                display_name = row.get("display_name")
                label = display_name if isinstance(display_name, str) and display_name else slug
                models.append({"slug": slug, "display_name": label})
            if not models:
                event("chatgpt.models", state="failed", reason="empty_list")
                raise HostedInferenceError(
                    "ChatGPT model discovery failed.", reason="model_discovery_failed"
                )
            event(
                "chatgpt.models",
                state="success",
                count=len(models),
                size_bucket=_chatgpt_model_size_bucket(len(response.content)),
            )
            write_cache = getattr(self.account, "cache_models", None)
            if isinstance(subject, str) and subject and callable(write_cache):
                write_cache(
                    subject,
                    models,
                    expires_at=time.monotonic() + CHATGPT_MODEL_CACHE_SECONDS,
                )
            return models
        except httpx.HTTPError as exc:
            event("chatgpt.models", state="failed", reason="network_failed")
            raise HostedInferenceError(
                "ChatGPT model discovery failed.", reason="model_discovery_failed"
            ) from exc
        finally:
            if self.http is None:
                await client.aclose()

    async def _openai(
        self,
        system: str,
        prompt: str,
        *,
        chatgpt_plan: bool,
        model_override: str | None = None,
    ) -> InferenceResult:
        if chatgpt_plan:
            try:
                key = await self.account.access_token()
            except ChatGPTConnectionError as exc:
                raise HostedInferenceError(str(exc), reason="connection_required") from exc
            model = (
                model_override
                if model_override is not None
                else self.env.get("APRIL_CHATGPT_MODEL", "")
            )
            if not model and model_override is None:
                raise HostedInferenceError("Choose a ChatGPT model first.", reason="model_required")
            discovered = await self.chatgpt_models()
            permitted = {row["slug"] for row in discovered}
            if not model and discovered:
                model = discovered[0]["slug"]
            if not model:
                raise HostedInferenceError("Choose a ChatGPT model first.", reason="model_required")
            if model not in permitted:
                raise HostedInferenceError(
                    "Selected ChatGPT model unavailable to this account; "
                    "choose one from /hosted/chatgpt/models.",
                    reason="model_not_permitted",
                )
            lane = ConnectionLane.OPENAI_CHATGPT_PLAN
        else:
            if not self.paid_allowed:
                raise HostedInferenceError("OpenAI paid API is not authorized.")
            key = self.env.get("OPENAI_API_KEY", "")
            model = (
                model_override
                if model_override is not None
                else self.env.get("APRIL_OPENAI_MODEL", "")
            )
            if not key or not model:
                raise HostedInferenceError("OpenAI API credentials or model missing.")
            lane = ConnectionLane.OPENAI_API
        if not chatgpt_plan:
            self._reserve_paid("openai_api")
        client = await self._client()
        complete = False
        chunks: list[str] = []
        usage: dict[str, object] = {"known": False}
        try:
            async with client.stream(
                "POST",
                "https://api.openai.com/v1/responses",
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json={
                    "model": model,
                    "input": [{"role": "user", "content": system + "\n\n" + prompt}],
                    "store": False,
                    "stream": True,
                },
            ) as response:
                if response.status_code != 200:
                    raise HostedInferenceError(
                        "OpenAI is unavailable.",
                        reason=(
                            "rate_limited"
                            if response.status_code == 429
                            else "provider_unavailable"
                        ),
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except ValueError as exc:
                        raise HostedInferenceError("OpenAI returned malformed SSE.") from exc
                    kind = event.get("type")
                    if kind == "response.output_text.delta":
                        delta = event.get("delta")
                        if not isinstance(delta, str):
                            raise HostedInferenceError("OpenAI delta was invalid.")
                        chunks.append(delta)
                        if sum(len(part) for part in chunks) > MAX_REPLY_CHARS:
                            raise HostedInferenceError("OpenAI response exceeded APRIL's limit.")
                    elif kind == "response.completed":
                        complete = True
                        body = event.get("response", {})
                        if isinstance(body, dict) and isinstance(body.get("usage"), dict):
                            usage = body["usage"]
                    elif kind in {"response.failed", "response.incomplete", "error"}:
                        raise HostedInferenceError(
                            "OpenAI response failed or allowance exhausted; task is preserved."
                        )
            if not complete:
                raise HostedInferenceError("OpenAI stream ended without response.completed.")
            answer = "".join(chunks)
            _valid_text(answer, name="OpenAI response", limit=MAX_REPLY_CHARS)
            return InferenceResult(
                answer,
                Provider.OPENAI,
                lane,
                model,
                usage,
            )
        except httpx.HTTPError as exc:
            raise HostedInferenceError(
                "OpenAI network failure; task is preserved.", reason="provider_unavailable"
            ) from exc
        finally:
            if self.http is None:
                await client.aclose()

    async def free_helper(self, query: str) -> InferenceResult:
        """One explicit helper call to an operator-curated free-only pool.

        FreeLLMAPI's aggregate catalog is not a guaranteed quota or spending
        limit. The operator must first configure a free-only chain/keys and
        configure expected routed-via values; no auto-discovered model is trusted.
        """
        _valid_text(query, name="helper query", limit=MAX_PROMPT_CHARS)
        if self.env.get("APRIL_FREE_POOL_CONFIRMED") != "1":
            raise HostedInferenceError("FreeLLMAPI free-only pool has not been confirmed.")
        model = self.env.get("APRIL_FREE_MODEL", "")
        allowed = {
            value.strip()
            for value in self.env.get("APRIL_FREE_ALLOWED_ROUTES", "").split(",")
            if value.strip()
        }
        if not model or not allowed or not self.env.get("APRIL_FREE_LLM_KEY"):
            raise HostedInferenceError("FreeLLMAPI model, key or route allowlist is missing.")
        url = _free_endpoint(self.env.get("APRIL_FREE_LLM_URL", "http://127.0.0.1:3001/v1"))
        client = await self._client()
        try:
            response = await client.post(
                url + "/chat/completions",
                headers={"Authorization": "Bearer " + self.env["APRIL_FREE_LLM_KEY"]},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": query}],
                    "max_tokens": 512,
                    "stream": False,
                },
            )
            if response.status_code != 200 or len(response.content) > 150000:
                raise HostedInferenceError("FreeLLMAPI free route unavailable.")
            routed = response.headers.get("x-routed-via")
            if routed not in allowed:
                raise HostedInferenceError(
                    "FreeLLMAPI returned an unapproved routed provider; disable this profile."
                )
            body = response.json()
            content = body["choices"][0]["message"]["content"]
            _valid_text(content, name="free helper response", limit=MAX_REPLY_CHARS)
            return InferenceResult(
                content,
                "approved-free-helper",
                "freellmapi",
                model,
                body.get("usage") if isinstance(body.get("usage"), dict) else {"known": False},
                routed_via=routed,
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise HostedInferenceError("FreeLLMAPI helper request failed.") from exc
        finally:
            if self.http is None:
                await client.aclose()
