from __future__ import annotations

import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ModelRole = Literal[
    "brain",
    "router",
    "coding",
    "reading",
    "creative",
    "reasoning",
    "system_action",
    "embedding",
]
ModelState = Literal["unavailable", "unloaded", "loading", "loaded", "unloading", "error"]
FinishReason = Literal["stop", "length", "error", "cancelled"]

# Bounds applied to caller-supplied JSON schemas before they reach the low-level
# grammar compiler. They keep an untrusted request from handing llama.cpp an
# unbounded or pathologically nested document.
MAX_RESPONSE_FORMAT_SCHEMA_BYTES = 16_384
MAX_RESPONSE_FORMAT_SCHEMA_DEPTH = 24
# Keep repetition constraints bounded before a schema reaches a grammar
# compiler.  The grammar-safe application helper strips these constraints from
# model-facing schemas; this boundary also fails closed for untrusted callers.
MAX_RESPONSE_FORMAT_REPETITION = 16
MAX_EMBED_BATCH_ITEMS = 64
MAX_EMBED_ITEM_CHARACTERS = 8_192
MAX_EMBED_BATCH_CHARACTERS = 65_536


def _json_schema_depth(value: Any, depth: int = 0) -> int:
    if depth > MAX_RESPONSE_FORMAT_SCHEMA_DEPTH:
        return depth
    if isinstance(value, dict):
        children = value.values()
    elif isinstance(value, list):
        children = value  # type: ignore[assignment]
    else:
        return depth
    return max((_json_schema_depth(child, depth + 1) for child in children), default=depth)


def _json_schema_repetition_bound(value: Any) -> int | None:
    repetition_keys = {"maxLength", "minLength", "maxItems", "minItems"}
    if isinstance(value, dict):
        bounds = [
            child
            for key, child in value.items()
            if key in repetition_keys and isinstance(child, int) and not isinstance(child, bool)
        ]
        nested = [_json_schema_repetition_bound(child) for child in value.values()]
    elif isinstance(value, list):
        bounds = []
        nested = [_json_schema_repetition_bound(child) for child in value]
    else:
        return None
    values = [bound for bound in [*bounds, *nested] if bound is not None]
    return max(values, default=None)


