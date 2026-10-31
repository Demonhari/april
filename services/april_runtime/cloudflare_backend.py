from __future__ import annotations

import base64
import io
import json
import math
import wave
from collections.abc import AsyncIterator
from typing import Any

import httpx

from april_common.errors import RuntimeUnavailableError
from services.april_runtime.backend import BackendHealth, GenerationResult, RuntimeBackend
from services.april_runtime.model_registry import ModelDefinition
from services.april_runtime.schemas import ChatMessage, ResponseFormat
from services.cloud.config import CloudConfig, load_cloud_config
from services.cloud.secrets import EncryptedSecretStore
from services.cloud.store import ControlStore

# Reviewed free-eligible models only. No remote registry or paid-provider fallback.
# Neurons per million tokens; use conservative higher rounded figures.
TEXT_MODELS = {
    "@cf/qwen/qwen3-30b-a3b-fp8": (4700.0, 31000.0),
}
SPEECH_MODEL = "@cf/openai/whisper-large-v3-turbo"


class CloudflareClient:
    def __init__(
        self,
        config: CloudConfig,
        token: str,
        store: ControlStore,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        config.require_enabled()
        self.config, self.token, self.store, self.transport = config, token, store, transport

    @classmethod
    def configured(cls) -> CloudflareClient:
        cfg = load_cloud_config()
        return cls(
            cfg,
            EncryptedSecretStore.from_environment().require("cloudflare-api-token"),
            ControlStore(cfg.database),
        )

    async def request(
        self, model: str, payload: dict[str, Any], *, category: str, estimate: float
    ) -> tuple[Any, str]:
        if model not in TEXT_MODELS and model != SPEECH_MODEL:
            raise RuntimeUnavailableError("Unreviewed/paid models are disabled")
        limit = self.config.text_neurons if category == "text" else self.config.voice_neurons
        try:
            reservation = self.store.reserve(category, max(1, estimate), limit)
        except ValueError as exc:
            raise RuntimeUnavailableError(str(exc)) from exc
        # Reserve before network I/O. On timeout/malformed responses keep the
        # reservation: the provider might have performed/billed the work.
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.config.cloudflare_account_id}/ai/run/{model}"
        try:
            async with (
                httpx.AsyncClient(
                    timeout=90, follow_redirects=False, trust_env=False, transport=self.transport
                ) as client,
                client.stream(
                    "POST", url, json=payload, headers={"Authorization": "Bearer " + self.token}
                ) as response,
            ):
                if response.status_code != 200:
                    raise RuntimeUnavailableError(
                        f"Workers AI unavailable (HTTP {response.status_code}); no paid fallback"
                    )
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 2_000_000:
                        raise RuntimeUnavailableError("Provider response exceeds the safety limit")
            result = json.loads(data)
            if result.get("success") is not True or "result" not in result:
                raise RuntimeUnavailableError("Workers AI returned an unsuccessful response")
            return result["result"], reservation
        except httpx.HTTPError as exc:
            raise RuntimeUnavailableError(
                "Workers AI network failure; reservation retained"
            ) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeUnavailableError("Workers AI returned malformed data") from exc

    async def transcribe(self, audio: bytes) -> str:
        if len(audio) > 1_000_000:
            raise ValueError("Maximum audio upload is 1 MB")
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                if (
                    wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or wav.getframerate() != 16000
                ):
                    raise ValueError("Use 16 kHz mono PCM16 WAV audio")
                seconds = wav.getnframes() / 16000
                if not 0.2 <= seconds <= 30:
                    raise ValueError("Audio duration must be 0.2..30 seconds")
                pcm = wav.readframes(wav.getnframes())
                if len(pcm) != wav.getnframes() * 2:
                    raise ValueError("Truncated WAV payload")
        except (wave.Error, EOFError) as exc:
            raise ValueError("Invalid WAV audio") from exc
        # Rounded conservatively above the published rate, shared voice budget.
        amount = math.ceil(seconds * 0.9 + 1)
        result, reservation = await self.request(
            SPEECH_MODEL,
            {"audio": base64.b64encode(audio).decode(), "task": "transcribe", "vad_filter": True},
            category="voice",
            estimate=amount,
        )
        text = result.get("text") if isinstance(result, dict) else None
        if not isinstance(text, str) or len(text) > 16000:
            raise RuntimeUnavailableError("Speech provider did not return a bounded transcript")
        # Audio duration is measured locally; rounded estimate is retained.
        self.store.settle(reservation, amount)
        return text


