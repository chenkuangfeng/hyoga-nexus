"""Durable execution preparation; model execution stays in runtimes."""
from __future__ import annotations
from nexus_platform.persistence.unit_of_work import SqlAlchemyUnitOfWork
from uuid import UUID
from dataclasses import asdict, dataclass, replace
from contextlib import nullcontext
from datetime import timezone
import time
from nexus_core.runtime.context import ContextBlock, ContextDependency, context_digest
from nexus_core.runtime.context_assembly import RequestContextAssembler, resolve_incomplete_exchanges
from sqlalchemy import String, select, type_coerce
from sqlalchemy.orm import Session, sessionmaker
from nexus_core.platform import CredentialRef, Principal, RunStatus, utc_now
from nexus_core.runtime import ModelMessage, RuntimeFault, RuntimeOutcome, RuntimeProgress, ToolCall
from nexus_platform.errors import PlatformError
from nexus_platform.models.provider_settings import authorize_model
from nexus_platform.identity.service import principal_for_user, require_tenant_membership
from nexus_platform.persistence.models import (
    AgentRecord,
    SessionRecord,
    CredentialReferenceRecord,
    InputRequestRecord,
    MessageRecord,
    NativeRunStateRecord,
    OutboxRecord,
    ResourceBindingRecord,
    RunRecord,
    ToolInvocationRecord,
    UserRecord,
    ContextSummaryRecord,
    SessionMemorySnapshotRecord,
    SessionSkillSnapshotRecord,
)
from nexus_platform.runs.service import append_event, transition_run
from nexus_platform.runs.events import append_events
from nexus_platform.sessions.projection_cache import ProjectionCache
from nexus_platform.authz.audit import audit
from nexus_platform.agents.access import require_agent_permission
from nexus_platform.agents.generation import merged_model_options
from .context import ExecutionContext
from .summaries import effective_handoff
from .messages import histories_allowed
from .completion import _finish

# Only append-only message bodies are shared across Runs. Metadata and ACLs stay live.
HISTORY_CACHE = ProjectionCache(max_entries=256, idle_ttl=900, max_entry_bytes=256 * 1024,
                                max_bytes=32 * 1024 * 1024)


def _memo_allowed(db: Session, cache: dict[UUID, bool], source: RunRecord, *, viewer=None) -> bool:
    """Return the history-authorization result for one source Run, computing it at most once per call."""
    if source.id not in cache:
        cache[source.id] = histories_allowed(db, [source], viewer=viewer)[source.id]
    return cache[source.id]


