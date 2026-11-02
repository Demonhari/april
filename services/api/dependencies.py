from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx

from agents.registry import AgentRegistry
from april_common.audit import audit_logger_for_settings
from april_common.config_validation import validate_configuration
from april_common.effective_config import (
    build_agent_registry_from_config,
    build_configured_tool_registry,
    load_permissions_file,
)
from april_common.errors import ConfigError
from april_common.settings import AprilSettings, get_settings
from services.april_runtime.client import RuntimeClient
from services.april_runtime.model_registry import ModelRegistry
from services.april_runtime.perf_profile import load_matching_profile_async
from services.brain.orchestrator import AprilOrchestrator
from services.evolution.adapters import AdapterLifecycleManager
from services.evolution.dreamer import DreamerService
from services.evolution.rollouts import RolloutService
from services.evolution.scheduler import EvolutionSchedulerGate
from services.evolution.versions import PromptOverlayManager
from services.jobs.client import JobWorkerProcessManager
from services.jobs.registry import default_job_registry
from services.jobs.store import JobStore
from services.memory.archive import ArchiveReflectionService
from services.memory.database import Database
from services.memory.embeddings import embedding_provider_from_config
from services.memory.encryption import (
    MemoryEncryptionError,
    sensitive_encryption_for_settings,
)
from services.memory.migrations import run_migrations
from services.memory.repository import MemoryRepository
from services.memory.retriever import MemoryRetriever, RuntimeMemoryReranker
from services.memory.sqlite_memory import SqliteMemory
from services.memory.vector_memory import VectorMemory
from services.permissions.approvals import ApprovalStore
from services.permissions.engine import PermissionEngine
from services.permissions.tool_execution import ToolExecutionService
from services.pool.agent_pool import AgentPool
from services.pool.governor import ResourceGovernor
from services.scheduler import SchedulerService, notification_sink_from_settings
from services.tool_worker.client import (
    ToolWorkerClient,
    ToolWorkerProcessManager,
    ToolWorkerUnavailable,
)
from services.wake.session_manager import SessionManager
from skills.playbooks import PlaybookLoader, PlaybookRunner
from skills.registry import ToolRegistry, default_registry


@dataclass(slots=True)
class ApiContainer:
    settings: AprilSettings
    database: Database
    memory: SqliteMemory
    vector_memory: VectorMemory
    memory_retriever: MemoryRetriever
    memory_repository: MemoryRepository
    runtime_client: RuntimeClient
    tool_registry: ToolRegistry
    permission_engine: PermissionEngine
    approvals: ApprovalStore
    tool_executor: ToolExecutionService
    agent_registry: AgentRegistry
    orchestrator: AprilOrchestrator
    scheduler: SchedulerService | None = None
    session_manager: SessionManager | None = None
    archive_reflection: ArchiveReflectionService | None = None
    job_store: JobStore | None = None
    tool_worker_client: ToolWorkerClient | None = None
    tool_worker_manager: ToolWorkerProcessManager | None = None
    job_worker_manager: JobWorkerProcessManager | None = None
    governor: Any | None = None

    def require_session_manager(self) -> SessionManager:
        if self.session_manager is None:
            self.session_manager = SessionManager(
                self.memory,
                continuity_minutes=self.settings.session.continuity_minutes,
                on_close=(
                    self.archive_reflection.reflect_session
                    if self.archive_reflection is not None
                    else None
                ),
                audit=self.approvals.audit,
            )
        return self.session_manager

    async def aclose(self) -> None:
        """Release every owned resource. Safe to call more than once."""
        if self.scheduler is not None:
            await self.scheduler.stop()
        if self.job_worker_manager is not None:
            await self.job_worker_manager.stop()
        if self.tool_worker_manager is not None:
            await self.tool_worker_manager.stop()
        await self.tool_executor.aclose()
        await self.database.close()


def select_archive_model_id(agent_registry: AgentRegistry, settings: AprilSettings) -> str:
    """Model for Archive session reflection: memory agent, then reading agent.

    Reflection is a memory/reading task, so it must use the configured
    memory_agent (or reading_agent) model and only fall back to the brain
    model when neither agent declares one.
    """
    for agent_name in ("memory_agent", "reading_agent"):
        agent = agent_registry.get(agent_name)
        if agent is not None and agent.model_id is not None:
            return str(agent.model_id)
    return settings.brain.model_id