class ResponseFormat(BaseModel):
    """Optional structured-output constraint for a chat generation.

    ``type="json_object"`` asks the backend to emit a single JSON object. When
    ``json_schema`` is supplied the backend constrains output to that JSON Schema
    where supported, degrading to prompt-plus-validation otherwise. The schema is
    size- and depth-limited so a caller cannot hand the grammar compiler an
    unbounded document.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["text", "json_object"] = "json_object"
    json_schema: dict[str, Any] | None = None

    @field_validator("json_schema")
    @classmethod
    def validate_json_schema(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return value
        try:
            encoded = json.dumps(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("json_schema must be JSON-serialisable") from exc
        if len(encoded.encode("utf-8")) > MAX_RESPONSE_FORMAT_SCHEMA_BYTES:
            raise ValueError(
                f"json_schema exceeds the {MAX_RESPONSE_FORMAT_SCHEMA_BYTES}-byte limit"
            )
        if _json_schema_depth(value) > MAX_RESPONSE_FORMAT_SCHEMA_DEPTH:
            raise ValueError("json_schema nesting is too deep")
        repetition_bound = _json_schema_repetition_bound(value)
        if repetition_bound is not None and repetition_bound > MAX_RESPONSE_FORMAT_REPETITION:
            raise ValueError(
                f"json_schema repetition bound {repetition_bound} exceeds the grammar-safe limit"
            )
        return value


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1)


class GenerationOptions(BaseModel):
    temperature: float | None = None
    max_output_tokens: int | None = None
    top_p: float | None = None
    stop: list[str] = Field(default_factory=list)
    seed: int | None = None
    # Request-scoped Qwen3 control. It is rendered as ``/no_think`` for Qwen
    # handlers; it is never passed as an unsupported llama-cpp keyword.
    enable_thinking: bool | None = None

    @field_validator("temperature")
    @classmethod
    def validate_temperature(cls, value: float | None) -> float | None:
        if value is not None and not 0 <= value <= 2:
            raise ValueError("temperature must be between 0 and 2")
        return value

    @field_validator("max_output_tokens")
    @classmethod
    def validate_max_output_tokens(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("max_output_tokens must be positive")
        return value

    @field_validator("top_p")
    @classmethod
    def validate_top_p(cls, value: float | None) -> float | None:
        if value is not None and not 0 < value <= 1:
            raise ValueError("top_p must be between 0 and 1")
        return value


class ChatRequest(BaseModel):
    model_id: str
    messages: list[ChatMessage]
    options: GenerationOptions = Field(default_factory=GenerationOptions)
    response_format: ResponseFormat | None = None
    # llama.cpp applies this in place when the loaded backend supports the
    # thread setter; a cold load uses the capped value.
    generation_threads: int | None = Field(default=None, ge=1, le=256)
    request_id: str | None = None
    turn_origin: Literal["text", "voice"] | None = None
    voice_brain: Literal["auto", "openai_chatgpt_plan", "codex_cli"] | None = None


class TokenCountRequest(BaseModel):
    model_id: str
    messages: list[ChatMessage] = Field(min_length=1)
    request_id: str | None = None


class TokenCountResponse(BaseModel):
    request_id: str
    model_id: str
    token_count: int = Field(ge=0)


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    timing: dict[str, Any] | None = None


class ChatResponse(BaseModel):
    request_id: str
    model_id: str
    content: str
    finish_reason: FinishReason = "stop"
    usage: Usage
    context_truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class LoadModelRequest(BaseModel):
    model_id: str
    generation_threads: int | None = Field(default=None, ge=1, le=256)
    request_id: str | None = None


class ModelOperationResponse(BaseModel):
    request_id: str
    model_id: str
    state: ModelState
    message: str
    generation_threads: int | None = None


class CandidateRuntimeRequest(BaseModel):
    """Safe, hash-bound request for an isolated candidate instance."""

    model_id: str
    candidate_id: str
    adapter_path: str
    adapter_sha256: str
    configuration_sha256: str
    instance_id: str | None = None
    load: bool = True
    request_id: str | None = None


class CandidateRuntimeResponse(BaseModel):
    request_id: str
    instance_id: str
    model_id: str
    candidate_id: str
    base_model_sha256: str
    adapter_sha256: str
    configuration_sha256: str
    state: ModelState
    integrity_state: Literal["verified", "mismatch", "unknown"]
    message: str


class ModelInfo(BaseModel):
    id: str
    name: str
    role: ModelRole
    backend: str
    artifact_kind: Literal["gguf_file", "colibri_model_directory", "none"] = "gguf_file"
    artifact_fingerprint: str | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)
    path: str
    state: ModelState
    keep_loaded: bool
    context_size: int
    temperature: float
    max_output_tokens: int
    last_used_at: str | None = None
    load_error: str | None = None
    generations: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    missing_path: bool = False
    active_requests: int = 0
    generation_errors: int = 0
    recent_latency_ms: float | None = None
    recent_tokens_per_second: float | None = None
    loaded_at: str | None = None
    unloaded_at: str | None = None
    load_duration_ms: float | None = None
    idle_unload_seconds: float | None = None
    priority: int = 0
    threads: int | None = None
    threads_batch: int | None = None
    flash_attn: bool | None = None
    prefix_cache_mb: int | None = None
    prefix_cache_min_tokens: int | None = None
    prefix_cache: dict[str, Any] | None = None
    n_batch: int | None = None
    n_ubatch: int | None = None
    n_gpu_layers: int | None = None
    use_mmap: bool | None = None
    use_mlock: bool | None = None
    model_instance_id: str | None = None
    base_model_id: str | None = None
    candidate_id: str | None = None
    base_model_sha256: str | None = None
    adapter_sha256: str | None = None
    configuration_sha256: str | None = None


class RuntimeHealth(BaseModel):
    status: Literal["ok", "degraded"]
    backend: str
    # True when the backend is the deterministic fake runtime. In that mode a
    # missing GGUF path is informational (still listed in ``missing_models``) and
    # does not degrade health, because the fake backend needs no model files.
    # This is never True for a real backend, so it cannot mask real-model
    # readiness.
    simulated: bool = False
    models: list[ModelInfo]
    missing_models: list[str] = Field(default_factory=list)
    request_id: str
    loaded_model_count: int = 0
    active_requests: int = 0
    generation_error_count: int = 0
    embedding_model_id: str | None = None
    batch_embedding_supported: bool = True
    batch_embedding_max_items: int = MAX_EMBED_BATCH_ITEMS
    lifecycle_policy: dict[str, Any] = Field(default_factory=dict)
    process_rss_bytes: int | None = None
    process_peak_rss_bytes: int | None = None
    process_memory_estimated: bool = True
    lora_isolated_candidate_supported: bool = False
    baseline_model_instance: str | None = None
    candidate_instances: list[dict[str, Any]] = Field(default_factory=list)
    candidate_integrity_state: str = "unknown"
    prefix_cache: dict[str, Any] | None = None
    perf_profile: str | None = None
    rollout_state: str = "unknown"
    rollback_required: bool = False


class EmbedRequest(BaseModel):
    text: str = Field(min_length=1)
    model_id: str | None = None
    request_id: str | None = None


class EmbedResponse(BaseModel):
    request_id: str
    model_id: str
    dimensions: int
    embedding: list[float]


class EmbedBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texts: list[str] = Field(min_length=1, max_length=MAX_EMBED_BATCH_ITEMS)
    model_id: str | None = None
    request_id: str | None = None

    @field_validator("texts")
    @classmethod
    def validate_texts(cls, value: list[str]) -> list[str]:
        if any(not text for text in value):
            raise ValueError("embedding batch items must not be empty")
        if any(len(text) > MAX_EMBED_ITEM_CHARACTERS for text in value):
            raise ValueError(
                f"embedding batch items must be at most {MAX_EMBED_ITEM_CHARACTERS} characters"
            )
        if sum(len(text) for text in value) > MAX_EMBED_BATCH_CHARACTERS:
            raise ValueError(
                f"embedding batch must be at most {MAX_EMBED_BATCH_CHARACTERS} characters"
            )
        return value


class EmbedBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    model_id: str
    count: int = Field(ge=1, le=MAX_EMBED_BATCH_ITEMS)
    dimensions: int = Field(ge=1)
    embeddings: list[list[float]]
    item_indices: list[int]

    @model_validator(mode="after")
    def validate_matrix(self) -> EmbedBatchResponse:
        if len(self.embeddings) != self.count or len(self.item_indices) != self.count:
            raise ValueError("embedding batch response count does not match its matrix")
        if self.item_indices != list(range(self.count)):
            raise ValueError("embedding batch response order is invalid")
        if any(len(vector) != self.dimensions for vector in self.embeddings):
            raise ValueError("embedding batch response dimensions are inconsistent")
        if any(not math.isfinite(value) for vector in self.embeddings for value in vector):
            raise ValueError("embedding batch response contains non-finite values")
        return self


class StreamEvent(BaseModel):
    request_id: str
    event: Literal["meta", "token", "usage", "done", "error"]
    timestamp: str
    model_id: str
    payload: dict[str, Any]


class ErrorResponse(BaseModel):
    error: dict[str, Any]