def _message_rows(db: Session, session_id: UUID, current_run_id: UUID | None = None,
                  after: int = 0, tenant_id: UUID | None = None, metrics=None) -> list[dict]:
    """Revalidate membership, role and metadata. A replacement sequence must match its new UUID."""
    m = MessageRecord
    # SQLite stores UUIDs as hex. Avoid constructing two UUID objects per row just to
    # stringify them again. PostgreSQL drivers already supply native UUIDs.
    sqlite = db.get_bind().dialect.name == 'sqlite'
    mid_col = type_coerce(m.id, String) if sqlite else m.id
    rid_col = type_coerce(m.run_id, String) if sqlite else m.run_id
    # Cold sessions read bodies in the same round trip. Warm sessions fetch only UUID misses.
    first = (tenant_id, session_id, after // 200)
    initial = HISTORY_CACHE.segment(first)
    columns = (mid_col, m.sequence, rid_col, m.role, m.runtime_metadata)
    if not initial:
        columns += (m.content,)
    query = select(*columns).where(m.session_id == session_id, m.sequence > after).order_by(m.sequence)
    segments = {}
    rows, missing = [], []
    run_ids = {None: None}
    last = None
    hits = 0
    for record in db.execute(query.execution_options(yield_per=200)):
        if initial:
            mid, seq, rid, role, metadata = record
        else:
            mid, seq, rid, role, metadata, content = record
        segment = (seq - 1) // 200
        if segment != last:
            last = segment
            key = (tenant_id, session_id, segment)
            cached = initial if key == first else HISTORY_CACHE.segment(key)
            current = {}
            segments[key] = cached, current
        if rid not in run_ids:
            run_ids[rid] = str(UUID(rid)) if sqlite else str(rid)
        identity = (f'{mid[:8]}-{mid[8:12]}-{mid[12:16]}-{mid[16:20]}-{mid[20:]}'
                    if sqlite else str(mid))
        body = cached.get(identity) if initial else content
        if initial and body is not None:
            hits += 1
        row = dict(id=identity, sequence=seq, run_id=run_ids[rid], role=role,
                   content=body, runtime_metadata=metadata or {})
        rows.append(row)
        if body is None:
            missing.append((UUID(mid) if sqlite else mid, row, current))
        else:
            current[identity] = body
    for offset in range(0, len(missing), 400):
        batch = missing[offset:offset + 400]
        bodies = dict(db.execute(select(m.id, m.content).where(
            m.session_id == session_id, m.id.in_([item[0] for item in batch]))).all())
        for mid, row, current in batch:
            if mid not in bodies:
                raise RuntimeFault('context_changed')
            current[row['id']] = row['content'] = bodies[mid]
    for key, (cached, current) in segments.items():
        if current.keys() - cached.keys():
            HISTORY_CACHE.segment(key, current)
    if metrics is not None:
        metrics.update(history_rows=len(rows), history_hits=hits)
    return rows


def prepare_execution(factory: sessionmaker[Session], task_id: UUID, worker_id: str) -> ExecutionContext | None:
    return ContextPreparationService(factory).prepare(task_id, worker_id)

@dataclass(frozen=True)
class PreparedContext:
    """Detached phase-A result, safe to use while no database transaction is open."""
    context: ExecutionContext
    events: tuple
    raw_history: tuple[ModelMessage, ...]
    provider_name: str | None
    provider_generation: str
    need_snapshot: bool
    snapshot_revision: str
    config_digest: str
    query: str
    agent_id: str
    started_at: float


class ExecutionPreparer:
    """Revalidate and materialize one immutable execution context in a short transaction."""

    def __init__(self, factory):
        self.factory = factory

    def prepare(self, task_id: UUID, worker_id: str, *, defer: bool = False) -> PreparedContext | ExecutionContext | None:
        started_at = time.perf_counter()
        with SqlAlchemyUnitOfWork(self.factory) as work:
            db = work.session
            task = db.scalar(select(OutboxRecord).where(OutboxRecord.id == task_id).with_for_update())
            if (not task or task.completed_at or task.lease_owner != worker_id
                    or not task.lease_until or task.lease_until.replace(tzinfo=timezone.utc) <= utc_now()):
                return None
            run = db.scalar(select(RunRecord).where(RunRecord.id == task.run_id).with_for_update())
            if not run or RunStatus(run.status).terminal:
                task.completed_at = utc_now()
                return None
            if task.message_type == 'run.cancel' or run.cancel_requested_at:
                # Active execution observes the durable cancellation; it owns side-effect classification.
                if run.status != 'running':
                    _finish(db, run, RuntimeOutcome('cancelled', 'cancelled'))
                task.completed_at = utc_now()
                return None
            if run.status == 'running':
                # Reclaimed execution is uncertain, never replay tools or the model turn.
                for invocation in db.scalars(select(ToolInvocationRecord).where(
                        ToolInvocationRecord.run_id == run.id, ToolInvocationRecord.status == 'running')):
                    invocation.status, invocation.error_code, invocation.ended_at = 'interrupted', 'interrupted', utc_now()
                _finish(db, run, RuntimeOutcome('interrupted', 'worker_lease_expired'))
                task.completed_at = utc_now()
                return None
            if run.status == 'waiting_input':
                pending = db.scalar(select(InputRequestRecord.id).where(
                    InputRequestRecord.run_id == run.id, InputRequestRecord.responded_at.is_(None)))
                if pending:
                    task.completed_at = utc_now()
                    return None
            try:
                auth_start = time.perf_counter()
                user = db.get(UserRecord, run.principal_id)
                # Keep ORM rows alive for the identity map during this transaction only.
                _tenant, _membership = require_tenant_membership(db, run.tenant_id, run.principal_id)
                if not user or user.status != 'active':
                    raise RuntimeFault('run_authorization_denied')
                agent_row = db.get(AgentRecord, UUID(run.config_snapshot['agent_id']))
                if agent_row is None:
                    raise RuntimeFault('run_authorization_denied')
                require_agent_permission(db, run.tenant_id, run.principal_id, agent_row, 'run')
                if run.config_snapshot.get("runtime_type", agent_row.runtime_type) != agent_row.runtime_type:
                    raise RuntimeFault("runtime_capability_unavailable")
                if agent_row.status == 'archived':
                    # Runs queued before archiving do not start (proposal 2026-11-05 decision 2).
                    raise RuntimeFault('agent_archived')
                model_profile_id = UUID(run.config_snapshot['model_profile_id'])
                profile = authorize_model(db, run.tenant_id, run.principal_id, model_profile_id)
                credential = None
                if profile.credential_reference_id:
                    ref = db.get(CredentialReferenceRecord, profile.credential_reference_id)
                    if not ref or ref.status != 'active' or ref.tenant_id != run.tenant_id:
                        raise RuntimeFault('model_credential_unavailable')
                    credential = CredentialRef(ref.id, ref.backend, ref.handle, str(run.tenant_id))
                # One batched decision for the current Run and every Run of the session (P8): each distinct
                # grant is checked once. Grants are still read on every preparation, so revocation takes effect
                # on the next Run.
                session_runs = list(db.scalars(select(RunRecord).where(RunRecord.session_id == run.session_id)))
                allowed_cache: dict[UUID, bool] = histories_allowed(db, session_runs, viewer=run)
                if not allowed_cache.get(run.id, False):
                    raise RuntimeFault('run_authorization_denied')
                history_start = time.perf_counter()
                metrics = {"authorization_ms": round((history_start - auth_start) * 1000, 3)}
                history = []
                allowed_runs = {source.id for source in session_runs if allowed_cache[source.id]}
                source_runs = {source.id: source for source in session_runs}
                source_checks: dict[UUID, bool] = {}
                # Watermark and rows are read in this transaction; grants are rechecked below on every run.
                session_row = db.get(SessionRecord, run.session_id)
                watermark = session_row.watermark
                summary = effective_handoff(db, run.session_id)
                cut = 0
                # Legacy task checkpoints replaced all prior history with partial notes.
                # Their source rows still exist: rebuild authorized history instead of using that cut.
                if (summary and not summary.content.startswith('[Session checkpoint;')
                        and summary.tenant_id == run.tenant_id and summary.source_run_id in allowed_runs):
                    covered_sources = set(db.scalars(select(MessageRecord.run_id).where(
                        MessageRecord.session_id == run.session_id,
                        MessageRecord.sequence <= summary.through_sequence).distinct()))
                    if all(source is None or source in allowed_runs for source in covered_sources):
                        cut = summary.through_sequence
                        history.append(ModelMessage('user', summary.content, context_source='runtime:compaction_summary'))
                rows = _message_rows(db, run.session_id, run.id, cut, run.tenant_id, metrics)
                # 同会话后续排队消息已入库，但只能由对应 Run 作为当前请求处理。
                queued = {str(source.id) for source in session_runs
                          if source.id != run.id and source.status == "queued"}
                rows = [row for row in rows if row["run_id"] not in queued]
                # 只将当前轮的虚拟路径传给模型，历史引用不能自动续期。
                for row in rows:
                    if row["run_id"] == str(run.id) and row["runtime_metadata"].get("file_refs"):
                        import json
                        paths = [{"name": ref["name"], "path": ref["virtual"]}
                                 for ref in run.config_snapshot.get("file_refs", ())]
                        row["content"] += "\n文件引用（按授权读取） " + json.dumps(paths, ensure_ascii=False)
                # Model branches carry original Run ids in metadata, outside this session's Run set.
                # Load them once, then retain their source dependencies and per-attempt checks.
                external_ids = {UUID(row['runtime_metadata']['source_run_id']) for row in rows
                                if row['runtime_metadata'].get('source_run_id')} - source_runs.keys()
                external_ids = list(external_ids)
                external_sources = []
                for offset in range(0, len(external_ids), 400):
                    external_sources.extend(db.scalars(select(RunRecord).where(
                        RunRecord.id.in_(external_ids[offset:offset + 400]))))
                source_runs.update({source.id: source for source in external_sources})
                allowed_cache.update(histories_allowed(db, external_sources, viewer=run))
                for row in rows:
                    if row['sequence'] <= cut:
                        continue
                    if row['run_id'] is not None and UUID(row['run_id']) not in allowed_runs:
                        continue
                    metadata = row['runtime_metadata']
                    # Hermes continuation keeps authorized post-summary exchanges, including
                    # prior Runs' tool pairs. They are context only, never scheduled for execution.
                    if metadata.get('source_run_id'):
                        source_id = UUID(metadata['source_run_id'])
                        if source_id not in source_checks:
                            source_run = source_runs.get(source_id)
                            source_checks[source_id] = bool(source_run and source_run.principal_id == run.principal_id
                                                            and _memo_allowed(db, allowed_cache, source_run, viewer=run))
                        if not source_checks[source_id]:
                            continue
                        allowed_runs.add(source_id)
                    history.append(ModelMessage(row['role'], row['content'],
                        tuple(ToolCall(**call) for call in metadata.get('tool_calls', [])), metadata.get('tool_call_id'), row['id'], metadata.get('context_source'),
                        metadata.get('tool_output_id'), metadata.get('output_complete', True)))
                catalog_start = time.perf_counter()
                metrics["history_ms"] = round((catalog_start - history_start) * 1000, 3)
                from .native_prompt import add_reference_rules, base_blocks
                channel_locale = run.config_snapshot.get('channel_locale')
                locale_instruction = ''
                if channel_locale in ('zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'ru-RU'):
                    locale_instruction = f'Reply in {channel_locale} unless the user explicitly requests another language.'
                if agent_row.runtime_type == 'native':
                    current_date = utc_now().strftime('%Y-%m-%d') + ' (UTC)'
                    blocks = base_blocks(agent_row.instructions, locale_instruction, current_date=current_date)
                else:
                    blocks = [ContextBlock('agent:instructions', 'agent', 'system', 'system_static', 0,
                                           agent_row.instructions, trust='instructions')]
                    if locale_instruction:
                        blocks.append(ContextBlock('channel:locale', 'agent', 'system', 'system_static', 1,
                                                   locale_instruction, trust='instructions'))
                dependencies = []
                from .context_access import dependencies_from
                for source in source_runs.values():
                    if source.id in allowed_runs:
                        dependencies.extend(dependencies_from(source.context_manifest))
                        if source.session_id != run.session_id:
                            dependencies.append(ContextDependency('history', str(source.id), 'source-v1'))
                # Use the actual latest user input, never a recalled/synthetic user-role envelope.
                real_users = [row for row in rows if row['role'] == 'user'
                              and (row['runtime_metadata'] or {}).get('origin') != 'runtime']
                query = real_users[-1]['content'] if real_users else ''
                from nexus_platform.agents.codex import codex_mode
                codex_runtime_mode = (
                    codex_mode(run.config_snapshot['budgets'].get('codex', {}))
                    if agent_row.runtime_type == 'codex' else None
                )
                from nexus_memory.switches import MEMORY_TOOL_NAMES
                from .context_catalogs import MemoryContextProvider, SkillCatalogProvider, KnowledgeCatalogProvider
                from nexus_platform.sessions.preparation import load as load_preparation
                warmed = (load_preparation(db, run, agent_row.id, first_run=len(session_runs) == 1)
                          if not run.attempt and codex_runtime_mode != "original" else {})
                if codex_runtime_mode != "original":
                    memory = MemoryContextProvider().build(db, run, agent_row, query, warmed.get('memory'))
                else:
                    memory = None
                # 默认模式只查询可用性，不生成记忆快照或召回资料。
                if memory is None:
                    from nexus_platform.memory.switches import memory_state
                    memory_on = memory_state(db, tenant_id=run.tenant_id, owner_id=run.principal_id,
                                             agent_budgets=agent_row.budgets).available
                else:
                    memory_on = memory.enabled
                if not memory_on:
                    warmed.pop('memory', None)
                if memory is not None:
                    blocks.extend(memory.blocks)
                behavior_options = run.config_snapshot['budgets'].get('behavior', {})
                greeting = (agent_row.runtime_type == 'native' and len(session_runs) == len(real_users) == 1
                            and not summary and not run.config_snapshot.get('automation')
                            and not real_users[0]['runtime_metadata'].get('attachments')
                            and query.strip().lower().rstrip('!！。') in {'hi', 'hello', '你好', '您好', '嗨'})
                agent_bindings = tuple(db.scalars(select(ResourceBindingRecord).where(
                    ResourceBindingRecord.agent_id == agent_row.id)))
                if (codex_runtime_mode != "original" and not greeting
                        and behavior_options.get('tool_groups_enabled', {}).get('skills', True)):
                    from .context_catalogs import explicit_skill
                    blocks.extend(SkillCatalogProvider().build(db, run, agent_row, warmed.get('skills'), bindings=agent_bindings))
                    if agent_row.runtime_type == 'native':
                        blocks.extend(explicit_skill(db, run, agent_row, query))
                knowledge_bound, knowledge_blocks = False, ()
                # Codex 自定义模式的系统提示词只附可读知识库名称；默认模式通过工具访问知识库，不注入目录。
                if any(binding.kind == 'knowledge_base' for binding in agent_bindings):
                    if codex_runtime_mode == "original":
                        from nexus_platform.knowledge.tools import bound_base_ids
                        knowledge_bound = bool(bound_base_ids(db, agent_row.id))
                    else:
                        knowledge_bound, knowledge_blocks = KnowledgeCatalogProvider().build(
                            db, run, agent_row, bindings=agent_bindings)
                blocks.extend(knowledge_blocks)
                add_reference_rules(blocks)
                metrics["catalog_ms"] = round((time.perf_counter() - catalog_start) * 1000, 3)
                state = db.get(NativeRunStateRecord, run.id)
                if not state:
                    state = NativeRunStateRecord(run_id=run.id, progress={})
                    db.add(state)
                from nexus_platform.runs.snapshots import restore_for_resume
                progress_data, runtime_progress = restore_for_resume(db, run, state.progress)
                if agent_row.runtime_type == "native" and knowledge_blocks and not greeting:
                    runtime_progress.state["knowledge_selected"] = True
                if greeting:
                    runtime_progress.state['standalone_greeting'] = True
                pending_calls = progress_data.get('state', {}).get('pending_calls') or []
                pending_call_ids = frozenset(
                    call['id'] for call in pending_calls if isinstance(call, dict) and isinstance(call.get('id'), str)
                )
                if agent_row.runtime_type in ('native', 'codex') and any(
                        b.kind not in ('tool', 'skill', 'knowledge_base') for b in agent_bindings):
                    raise RuntimeFault('runtime_capability_unavailable')
                if agent_row.runtime_type == 'codex':
                    from nexus_platform.mcp.common import RUN_OPERATIONS
                    from nexus_platform.skills.codex import authoring_tools
                    invalid_codex_tool = db.scalar(select(ResourceBindingRecord.resource_id).where(
                        ResourceBindingRecord.agent_id == agent_row.id,
                        ResourceBindingRecord.kind == 'tool',
                        ResourceBindingRecord.resource_id.not_in(tuple(RUN_OPERATIONS | authoring_tools(run.tenant_id))),
                    ).limit(1))
                    if invalid_codex_tool is not None:
                        raise RuntimeFault('runtime_capability_unavailable')
                from nexus_core.native import KNOWLEDGE_TOOL_NAMES, RETIRED_TOOL_NAMES, NativePolicy
                from nexus_platform.skills.service import exec_skill_available
                behavior = NativePolicy(**run.config_snapshot['budgets'].get('behavior', {}))
                script_tool_on = exec_skill_available(db, behavior.skill_scripts, behavior.sandbox_profile)
                bindings = tuple((binding.resource_id, binding.resource_version_id or 'v1', str(binding.id))
                    for binding in agent_bindings
                    if binding.kind == 'tool' and binding.resource_id not in RETIRED_TOOL_NAMES
                    and (binding.resource_id != 'run_skill' or script_tool_on)
                    and (memory_on or binding.resource_id not in MEMORY_TOOL_NAMES)
                    and (knowledge_bound or binding.resource_id not in KNOWLEDGE_TOOL_NAMES))
                if len({name for name, _, _ in bindings}) != len(bindings):
                    raise RuntimeFault('tool_configuration_invalid')
                audit(db, run.tenant_id, run.principal_id, 'session.context_read', 'session', str(run.session_id),
                      {'run_id': str(run.id), 'message_count': len(history)})
                events = []
                if memory is not None and memory.resident_entries:
                    events.append(('memory.used', {'source': 'resident', 'entries': list(memory.resident_entries)}))
                if memory is not None and memory.recall_entries:
                    events.append(('memory.used', {'source': 'auto_recall', 'entries': list(memory.recall_entries)}))
                # Inherited dependencies are retained even when an input is later summarized.
                blocks.append(ContextBlock('history:sources', 'history', 'user', 'history_prefix', 0, '',
                                           dependencies=tuple(dependencies)))
                # Repair interrupted historical tool exchanges before assembly so a prior crash
                # or cancellation never bricks subsequent Runs when turn_tail blocks are present.
                repaired_history = resolve_incomplete_exchanges(tuple(history), exclude_call_ids=pending_call_ids)
                assembled = RequestContextAssembler().assemble(tuple(blocks), repaired_history, watermark=watermark)
                # Resolve the immutable model version’s context window for this Run.
                # Both are expressed in thousands of tokens in configuration; Runtime receives tokens.
                model_window_k = profile.options.get('context_window_k', 200) if isinstance(profile.options, dict) else 200
                if type(model_window_k) is not int or not 1 <= model_window_k <= 2000:
                    model_window_k = 200
                effective_window_tokens = model_window_k * 1000
                runtime_budgets = dict(run.config_snapshot['budgets'])
                runtime_budgets['max_context_tokens'] = effective_window_tokens
                from nexus_platform.workspace_names import resolve_workspace_dirs
                dirs = resolve_workspace_dirs(
                    db, tenant_id=run.tenant_id, agent_id=agent_row.id,
                    user_id=run.principal_id, session_id=run.session_id,
                )
                context = ExecutionContext(run.id, run.session_id, run.tenant_id, run.principal_id,
                    principal_for_user(db, user.id), agent_row.runtime_type, profile.provider, profile.model_name,
                    merged_model_options(profile.options, agent_row.budgets), credential, assembled.messages, bindings,
                    runtime_budgets, runtime_progress, tuple(allowed_runs),
                    mcp_service_ids=tuple(run.config_snapshot.get("mcp_service_ids") or []),
                    snapshot=assembled, preparation_metrics=tuple(metrics.items()),
                    context_blocks=tuple(blocks), source_watermark=watermark, handoff_id=str(summary.id) if summary else None,
                    model_profile_id=str(profile.id), preparation_hits=tuple(sorted(warmed)),
                    public_progress=run.config_snapshot.get("public_progress") is True,
                    agent_id=agent_row.id,
                    file_refs=tuple(run.config_snapshot.get("file_refs", ())),
                    workspace_dirs=(dirs.tenant, dirs.user, dirs.session),
                    automation=run.config_snapshot.get("automation"))
                prepared = PreparedContext(context, tuple(events), repaired_history,
                    memory.provider_name if memory is not None else None,
                    memory.provider_generation if memory is not None else '',
                    memory.need_snapshot if memory is not None else False,
                    memory.snapshot_revision if memory is not None else '',
                    context_digest(run.config_snapshot), query, str(agent_row.id), started_at)
                if not defer and prepared.provider_name is None:
                    # No external wait: finish under this same short snapshot instead of paying a
                    # second transaction and repeating every resource query for an empty phase B.
                    return ContextPreparationService(self.factory).finalize(
                        prepared, {}, task_id, worker_id, _work=work, _authorized=True)[0]
                return prepared
            except (PlatformError, RuntimeFault) as exc:
                code = exc.code if isinstance(exc, RuntimeFault) else 'run_authorization_denied'
                _finish(db, run, RuntimeOutcome('failed', code))
                task.completed_at = utc_now()
                return None


class ContextPreparationService:
    """Prepare one Run using two short transactions separated by optional external work.

    The first transaction may initialize local session snapshots, but never starts the Run.
    Only a current lease owner can commit the final Run manifest. A changed message watermark
    permits one rebuild; no phase replays model/tool operations.
    """

    def __init__(self, factory):
        self.factory = factory

    def external(self, prepared: PreparedContext) -> dict:
        """Run optional slow hooks with no open Session, lock or database connection."""
        from nexus_platform.memory import providers
        if not prepared.provider_name:
            return {}
        provider = providers._REGISTRY.get(prepared.provider_name)
        if provider is None or providers.generation(prepared.provider_name) != prepared.provider_generation:
            return {}
        c = prepared.context
        return providers.collect_context(provider, tenant_id=c.tenant_id, owner_id=c.principal_id,
            session_id=c.session_id, query=prepared.query, snapshot=prepared.need_snapshot)

    def prepare(self, task_id: UUID, worker_id: str) -> ExecutionContext | None:
        """Synchronous entry for callers/tests; worker uses prepare_async to free its DB pool."""
        for _ in range(2):
            prepared = ExecutionPreparer(self.factory).prepare(task_id, worker_id)
            if prepared is None or isinstance(prepared, ExecutionContext):
                return prepared
            context, changed = self.finalize(prepared, self.external(prepared), task_id, worker_id)
            if not changed:
                return context
        return self.reject_changed(task_id, worker_id)

    async def prepare_async(self, task_id: UUID, worker_id: str) -> ExecutionContext | None:
        """Offload only short DB phases to the DB pool; external waits use a separate thread."""
        import asyncio
        from .dbexec import run_db
        for _ in range(2):
            prepared = await run_db(ExecutionPreparer(self.factory).prepare, task_id, worker_id)
            if prepared is None or isinstance(prepared, ExecutionContext):
                return prepared
            extra = await asyncio.to_thread(self.external, prepared) if prepared.provider_name else {}
            context, changed = await run_db(self.finalize, prepared, extra, task_id, worker_id)
            if not changed:
                return context
        return await run_db(self.reject_changed, task_id, worker_id)

    def reject_changed(self, task_id, worker_id):
        """Bound repeated snapshot races; never report an unstarted Run as successfully running."""
        with SqlAlchemyUnitOfWork(self.factory) as work:
            task = work.session.scalar(select(OutboxRecord).where(OutboxRecord.id == task_id).with_for_update())
            if (task and task.lease_owner == worker_id and not task.completed_at and task.lease_until
                    and task.lease_until.replace(tzinfo=timezone.utc) > utc_now()):
                run = work.session.get(RunRecord, task.run_id)
                if run and run.status in ('queued', 'waiting_input', 'waiting_approval'):
                    _finish(work.session, run, RuntimeOutcome('failed', 'context_changed'))
                    task.completed_at = utc_now()
        return None

    def finalize(self, prepared: PreparedContext, extra: dict, task_id: UUID,
                 worker_id: str, *, _work=None, _authorized: bool = False) -> tuple[ExecutionContext | None, bool]:
        """Recheck ownership/version/access and atomically publish a source-bearing Run context."""
        from .context_access import merge_dependencies, require_context_access, sources_allowed
        from nexus_platform.memory import providers
        c = prepared.context
        with (nullcontext(_work) if _work is not None else SqlAlchemyUnitOfWork(self.factory)) as work:
            db = work.session
            task = db.get(OutboxRecord, task_id) if _authorized else db.scalar(
                select(OutboxRecord).where(OutboxRecord.id == task_id).with_for_update())
            if (not task or task.completed_at or task.lease_owner != worker_id or not task.lease_until
                    or task.lease_until.replace(tzinfo=timezone.utc) <= utc_now()):
                return None, False
            run = db.get(RunRecord, c.run_id) if _authorized else db.scalar(
                select(RunRecord).where(RunRecord.id == c.run_id).with_for_update())
            if run is None or run.status not in ('queued', 'waiting_input', 'waiting_approval'):
                return None, False
            if run.cancel_requested_at:
                _finish(db, run, RuntimeOutcome('cancelled', 'cancelled'))
                task.completed_at = utc_now()
                return None, False
            session = db.get(SessionRecord, c.session_id)
            if session.watermark != c.source_watermark or context_digest(run.config_snapshot) != prepared.config_digest:
                return None, True
            try:
                if not _authorized:
                    require_context_access(db, run, c.history_run_ids)
                blocks = list(c.context_blocks)
                if prepared.provider_name:
                    provider = providers.selected_provider(db, c.tenant_id)
                    if (provider is None or provider.name != prepared.provider_name
                            or providers.generation(provider.name) != prepared.provider_generation):
                        raise RuntimeFault('run_authorization_denied')
                    dependency = ContextDependency('provider', provider.name, prepared.provider_generation)
                    snapshot = db.get(SessionMemorySnapshotRecord, c.session_id)
                    # 显式刷新会替换整行。原索引已不再注入，直接核对准备阶段读取的版本。
                    if snapshot is None or snapshot.created_at.replace(tzinfo=None).isoformat() != prepared.snapshot_revision:
                        return None, True
                    if prepared.need_snapshot and not extra.get('snapshot_block_error'):
                        text = extra.get('snapshot_block', '')
                        if text:
                            snapshot.index_text += '\n' + text
                            blocks.append(ContextBlock('memory:external_snapshot', 'memory', 'system',
                                                       'system_catalog', 36, '\n' + text, dependencies=(dependency,)))
                        snapshot.context_dependencies = [*(snapshot.context_dependencies or []), asdict(dependency)]
                    if extra.get('prefetch'):
                        blocks.append(ContextBlock('memory:provider', 'memory', 'user', 'history_prefix', 20,
                                                   extra['prefetch'], dependencies=(dependency,)))
                    for name, code in extra.items():
                        if name.endswith('_error'):
                            append_event(db, run.id, 'context.provider_failed',
                                         {'provider_id': provider.name, 'code': code})
                from .native_prompt import add_reference_rules
                add_reference_rules(blocks)
                assembled = c.snapshot
                if assembled is None or tuple(blocks) != c.context_blocks:
                    assembled = RequestContextAssembler().assemble(tuple(blocks), prepared.raw_history,
                                                                   watermark=c.source_watermark)
                if not sources_allowed(db, run, assembled.manifest.dependencies):
                    raise RuntimeFault('run_authorization_denied')
                # A resume retains dependencies learned by prior tool reads.
                previous = run.context_manifest
                run.context_manifest = assembled.manifest.to_dict()
                if previous:
                    manifest = dict(run.context_manifest)
                    manifest['tools_digest'] = previous.get('tools_digest', '')
                    run.context_manifest = manifest
                    from .context_access import dependencies_from
                    merge_dependencies(run, dependencies_from(previous))
                    assembled = replace(assembled, manifest=replace(
                        assembled.manifest, tools_digest=manifest["tools_digest"],
                        dependencies=dependencies_from(run.context_manifest),
                    ))
                session.runtime_type = c.runtime_type
                transition_run(run, RunStatus.RUNNING)
                run.attempt += 1
                run.started_at = run.started_at or utc_now()
                run.lease_owner, run.lease_until = worker_id, task.lease_until
                from nexus_platform.schedule.service import sync_run_started
                sync_run_started(db, run.id, now=run.started_at)
                preparation_ms = round((time.perf_counter() - prepared.started_at) * 1000, 3)
                append_events(db, run.id, [
                    ('run.started', {'status': 'running', 'attempt': run.attempt}),
                    *prepared.events,
                    ('context.assembled', {
                        'assembly_id': assembled.manifest.assembly_id, 'layout_version': 'v1',
                        'source_watermark': c.source_watermark, 'block_count': len(blocks),
                        'dependency_count': len(assembled.manifest.dependencies),
                        'prepare_ms': preparation_ms, 'preparation_cache_hits': list(c.preparation_hits),
                        'blocks': [{'source': b.source, 'chars': len(b.text), 'digest': b.digest} for b in blocks]}),
                ])
                return replace(c, messages=assembled.messages, snapshot=assembled, context_blocks=tuple(blocks),
                               preparation_ms=preparation_ms), False
            except (PlatformError, RuntimeFault) as exc:
                code = exc.code if isinstance(exc, RuntimeFault) else 'run_authorization_denied'
                _finish(db, run, RuntimeOutcome('failed', code))
                task.completed_at = utc_now()
                return None, False