class CloudflareBackend(RuntimeBackend):
    def __init__(self, client: CloudflareClient | None = None):
        self.client = client
        self.model: ModelDefinition | None = None

    async def load(self, model: ModelDefinition) -> None:
        if (
            model.name not in TEXT_MODELS
            or model.adapter_path is not None
            or model.role == "embedding"
        ):
            raise RuntimeUnavailableError("Unsupported cloud model, adapter, or embedding role")
        self.client = self.client or CloudflareClient.configured()
        self.model = model

    async def unload(self) -> None:
        self.model = None

    async def generate(
        self,
        prompt: str,
        *,
        temperature: float,
        max_output_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        seed: int | None = None,
    ) -> GenerationResult:
        return await self.generate_messages(
            prompt,
            messages=[ChatMessage(role="user", content=prompt)],
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            top_p=top_p,
            stop=stop,
            seed=seed,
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
        del prompt, prompt_tokens
        if self.model is None or self.client is None:
            raise RuntimeUnavailableError("Cloud backend is not loaded")
        if not 1 <= max_output_tokens <= 4096:
            raise RuntimeUnavailableError("Cloud output cap must be 1..4096 tokens")
        rows = [m.model_dump(exclude_none=True) for m in messages]
        if disable_thinking:
            # Qwen's documented request-scoped text control; never an arbitrary provider parameter.
            for row in reversed(rows):
                if row["role"] == "user":
                    row["content"] += "\n/no_think"
                    break
        count = sum(len(str(row["content"]).encode()) + 32 for row in rows)
        rate_in, rate_out = TEXT_MODELS[self.model.name]
        payload: dict[str, Any] = {
            "messages": rows,
            "max_tokens": max_output_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if top_p is not None:
            payload["top_p"] = top_p
        if stop:
            payload["stop"] = stop
        if seed is not None:
            payload["seed"] = seed
        if response_format is not None and response_format.type == "json_object":
            if response_format.json_schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": response_format.json_schema,
                }
                count += len(json.dumps(response_format.json_schema).encode())
            else:
                payload["response_format"] = {"type": "json_object"}
        if count + max_output_tokens > 32000:
            raise RuntimeUnavailableError("Conservative cloud context budget exceeded")
        # Pessimistic byte-based token bound; never advertise it as exact tokenization.
        estimated = (count * rate_in + max_output_tokens * rate_out) / 1_000_000
        result, reservation = await self.client.request(
            self.model.name, payload, category="text", estimate=estimated
        )
        if not isinstance(result, dict):
            raise RuntimeUnavailableError("Invalid text response")
        text = result.get("response")
        if isinstance(text, dict) and response_format is not None:
            text = json.dumps(text, ensure_ascii=False, allow_nan=False)
        finish = "stop"
        if (
            not isinstance(text, str)
            and isinstance(result.get("choices"), list)
            and result["choices"]
        ):
            choice = result["choices"][0]
            text = choice.get("message", {}).get("content")
            finish = choice.get("finish_reason", "stop")
        if not isinstance(text, str) or len(text.encode()) > 65536:
            raise RuntimeUnavailableError("Provider did not return bounded response text")
        usage = result.get("usage") or {}
        if all(
            isinstance(usage.get(k), int) and usage[k] >= 0
            for k in ("prompt_tokens", "completion_tokens")
        ):
            inp, out = usage["prompt_tokens"], usage["completion_tokens"]
            self.client.store.settle(reservation, (inp * rate_in + out * rate_out) / 1_000_000)
        else:
            inp, out = count, len(text.encode())
        return GenerationResult(
            text=text,
            input_tokens=inp,
            output_tokens=out,
            finish_reason="length" if finish == "length" else "stop",
        )

    async def stream(
        self,
        prompt: str,
        *,
        temperature: float,
        max_output_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        seed: int | None = None,
    ) -> AsyncIterator[str]:
        result = await self.generate(
            prompt,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            top_p=top_p,
            stop=stop,
            seed=seed,
        )
        yield result.text

    async def stream_messages(self, prompt: str, **kwargs: Any) -> AsyncIterator[str]:
        # Buffered transport is intentional; do not claim live token streaming.
        result = await self.generate_messages(prompt, **kwargs)
        yield result.text

    async def tokenize(self, text: str) -> list[int]:
        return list(text.encode())

    def capabilities(self) -> dict[str, object]:
        return {
            "streaming": False,
            "buffered_stream_compatibility": True,
            "embeddings": False,
            "native_tools_forwarded": False,
            "token_count_kind": "conservative_utf8_byte_bound",
        }

    async def health(self) -> BackendHealth:
        return BackendHealth(
            ok=self.model is not None,
            message="Configured; live provider health is proven only by a real request",
        )
