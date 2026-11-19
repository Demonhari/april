"""Hosted-only RuntimeBackend adapter: no local neural inference.

The legacy Core/agent orchestration still calls the typed runtime interface.
This adapter forwards every generation to TRI-TRIAG's explicitly authorized
providers, preserving existing agents/tools/memory while the hosted profile
is migrated into Core. A local inference model is never loaded.

Token counts are conservative, deterministic *estimates*, not provider tokens.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from april_common.diagnostics import event
from april_common.errors import RuntimeUnavailableError
from services.april_runtime.backend import BackendHealth, GenerationResult, RuntimeBackend
from services.april_runtime.model_registry import ModelDefinition
from services.april_runtime.schemas import ChatMessage, ResponseFormat
from services.brain.config import (
    BrainConfigError,
    BrainConfigStore,
    default_config,
    permitted_model_slugs,
)
from services.brain.engine import WorkflowRunError, run_workflow
from services.brain.github_context import DISABLED_NOTICE, GitHubContext
from services.brain.router import route_turn
from services.brain.usage import UsageStore
from services.tri_triag.chatgpt_signin import ChatGPTAccount
from services.tri_triag.hosted_providers import (
    MAX_PROMPT_CHARS,
    HostedInferenceError,
    HostedProviders,
)
from services.tri_triag.policy import ConnectionLane, Role

EVERYDAY_UNAVAILABLE_MESSAGE = "Your Everyday brain (ChatGPT) isn't available right now."
_ROLE_UNAVAILABLE_MESSAGES = {
    "everyday": EVERYDAY_UNAVAILABLE_MESSAGE,
    "deep_thinker": "Your Deep thinker brain isn't available right now.",
    "coder": "Your Coding worker isn't available right now.",
    "reviewer": "Your Reviewer isn't available right now.",
}
_FALLBACK_NOTICES = {
    "openai_chatgpt_plan": "Using ChatGPT as your fallback.",
    "claude_api": "Using Claude as your fallback.",
    "openai_api": "Using OpenAI as your fallback.",
    "codex_cli": "Using Codex as your fallback.",
    "claude_code_cli": "Using Claude Code as your fallback.",
}


def _build_github_context(home: Path) -> GitHubContext:
    from services.brain.github_catalog import GitHubCatalog

    return GitHubContext(GitHubCatalog(home))


# The factory is a module-level seam for isolated tests. Each APRIL home gets
# its own owner-private catalog and context instance.
_github_context_factory: Callable[[Path], Callable[[str, str], str]] = _build_github_context
_github_contexts: dict[Path, Callable[[str, str], str]] = {}
_github_context_lock = threading.Lock()


def _github_context_for_home(home: Path) -> Callable[[str, str], str]:
    key = home.expanduser().resolve(strict=False)
    with _github_context_lock:
        context = _github_contexts.get(key)
        if context is None:
            context = _github_context_factory(key)
            _github_contexts[key] = context
        return context


def _github_kind(result: str) -> str:
    if "Matched repositories:" in result:
        return "multiple"
    if "Repository:" in result:
        return "single"
    return "catalog"


def _github_size_bucket(size: int) -> str:
    if size <= 0:
        return "0"
    if size <= 1000:
        return "1-1000"
    if size <= 5000:
        return "1001-5000"
    return "5001+"


def _brain_config(providers: HostedProviders) -> Any:
    home_value = providers.env.get("APRIL_HOME")
    if not home_value:
        return default_config()
    home = Path(home_value)
    models: list[dict[str, str]] | None = None
    try:
        record = providers.account.read()
        subject = record.get("subject") if record is not None else None
        if isinstance(subject, str) and subject:
            import time

            models = providers.account.cached_models(subject, now=time.monotonic())
    except Exception:
        models = None
    store = BrainConfigStore(
        home,
        database_path=home / "data" / "april.db",
        paid_authorized=providers.paid_allowed,
        available_chatgpt_models=permitted_model_slugs(models),
    )
    try:
        return store.load()
    except BrainConfigError as exc:
        reason = (
            exc.errors[0].code
            if exc.errors and exc.errors[0].code in {"paid_consent_required"}
            else "provider_unavailable"
        )
        raise RuntimeUnavailableError(EVERYDAY_UNAVAILABLE_MESSAGE, {"reason": reason}) from exc


def _refresh_personal_mac_provider_config(providers: HostedProviders) -> None:
    """Reload owner credential changes without restarting the native app.

    Keychain failures remove stale secrets, never reuse old provider credentials.
    Only the Mac-managed runtime uses this refresh; injected tests and hosted
    compatibility servers preserve their explicitly supplied environments.
    """
    from april_common.credentials import (
        CredentialKey,
        CredentialStoreError,
        select_credential_store,
    )
    from april_common.settings import get_settings
    from services.memory.database import connect_sqlite

    settings = get_settings()
    for variable in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "APRIL_FREE_LLM_KEY",
        "APRIL_MAX_SINGLE_PAID_REQUEST_USD",
    ):
        providers.env.pop(variable, None)
    try:
        store = select_credential_store(
            backend=settings.security.credential_store,
            environment=settings.environment,
            repository_root=settings.home,
            file_path=settings.security.credential_file_path,
        )
        for key, variable in (
            (CredentialKey.CLAUDE_API_KEY, "ANTHROPIC_API_KEY"),
            (CredentialKey.OPENAI_API_KEY, "OPENAI_API_KEY"),
            (CredentialKey.FREE_HELPER_KEY, "APRIL_FREE_LLM_KEY"),
        ):
            value = store.get(key)
            if value:
                providers.env[variable] = value
    except CredentialStoreError:
        pass
    if not settings.database_path.is_file():
        return
    try:
        with connect_sqlite(settings.database_path) as connection:
            for setting_key, variable in (
                (
                    "assistant.usage.max_single_paid_request_usd",
                    "APRIL_MAX_SINGLE_PAID_REQUEST_USD",
                ),
            ):
                row = connection.execute(
                    "SELECT value FROM scheduler_state WHERE key=?", (setting_key,)
                ).fetchone()
                if row and row[0]:
                    providers.env[variable] = str(row[0])
    except Exception:
        # An unavailable/migrating database must not resurrect stale values.
        pass


class HostedBackend(RuntimeBackend):
    """Keep the model-routing call shape, replace model execution entirely."""

    def __init__(
        self,
        providers: HostedProviders | None = None,
        *,
        allow_root_override: bool = False,
        github_context: Callable[[str, str], str] | None = None,
    ) -> None:
        self.allow_root_override = allow_root_override
        self._managed_providers = providers is None
        self.providers = providers
        self.model: ModelDefinition | None = None
        self.last_usage: dict[str, object] = {}
        self.last_metadata: dict[str, object] = {}
        self._injected_github_context = github_context

    async def load(self, model: ModelDefinition) -> None:
        # This is a no-I/O contract handshake, not a model load.
        if model.adapter_path is not None or model.role == "embedding":
            raise RuntimeUnavailableError(
                "Local adapters/embeddings are unavailable in hosted mode."
            )
        if model.backend != "hosted" and not self.allow_root_override:
            raise RuntimeUnavailableError("Hosted Runtime requires hosted role declarations.")
        self.model = model
        if self.providers is None:
            import os

            from april_common.credentials import (
                CredentialKey,
                CredentialStoreError,
                select_credential_store,
            )
            from april_common.settings import get_settings

            settings = get_settings()
            env = {**os.environ, "APRIL_HOME": str(settings.home)}
            env["APRIL_ENV"] = settings.environment
            store = None
            try:
                store = select_credential_store(
                    backend=settings.security.credential_store,
                    environment=settings.environment,
                    repository_root=settings.home,
                    file_path=settings.security.credential_file_path,
                )
                for key, field in (
                    (CredentialKey.CLAUDE_API_KEY, "ANTHROPIC_API_KEY"),
                    (CredentialKey.OPENAI_API_KEY, "OPENAI_API_KEY"),
                    (CredentialKey.FREE_HELPER_KEY, "APRIL_FREE_LLM_KEY"),
                ):
                    value = store.get(key)
                    if value:
                        env[field] = value
            except CredentialStoreError:
                # No fallback credential source may be fabricated.
                store = None
            if settings.database_path.exists():
                from services.memory.database import connect_sqlite

                try:
                    with connect_sqlite(settings.database_path) as conn:
                        for setting_key, target in (
                            (
                                "assistant.usage.max_single_paid_request_usd",
                                "APRIL_MAX_SINGLE_PAID_REQUEST_USD",
                            ),
                        ):
                            row = conn.execute(
                                "SELECT value FROM scheduler_state WHERE key=?", (setting_key,)
                            ).fetchone()
                            if row and row[0]:
                                env[target] = str(row[0])
                except Exception:
                    # Configuration not yet migrated: remain disconnected.
                    pass
            account = ChatGPTAccount(
                settings.home / "data" / "hosted" / "oauth",
                credential_store=store,
            )
            self.providers = HostedProviders(account=account, env=env)

    async def unload(self) -> None:
        self.model = None
        self.last_usage = {}
        self.last_metadata = {}

    def _role(self) -> Role:
        if self.model is None or self.providers is None:
            raise RuntimeUnavailableError("Hosted backend is not configured.")
        return Role.BACKEND if self.model.role == "coding" else Role.BRAIN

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
        turn_origin: str = "text",
        voice_brain: str = "openai_chatgpt_plan",
    ) -> GenerationResult:
        del prompt, temperature, top_p, stop, seed, disable_thinking, prompt_tokens
        if self.providers is None:
            raise RuntimeUnavailableError("Hosted provider gateway is not configured.")
        providers = self.providers
        del voice_brain  # Retained in the wire schema for migration compatibility; never routes.
        system = (
            "You are APRIL, Hari's personal assistant. Respond accurately and respect "
            "the application's declared tool and data permissions."
        )
        if response_format is not None and response_format.type == "json_object":
            system += " Reply with exactly one JSON object; no Markdown code fences."
            if response_format.json_schema is not None:
                system += " Respect this bounded JSON schema: " + json.dumps(
                    response_format.json_schema, separators=(",", ":")
                )
        # Avoid passing a rendered local-model chat template to the hosted API.
        # Preserve explicit message roles and keep untrusted tool output as data.
        history = "\n\n".join(f"[{entry.role.upper()}] {entry.content}" for entry in messages)
        if len(history) > 24000:
            history = history[-24000:]
        if self._managed_providers and providers.env.get("APRIL_PERSONAL_MAC_DESKTOP") == "1":
            _refresh_personal_mac_provider_config(providers)
        brain = _brain_config(providers)
        role_rows: dict[str, dict[str, object]] = {}
        for name, role in brain.roles.items():
            if callable(getattr(role, "as_dict", None)):
                role_rows[name] = role.as_dict(name)
            else:
                role_rows[name] = {
                    key: getattr(role, key)
                    for key in ("provider", "model", "fallback", "daily_limit")
                    if hasattr(role, key)
                }
        workflows = getattr(brain, "workflows", None)
        if not isinstance(workflows, list):
            workflows = default_config().workflows
        origin = turn_origin if turn_origin in {"text", "voice"} else "text"
        current_text = next(
            (entry.content for entry in reversed(messages) if entry.role == "user"), ""
        )
        workflow = route_turn(
            workflows,
            current_text,
            origin,
            roles=role_rows,
            paid_authorized=bool(getattr(providers, "paid_allowed", False)),
        )
        if workflow is None:
            default_id = "voice-chat" if origin == "voice" else "text-chat"
            workflow = next((item for item in workflows if item.get("id") == default_id), None)
        if workflow is None:
            raise RuntimeUnavailableError(
                EVERYDAY_UNAVAILABLE_MESSAGE, {"reason": "provider_unavailable"}
            )
        if origin == "voice":
            system += (
                "\nThis reply will be spoken aloud. Answer in 1–3 short conversational "  # noqa: RUF001
                "sentences, no markdown, lists or code unless asked; if detail is needed, "
                "say you've put it in chat."
            )

        notices: list[str] = []
        selected_lanes: dict[str, str] = {}
        usage_store = (
            UsageStore(Path(providers.env["APRIL_HOME"]) / "data" / "brain" / "usage.json")
            if providers.env.get("APRIL_HOME")
            else None
        )

        async def ask_role(role_name: str, role_instruction: str, output_format: str) -> str:
            role_config = brain.roles[role_name]

            async def invoke(provider_name: str, *, is_fallback: bool = False) -> Any:
                if origin == "voice" and provider_name in {"codex_cli", "claude_code_cli"}:
                    raise HostedInferenceError(
                        "Voice cannot use a CLI provider.", reason="provider_unavailable"
                    )
                try:
                    lane = ConnectionLane(provider_name)
                except ValueError as exc:
                    raise HostedInferenceError(
                        "Configured provider is invalid.", reason="provider_unavailable"
                    ) from exc
                options: dict[str, Any] = {
                    "role": Role.BACKEND if lane is ConnectionLane.OPENAI_API else Role.BRAIN,
                    "system": system
                    + (
                        " Return exactly one JSON object with a string field named verdict."
                        if output_format == "verdict_json"
                        else ""
                    ),
                    "prompt": role_instruction,
                    "developer": lane in {ConnectionLane.CODEX_CLI, ConnectionLane.CLAUDE_CODE_CLI},
                    "model_override": (
                        role_config.model or ""
                        if lane is ConnectionLane.OPENAI_CHATGPT_PLAN
                        else None
                    ),
                }
                if lane in {ConnectionLane.OPENAI_CHATGPT_PLAN, ConnectionLane.CODEX_CLI}:
                    options["owner_subscription_lane"] = lane
                else:
                    options["required_lane"] = lane
                started = time.monotonic()
                try:
                    result = await providers.generate(**options)
                except HostedInferenceError as exc:
                    if usage_store is not None:
                        usage_store.record(
                            provider_name,
                            role_name,
                            success=False,
                            rate_limited=exc.reason == "rate_limited",
                            ms=round((time.monotonic() - started) * 1000),
                            fallback=is_fallback,
                        )
                    raise
                if usage_store is not None:
                    usage_store.record(
                        provider_name,
                        role_name,
                        success=True,
                        rate_limited=False,
                        ms=round((time.monotonic() - started) * 1000),
                        fallback=is_fallback,
                    )
                return result

            try:
                result = await invoke(role_config.provider)
                selected_lanes[role_name] = role_config.provider
                return result.content
            except HostedInferenceError as exc:
                reason = (
                    exc.reason
                    if exc.reason in {"rate_limited", "prompt_too_large"}
                    else "provider_unavailable"
                )
                if role_config.fallback in {"ask", "none"}:
                    raise RuntimeUnavailableError(
                        _ROLE_UNAVAILABLE_MESSAGES[role_name], {"reason": reason}
                    ) from exc
                try:
                    result = await invoke(role_config.fallback, is_fallback=True)
                except HostedInferenceError as fallback_error:
                    fallback_reason = (
                        fallback_error.reason
                        if fallback_error.reason in {"rate_limited", "prompt_too_large"}
                        else "provider_unavailable"
                    )
                    raise RuntimeUnavailableError(
                        _ROLE_UNAVAILABLE_MESSAGES[role_name], {"reason": fallback_reason}
                    ) from fallback_error
                selected_lanes[role_name] = role_config.fallback
                notices.append(
                    _FALLBACK_NOTICES.get(
                        role_config.fallback, "Using your selected provider as your fallback."
                    )
                )
                return result.content

        try:
            github_context = self._injected_github_context

            def lookup_github(text: str, mode: str) -> str:
                nonlocal github_context
                state = "unavailable"
                if github_context is None:
                    home_value = providers.env.get("APRIL_HOME")
                    if home_value:
                        github_context = _github_context_for_home(Path(home_value))
                if github_context is None:
                    result = DISABLED_NOTICE
                    kind = "catalog"
                else:
                    evaluate = getattr(github_context, "evaluate", None)
                    if callable(evaluate):
                        result, state, kind = evaluate(text, mode)
                    else:
                        result = github_context(text, mode)
                        state = "unavailable" if result == DISABLED_NOTICE else "success"
                        kind = _github_kind(result)
                event(
                    "github.context",
                    state=state,
                    kind=kind,
                    size_bucket=_github_size_bucket(len(result)),
                )
                return result

            workflow_nodes = workflow.get("nodes")
            workflow_has_github = isinstance(workflow_nodes, list) and any(
                isinstance(node, dict) and node.get("type") == "ctx.github"
                for node in workflow_nodes
            )
            result_text = await run_workflow(
                workflow,
                history,
                origin,
                roles=role_rows,
                ask_role=ask_role,
                github_context=lookup_github if workflow_has_github else None,
                github_text=current_text,
                prompt_limit=MAX_PROMPT_CHARS - 2_000,
                paid_authorized=bool(getattr(providers, "paid_allowed", False)),
                workflow_index=next(
                    (
                        index
                        for index, item in enumerate(workflows)
                        if item.get("id") == workflow.get("id")
                    ),
                    0,
                ),
                emit=event,
            )
        except WorkflowRunError as exc:
            reason = (
                exc.reason
                if exc.reason in {"provider_unavailable", "rate_limited", "prompt_too_large"}
                else "provider_unavailable"
            )
            raise RuntimeUnavailableError(EVERYDAY_UNAVAILABLE_MESSAGE, {"reason": reason}) from exc
        fallback_notice = notices[0] if notices else None
        self.last_usage = {}
        self.last_metadata = {
            "resolved_roles": selected_lanes,
            **(
                {"everyday_provider": selected_lanes["everyday"]}
                if "everyday" in selected_lanes
                else {}
            ),
            **({"fallback_notice": fallback_notice} if fallback_notice else {}),
        }
        input_count = await self.count_tokens(history)
        output_count = await self.count_tokens(result_text)
        return GenerationResult(
            text=(f"{fallback_notice}\n{result_text}" if fallback_notice else result_text),
            input_tokens=input_count,
            output_tokens=output_count,
            metadata=self.last_metadata.copy(),
        )

    def stream(
        self,
        prompt: str,
        *,
        temperature: float,
        max_output_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        seed: int | None = None,
    ) -> AsyncIterator[str]:
        return self.stream_messages(
            prompt,
            messages=[ChatMessage(role="user", content=prompt)],
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            top_p=top_p,
            stop=stop,
            seed=seed,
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
        turn_origin: str = "text",
        voice_brain: str = "openai_chatgpt_plan",
    ) -> AsyncIterator[str]:
        result = await self.generate_messages(
            prompt,
            messages=messages,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            top_p=top_p,
            stop=stop,
            seed=seed,
            response_format=response_format,
            disable_thinking=disable_thinking,
            prompt_tokens=prompt_tokens,
            turn_origin=turn_origin,
            voice_brain=voice_brain,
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
