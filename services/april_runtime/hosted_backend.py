"""Hosted-only RuntimeBackend adapter: no local neural inference.

The legacy Core/agent orchestration still calls the typed runtime interface.
This adapter forwards every generation to TRI-TRIAG's explicitly authorized
providers, preserving existing agents/tools/memory while the hosted profile
is migrated into Core. A local inference model is never loaded.

Token counts are conservative, deterministic *estimates*, not provider tokens.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from april_common.errors import RuntimeUnavailableError
from services.april_runtime.backend import BackendHealth, GenerationResult, RuntimeBackend
from services.april_runtime.model_registry import ModelDefinition
from services.april_runtime.schemas import ChatMessage, ResponseFormat
from services.tri_triag.chatgpt_signin import ChatGPTAccount
from services.tri_triag.hosted_providers import HostedInferenceError, HostedProviders
from services.tri_triag.policy import Role


class HostedBackend(RuntimeBackend):
    """Keep the model-routing call shape, replace model execution entirely."""

    def __init__(
        self, providers: HostedProviders | None = None, *, allow_root_override: bool = False
    ) -> None:
        self.allow_root_override = allow_root_override
        self.providers = providers
        self.model: ModelDefinition | None = None
        self.last_usage: dict[str, object] = {}

    async def load(self, model: ModelDefinition) -> None:
        # This is a no-I/O contract handshake, not a model load.
        if model.adapter_path is not None or model.role == "embedding":
            raise RuntimeUnavailableError("Local adapters/embeddings are unavailable in hosted mode.")
        if model.backend != "hosted" and not self.allow_root_override:
            raise RuntimeUnavailableError("Hosted Runtime requires hosted role declarations.")
        self.model = model
        if self.providers is None:
            from april_common.settings import get_settings

            settings = get_settings()
            account = ChatGPTAccount(settings.home / "data" / "hosted" / "oauth")
            self.providers = HostedProviders(account=account)

    async def unload(self) -> None:
        self.model = None
        self.last_usage = {}

    def _role(self) -> Role:
        if self.model is None or self.providers is None:
            raise RuntimeUnavailableError("Hosted backend is not configured.")
        return Role.BACKEND if self.model.role == "coding" else Role.BRAIN

    async def generate(
        self, prompt: str, *, temperature: float,
        max_output_tokens: int, top_p: float | None = None,
        stop: list[str] | None = None, seed: int | None = None,
    ) -> GenerationResult:
        return await self.generate_messages(
            prompt, messages=[ChatMessage(role="user", content=prompt)],
            temperature=temperature, max_output_tokens=max_output_tokens,
            top_p=top_p, stop=stop, seed=seed,
        )

    async def generate_messages(
        self,
        prompt: str,
        *,
        messages: list[ChatMessage],
        temperature: float,
        max_output_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        seed: int | None = None,
        response_format: ResponseFormat | None = None,
        disable_thinking: bool = False,
        prompt_tokens: int | None = None,
    ) -> GenerationResult:
        del prompt, temperature, top_p, stop, seed, disable_thinking, prompt_tokens
        if self.providers is None:
            raise RuntimeUnavailableError("Hosted provider gateway is not configured.")
        role = self._role()
        system = (
            "You are APRIL's Claude brain. Respond accurately and respect "
            "the application's declared tool and data permissions."
        ) if role is Role.BRAIN else (
            "You are APRIL's OpenAI backend specialist. "
            "Propose safe, accurate code and never invent executed actions."
        )
        if response_format is not None and response_format.type == "json_object":
            system += " Reply with exactly one JSON object; no Markdown code fences."
            if response_format.json_schema is not None:
                system += " Respect this bounded JSON schema: " + json.dumps(
                    response_format.json_schema, separators=(",", ":")
                )
        # Avoid passing a rendered local-model chat template to the hosted API.
        # Preserve explicit message roles and keep untrusted tool output as data.
        history = "\n\n".join(
            f"[{entry.role.upper()}] {entry.content}" for entry in messages
        )
        if len(history) > 24000:
            history = history[-24000:]
        try:
            answer = await self.providers.generate(
                role=role, system=system, prompt=history,
            )
        except HostedInferenceError as exc:
            raise RuntimeUnavailableError(
                "Hosted provider unavailable or unauthorized; connection_required."
            ) from exc
        self.last_usage = dict(answer.usage)
        input_count = await self.count_tokens(history)
        output_count = await self.count_tokens(answer.content)
        return GenerationResult(
            text=answer.content,
            input_tokens=input_count,
            output_tokens=output_count,
        )

    def stream(
        self, prompt: str, *, temperature: float,
        max_output_tokens: int, top_p: float | None = None,
        stop: list[str] | None = None, seed: int | None = None,
    ) -> AsyncIterator[str]:
        return self.stream_messages(
            prompt, messages=[ChatMessage(role="user", content=prompt)],
            temperature=temperature, max_output_tokens=max_output_tokens,
            top_p=top_p, stop=stop, seed=seed,
        )

    async def stream_messages(
        self,
        prompt: str,
        *,
        messages: list[ChatMessage],
        temperature: float,
        max_output_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        seed: int | None = None,
        response_format: ResponseFormat | None = None,
        disable_thinking: bool = False,
        prompt_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        result = await self.generate_messages(
            prompt, messages=messages,
            temperature=temperature, max_output_tokens=max_output_tokens,
            top_p=top_p, stop=stop, seed=seed,
            response_format=response_format,
            disable_thinking=disable_thinking, prompt_tokens=prompt_tokens,
        )
        # The current gateway returns a verified complete response. This is
        # *chunked delivery*, not a claim of upstream incremental streaming.
        for index in range(0, len(result.text), 240):
            yield result.text[index : index + 240]

    async def tokenize(self, text: str) -> list[int]:
        # Conservative heuristic: bytes / 3, no tokenizer model or weights.
        return [0] * max(1, (len(text.encode("utf-8")) + 2) // 3)

    async def count_tokens(self, text: str) -> int:
        return max(1, (len(text.encode("utf-8")) + 2) // 3)

    async def health(self) -> BackendHealth:
        return BackendHealth(
            ok=True,
            message="Hosted provider adapter available; connection verified only per request.",
        )

    def capabilities(self) -> dict[str, object]:
        return {"streaming": True, "embeddings": False, "native_tools_forwarded": False}

    async def embed(self, text: str) -> list[float]:
        raise RuntimeUnavailableError("No local or server-hosted embedding model is allowed.")