async def build_container(
    settings: AprilSettings | None = None,
    *,
    runtime_transport: httpx.AsyncBaseTransport | None = None,
) -> ApiContainer:
    active_settings = settings or get_settings()
    errors = validate_configuration(active_settings.home)
    if errors:
        raise ConfigError("APRIL configuration is invalid.", {"errors": errors})
    database = Database(active_settings.database_path)
    await database.connect()
    try:
        return await _assemble_container(
            active_settings, database, runtime_transport=runtime_transport
        )
    except BaseException:
        # A failure partway through assembly must not leak the open connection.
        await database.close()
        raise


async def _assemble_container(
    active_settings: AprilSettings,
    database: Database,
    *,
    runtime_transport: httpx.AsyncBaseTransport | None = None,
) -> ApiContainer:
    await run_migrations(database)
    audit = audit_logger_for_settings(active_settings)
    await AdapterLifecycleManager(
        active_settings,
        database,
        audit=audit,
    ).reconcile_incomplete_operations()
    await RolloutService(
        active_settings,
        database,
        audit=audit,
    ).reconcile_startup()
    try:
        sensitive_encryption = sensitive_encryption_for_settings(active_settings)
    except MemoryEncryptionError:
        sensitive_encryption = None
    memory = SqliteMemory(
        database,
        sensitive_encryption=sensitive_encryption,
        sensitive_encryption_enabled=active_settings.memory.sensitive_encryption_enabled,
    )
    governor = ResourceGovernor(active_settings)
    runtime_client = RuntimeClient(
        active_settings.runtime.url,
        timeout=active_settings.runtime.request_timeout_seconds,
        token=active_settings.runtime.token,
        generation_thread_provider=governor.generation_thread_budget_async,
        transport=runtime_transport,
    )
    await RolloutService(
        active_settings,
        database,
        audit=audit,
        runtime_client=runtime_client,
    ).reconcile_startup()
    embedding = embedding_provider_from_config(
        active_settings.memory.embedding_provider,
        model_id=active_settings.memory.embedding_model_id,
        runtime_client=runtime_client,
        audit=audit,
    )
    vector_memory = VectorMemory(
        active_settings.vector_index_path,
        embedding=embedding,
        audit=audit,
    )
    memory_repository = MemoryRepository(memory, vector_memory, audit=audit)
    model_registry = ModelRegistry.from_file(
        active_settings.home / "configs" / "models.yaml",
        root=active_settings.home,
    )
    if active_settings.runtime.perf_profile == "auto":
        model_registry = ModelRegistry(
            {
                model.id: await load_matching_profile_async(active_settings.home, model)
                for model in model_registry.list()
            },
            root=active_settings.home,
        )
    agent_registry = build_agent_registry_from_config(
        home=active_settings.home,
        model_registry=model_registry,
        tool_registry=default_registry(),
    )
    # Stage-two memory rerank runs through the local runtime with the reading
    # agent's (Scout's) model. When the runtime or model is unavailable the
    # reranker reports failure and retrieval falls back to its deterministic
    # ranking with an audit event — reranking is never faked.
    reading_agent = agent_registry.get("reading_agent")
    # Hosted mode keeps deterministic lexical/project-scoped memory retrieval.
    # It must not spend paid Claude tokens on implicit background reranking.
    reranker = (
        None if active_settings.runtime.backend == "hosted"
        else RuntimeMemoryReranker(
            runtime_client,
            model_id=(reading_agent.model_id if reading_agent else None)
            or active_settings.brain.model_id,
        )
    )
    memory_retriever = MemoryRetriever(memory, vector_memory, reranker=reranker, audit=audit)
    tool_registry = build_configured_tool_registry(active_settings.home, agent_registry)
    permissions_config = load_permissions_file(active_settings.home)
    active_settings = active_settings.model_copy(
        update={
            "permissions": active_settings.permissions.model_copy(
                update={"external_actions_enabled": permissions_config.external_actions_enabled}
            )
        }
    )
    permission_engine = PermissionEngine(
        tool_registry,
        approval_required_at=permissions_config.approval_required_at_level,
    )
    approvals = ApprovalStore(
        database,
        audit,
        expiry_seconds=active_settings.permissions.approval_expiry_seconds,
    )
    job_store = JobStore(
        database,
        default_job_registry(
            finetune_enabled=active_settings.finetune.enabled,
            evolution_enabled=active_settings.evolution.enabled,
        ),
        audit=audit,
    )
    tool_worker_manager: ToolWorkerProcessManager | None = None
    tool_worker_client: ToolWorkerClient | None
    if active_settings.workers.tool_worker_enabled:
        tool_worker_manager = ToolWorkerProcessManager(
            april_home=active_settings.home,
            allowed_roots=tuple(active_settings.allowed_roots),
            environment=active_settings.environment,
            development_unsandboxed_override=(
                active_settings.workers.development_unsandboxed_override
            ),
        )
        try:
            tool_worker_client = await tool_worker_manager.start()
        except (OSError, ToolWorkerUnavailable):
            # Core remains available for read-only chat; worker-required tools fail
            # closed through ToolExecutionService and readiness reports degradation.
            tool_worker_client = None
    else:
        tool_worker_client = None
    job_worker_manager: JobWorkerProcessManager | None = None
    if active_settings.workers.job_worker_enabled:
        job_worker_manager = JobWorkerProcessManager(april_home=active_settings.home)
        with suppress(OSError):
            await job_worker_manager.start()
    tool_executor = ToolExecutionService(
        settings=active_settings,
        memory=memory,
        tool_registry=tool_registry,
        permission_engine=permission_engine,
        approvals=approvals,
        tool_worker=tool_worker_client,
    )
    overlay_manager = PromptOverlayManager(active_settings, database, audit=audit)
    playbook_loader = PlaybookLoader(active_settings.playbooks_path)
    playbook_runner = PlaybookRunner(tool_executor, memory=memory)
    agent_pool = AgentPool(
        memory,
        runtime_client=runtime_client,
        governor=governor,
        audit=audit,
        model_registry=model_registry,
    )
    orchestrator = AprilOrchestrator(
        settings=active_settings,
        runtime_client=runtime_client,
        memory=memory,
        tool_registry=tool_registry,
        permission_engine=permission_engine,
        approvals=approvals,
        tool_executor=tool_executor,
        agent_registry=agent_registry,
        memory_retriever=memory_retriever,
        overlay_manager=overlay_manager,
        playbook_loader=playbook_loader,
        playbook_runner=playbook_runner,
        agent_pool=agent_pool,
        model_registry=model_registry,
    )
    archive_model_id = select_archive_model_id(agent_registry, active_settings)
    archive_reflection = ArchiveReflectionService(
        active_settings,
        memory=memory,
        runtime_client=runtime_client,
        vector_memory=vector_memory,
        repository=memory_repository,
        audit=audit,
        archive_model_id=archive_model_id,
    )
    sink = notification_sink_from_settings(active_settings, audit)
    dreamer = DreamerService(
        active_settings,
        memory=memory,
        gate=EvolutionSchedulerGate(active_settings, memory, governor=governor),
        governor=governor,
        audit=audit,
        runtime_client=runtime_client,
        memory_repository=memory_repository,
        agent_registry=agent_registry,
    )
    session_manager = SessionManager(
        memory,
        continuity_minutes=active_settings.session.continuity_minutes,
        on_close=archive_reflection.reflect_session,
        audit=audit,
    )
    scheduler = SchedulerService(
        settings=active_settings,
        memory=memory,
        audit=audit,
        sink=sink,
        dreamer=dreamer,
        session_manager=session_manager,
    )
    return ApiContainer(
        settings=active_settings,
        database=database,
        memory=memory,
        vector_memory=vector_memory,
        memory_retriever=memory_retriever,
        memory_repository=memory_repository,
        runtime_client=runtime_client,
        tool_registry=tool_registry,
        permission_engine=permission_engine,
        approvals=approvals,
        tool_executor=tool_executor,
        agent_registry=agent_registry,
        orchestrator=orchestrator,
        scheduler=scheduler,
        session_manager=session_manager,
        archive_reflection=archive_reflection,
        job_store=job_store,
        tool_worker_client=tool_worker_client,
        tool_worker_manager=tool_worker_manager,
        job_worker_manager=job_worker_manager,
        governor=governor,
    )
