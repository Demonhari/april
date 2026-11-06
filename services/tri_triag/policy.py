"""Deterministic, fail-closed role selection for APRIL's hosted TRI-TRIAG design.

A model cannot grant itself permission by changing its assigned role. Routing
is deliberately independent of provider credentials, subprocess invocations,
model discovery and ChatGPT browser interactions. The execution layer must
still enforce task scope, tool approval and allowed data destinations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class WorkKind(StrEnum):
    CHAT = "chat"
    RESEARCH = "research"
    FRONTEND = "frontend"
    BACKEND = "backend"
    FULLSTACK = "fullstack"


class Provider(StrEnum):
    CLAUDE = "claude"
    OPENAI = "openai"


class Role(StrEnum):
    BRAIN = "brain"
    FRONTEND = "frontend"
    BACKEND = "backend"
    SECOND_OPINION = "second_opinion"


class ConnectionLane(StrEnum):
    """Known external inference/authentication lanes, not model identities.

    A ChatGPT chat tab is *not* an API. OPENAI_CHATGPT_PLAN denotes only the
    officially authorized Sign in with ChatGPT Responses API connection.
    """

    CLAUDE_API = "claude_api"
    CLAUDE_CODE_CLI = "claude_code_cli"
    OPENAI_CHATGPT_PLAN = "openai_chatgpt_plan"
    OPENAI_API = "openai_api"
    CODEX_CLI = "codex_cli"


class ConnectionUnavailable(RuntimeError):
    """No explicitly authorized and suitable lane is configured."""


@dataclass(frozen=True, slots=True)
class TriagePlan:
    """Provider ownership and deterministic verification requirements.

    Role assignments do not imply that a provider call is always necessary:
    the trusted coordinator can reuse a current decision or a verified tool
    receipt. A second opinion is opt-in; it is never an unconditional fan-out.
    """

    kind: WorkKind
    brain: Provider
    frontend: Provider | None
    backend: Provider | None
    second_opinion: Provider | None
    deterministic_verification: bool


def assign_tri_triag(kind: WorkKind, *, second_opinion: bool = False) -> TriagePlan:
    """Always assign Claude as coordinator and frontend, OpenAI as backend.

    An independent opinion comes from OpenAI when Claude owns the work;
    when OpenAI already owns the backend, Claude provides the cross-check.
    No inference is required for the deterministic verifier itself.
    """

    if not isinstance(kind, WorkKind):
        raise TypeError("kind must be a WorkKind")
    if not isinstance(second_opinion, bool):
        raise TypeError("second_opinion must be boolean")

    frontend = Provider.CLAUDE if kind in (WorkKind.FRONTEND, WorkKind.FULLSTACK) else None
    backend = Provider.OPENAI if kind in (WorkKind.BACKEND, WorkKind.FULLSTACK) else None
    independent = (Provider.CLAUDE if backend else Provider.OPENAI) if second_opinion else None
    return TriagePlan(
        kind=kind,
        brain=Provider.CLAUDE,
        frontend=frontend,
        backend=backend,
        second_opinion=independent,
        deterministic_verification=kind is not WorkKind.CHAT,
    )


def choose_connection(
    role: Role,
    available: Iterable[ConnectionLane],
    *,
    development_task: bool = False,
    paid_api_authorized: bool = False,
    second_opinion_provider: Provider = Provider.OPENAI,
    owner_subscription_lane: ConnectionLane | None = None,
) -> ConnectionLane:
    """Choose an already-authorized connection without silent paid fallback.

    'available' means credentials, consent and quota were separately verified
    by the runtime; this function never infers them from a subscription name.
    General Claude brain routing uses the direct API. Unmodified personal CLI
    routing is supported for explicitly selected developer tasks only. A
    ChatGPT-plan lane is a scoped OAuth Responses API, not browser automation.
    An explicit owner-pinned subscription lane (voice brain) may serve any
    role; it is never substituted.
    """

    if not isinstance(role, Role):
        raise TypeError("role must be a Role")
    if not isinstance(development_task, bool) or not isinstance(paid_api_authorized, bool):
        raise TypeError("connection policy flags must be booleans")
    if not isinstance(second_opinion_provider, Provider):
        raise TypeError("second_opinion_provider must be Provider")
    if owner_subscription_lane is not None and (
        not isinstance(owner_subscription_lane, ConnectionLane)
        or owner_subscription_lane
        not in {ConnectionLane.OPENAI_CHATGPT_PLAN, ConnectionLane.CODEX_CLI}
    ):
        raise ValueError("owner_subscription_lane must be ChatGPT plan or Codex CLI")
    lanes = set(available)
    if not all(isinstance(lane, ConnectionLane) for lane in lanes):
        raise TypeError("available contains an unknown lane")

    if owner_subscription_lane is not None:
        if owner_subscription_lane in lanes:
            return owner_subscription_lane
        raise ConnectionUnavailable(
            f"No approved, eligible connection for {role.value}; task must pause. "
            "No ChatGPT browser scraping or automatic paid API fallback is permitted."
        )

    preferred: tuple[ConnectionLane, ...]
    if role is Role.BRAIN or role is Role.FRONTEND:
        preferred = (
            (ConnectionLane.CLAUDE_CODE_CLI, ConnectionLane.CLAUDE_API)
            if development_task
            else (ConnectionLane.CLAUDE_API,)
        )
    elif role is Role.BACKEND:
        preferred = (
            (
                ConnectionLane.CODEX_CLI,
                ConnectionLane.OPENAI_CHATGPT_PLAN,
                ConnectionLane.OPENAI_API,
            )
            if development_task
            else (ConnectionLane.OPENAI_CHATGPT_PLAN, ConnectionLane.OPENAI_API)
        )
    elif second_opinion_provider is Provider.CLAUDE:
        preferred = (
            (ConnectionLane.CLAUDE_CODE_CLI, ConnectionLane.CLAUDE_API)
            if development_task
            else (ConnectionLane.CLAUDE_API,)
        )
    else:
        preferred = (ConnectionLane.OPENAI_CHATGPT_PLAN, ConnectionLane.OPENAI_API)

    paid = {ConnectionLane.CLAUDE_API, ConnectionLane.OPENAI_API}
    for lane in preferred:
        if lane in lanes and (paid_api_authorized or lane not in paid):
            return lane

    raise ConnectionUnavailable(
        f"No approved, eligible connection for {role.value}; task must pause. "
        "No ChatGPT browser scraping or automatic paid API fallback is permitted."
    )
