from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents.schemas import AgentResult
from services.brain.task_contract import TaskContract


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=50_000)
    conversation_id: str | None = None
    project_id: str | None = None
    repo_path: str | None = None
    mode: Literal["standard", "deep", "council"] = "standard"
    origin: Literal["text", "voice"] = "text"
    voice_brain: Literal["auto", "openai_chatgpt_plan", "codex_cli"] = "openai_chatgpt_plan"
    # Repository the owner picked for this conversation (drawer → Repos).
    repo: dict[str, Any] | None = None


class ChatResponse(BaseModel):
    request_id: str
    result: AgentResult


class AgentRunOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    structured: bool = True


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str
    message: str = Field(min_length=1, max_length=50_000)
    conversation_id: str | None = None
    project_id: str | None = None
    repo_path: str | None = None
    options: AgentRunOptions = Field(default_factory=AgentRunOptions)
    task_contract: TaskContract | None = None


class ToolApprovalAction(BaseModel):
    approval_id: str
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class ToolRequestEnvelope(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    agent: str = "general_agent"


class MemorySearchResponse(BaseModel):
    results: list[dict[str, Any]]


class MemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=10_000)
    # v2 governed memory kinds; "project" and "note" are legacy v1 aliases kept
    # so existing clients keep working (stored as-is, still retrievable).
    memory_type: Literal[
        "fact",
        "preference",
        "correction",
        "project_state",
        "skill_note",
        "relationship",
        "open_loop",
        "project",
        "note",
    ] = "fact"
    project_id: str | None = None
    source_conversation_id: str | None = None
    reason: str = Field(min_length=1, max_length=500)
    sensitive: bool = False


class WakeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["voice", "terminal", "desktop", "hotkey", "socket"]
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    # ``transcript`` is accepted as a payload alias for ``text`` (v2 senders);
    # conflicting values are rejected during validation.
    text: str | None = Field(default=None, min_length=1, max_length=50_000)
    reason: str | None = Field(default=None, max_length=200)
    # Optional v2 fields; older clients omit them and behaviour is unchanged.
    captured_at: str | None = Field(default=None, max_length=64)
    session_hint: str | None = Field(default=None, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def _accept_transcript_alias(cls, payload: object) -> object:
        from services.wake.schemas import normalize_transcript_alias

        return normalize_transcript_alias(payload)


class SessionAttachRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["voice", "terminal", "desktop", "hotkey", "socket"] = "terminal"


class WakeMuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    muted: bool


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: Literal["good", "bad"]
    reason: str | None = Field(default=None, max_length=2_000)
    conversation_id: str | None = None
    agent_run_id: str | None = None


class PlaybookRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str | None = None
    project_id: str | None = None


class PlaybookResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str = Field(min_length=1, max_length=128)


class EvolutionRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str
    version: int = Field(ge=1)


class AdapterActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=128)
    adapter_path: str = Field(min_length=1, max_length=2_000)
    evidence_path: str | None = Field(default=None, max_length=2_000)
    verification_report_path: str | None = Field(default=None, max_length=2_000)


class AdapterRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=128)
    version: int | None = Field(default=None, ge=1)


# Eval case ids are content digests assigned at staging time. The strict
# pattern (no separators, no dots) makes path traversal unrepresentable.
_EVAL_CASE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


class EvalPromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=64, pattern=_EVAL_CASE_ID_PATTERN)
    # The reviewer supplies the expected behaviour; it is never model-invented.
    expected_behavior: str = Field(min_length=1, max_length=4_000)


class EvalRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=64, pattern=_EVAL_CASE_ID_PATTERN)
    reason: str = Field(min_length=1, max_length=2_000)


class DatasetExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class OverlayApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str = Field(min_length=1, max_length=64)
    content_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class ProjectCreateRequest(BaseModel):
    path: str
    name: str | None = None


class DocumentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str


class ReminderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=500)
    due_at: str | None = None


class HealthResponse(BaseModel):
    status: str
    database: dict[str, Any]
    vector_index: dict[str, Any]
    voice: dict[str, Any]
    runtime_url: str
