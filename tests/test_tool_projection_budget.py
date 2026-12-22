"""Late tool projection: request capacity, canonical evidence and bounded recovery."""
import asyncio
from dataclasses import replace
from uuid import UUID

import pytest

from nexus_core.runtime import ModelMessage, ToolCall, ToolResult, ModelChunk
from nexus_runtimes.native.context.tool_projection import ToolProjection
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_platform.persistence.models import MessageRecord, RunRecord, ToolOutputRecord
from nexus_tools.builtins.tool_output import tool_output_tools
from nexus_worker.__main__ import run_once
from test_compaction_policy import Store
from test_native_runtime import FakeModel, stack, call, registry
from test_platform import database  # noqa: F401


class ProjectionStore(Store):
    def __init__(self):
        super().__init__()
        self.projected = []

    async def project_tool_output(self, message):
        self.projected.append(message)
        return replace(message, content='artifact:host-owned', tool_output_id='host-owned')


def test_projection_is_stable_across_wire_views_and_restores_full_evidence():
    async def check():
        store = ProjectionStore()
        projection = ToolProjection(store)
        raw = ModelMessage('tool', 'FULL-EVIDENCE ' * 1000, tool_call_id='child-call')
        projection.begin([raw])
        wire = await projection.fit([raw], 100, reason='test', token=CancellationToken())
        assert projection.apply(wire) == wire
        restored = projection.restore(wire[0])
        assert restored.content == raw.content and restored.tool_output_id == 'host-owned'
        # In-memory child identity can change when host metadata is attached.
        projection.begin([restored])
        assert await projection.fit([restored], 100, reason='test', token=CancellationToken()) == wire
        assert len(store.projected) == 1
        changed = replace(restored, content='NEW CONTENT')
        assert projection.apply([changed]) == [changed]
        projection.begin([])
        assert not projection.replacements and not projection.originals
    asyncio.run(check())


def test_batch_capacity_projects_largest_only_and_never_projects_readers():
    async def check():
        store = ProjectionStore()
        projection = ToolProjection(store)
        messages = [ModelMessage('assistant', '', tool_calls=(ToolCall('r', 'read_tool_output', '{}'),)),
            ModelMessage('tool', 'page' * 500, tool_call_id='r'),
            ModelMessage('assistant', '', tool_calls=(
                ToolCall('r2', 'read', '{"mode":"output","handle":"h1"}'),
                ToolCall('r3', 'history', '{"action":"read","session_id":"current","message_id":"m1"}'),
            )),
            ModelMessage('tool', 'v2page' * 500, tool_call_id='r2'),
            ModelMessage('tool', 'v2hist' * 500, tool_call_id='r3'),
            ModelMessage('tool', 'a' * 6000, tool_call_id='a'),
            ModelMessage('tool', 'b' * 2000, tool_call_id='b')]
        result = await projection.fit(messages, 3600, reason='batch', token=CancellationToken())
        assert [m.tool_call_id for m in store.projected] == ['a']
        assert result[1] == messages[1] and result[3] == messages[3] and result[4] == messages[4]
        assert result[-1] == messages[-1]
    asyncio.run(check())


def test_fitting_batch_keeps_full_outputs_despite_old_character_threshold(database):
    _, _, _, run, _ = stack(database, ['echo', 'read_tool_output'], {'context_window_k': 10, 'max_tokens': 100000})
    body = 'COMPLETE ' * 600
    tools = registry(lambda args, context: ToolResult(body))
    for item in tool_output_tools(): tools.register(item)
    model = FakeModel([[call('echo', '{"text":"a"}', id='a'), call('echo', '{"text":"b"}', id='b')],
                       [ModelChunk('text', text='combined answer')]])
    run_once(database, 'w', model_factory=lambda _: model, registry_factory=lambda _: tools)
    assert [m.content for m in model.requests[1].messages if m.role == 'tool'] == [body, body]
    with database() as db:
        assert db.get(RunRecord, run.id).status == 'completed'
        assert db.query(ToolOutputRecord).count() == 0


def test_old_history_summary_makes_room_without_offloading_current_result(database):
    _, _, _, run, _ = stack(database, ['echo', 'read_tool_output'], {'context_window_k': 10, 'max_tokens': 100000, 'max_output_tokens': 15000})
    body = 'CURRENT-FACT ' * 850
    tools = registry(lambda args, context: ToolResult('old short result' if args['text'] == 'old' else body))
    for item in tool_output_tools(): tools.register(item)
    model = FakeModel([[ModelChunk('text', text='OLDER-EVIDENCE ' * 1350), call('echo', '{"text":"old"}', id='old')],
                       [call('echo', '{"text":"a"}', id='a')], [ModelChunk('text', text='combined answer')]])
    summary = FakeModel([[ModelChunk('text', text='The task requires combining the older evidence with the latest tool result.')]])
    run_once(database, 'w', model_factory=lambda _: model, compaction_model_factory=lambda: summary,
             registry_factory=lambda _: tools)
    assert len(summary.requests) == 1
    assert 'OLDER-EVIDENCE' in summary.requests[0].messages[-1].content
    assert [m.content for m in model.requests[2].messages if m.role == 'tool'] == [body]
    with database() as db:
        assert db.get(RunRecord, run.id).status == 'completed'
        assert db.query(ToolOutputRecord).count() == 0


def test_unrecoverable_oversize_fails_without_replacing_original(database):
    _, _, _, run, _ = stack(database, ['echo'], {'context_window_k': 4, 'max_tokens': 100000})
    body = 'x' * 30000
    model = FakeModel([[call('echo', '{"text":"a"}', id='a')]])
    run_once(database, 'w', model_factory=lambda _: model,
             registry_factory=lambda _: registry(lambda args, context: ToolResult(body)))
    with database() as db:
        assert db.get(RunRecord, run.id).status == 'failed'
        assert db.query(MessageRecord).filter_by(run_id=run.id, role='tool').one().content == body
        assert db.query(ToolOutputRecord).count() == 0


def test_durable_projection_checks_provenance_and_is_idempotent(database):
    from uuid import uuid4
    from nexus_core.platform import new_id, utc_now
    from nexus_platform.persistence.models import ToolInvocationRecord
    from test_compaction_recovery import durable_store
    _, _, _, run, _ = stack(database, ['echo', 'read_tool_output'])
    store = durable_store(database)
    raw = ModelMessage('tool', 'public evidence ' * 1000, tool_call_id='a')
    with database() as db, db.begin():
        db.add(ToolInvocationRecord(id=new_id(), run_id=run.id, operation_id='a', status='completed',
            input_summary={'tool_name': 'echo'}, output_summary={'text': raw.content[:4000]}, started_at=utc_now()))

    async def check():
        source_id = await store.message(raw)
        original = replace(raw, source_id=source_id)
        assert await store.project_tool_output(replace(original, source_id=str(uuid4()))) is None
        assert await store.project_tool_output(replace(original, content='forged public evidence')) is None
        assert await store.project_tool_output(replace(original, tool_call_id='foreign')) is None
        first = await store.project_tool_output(original)
        second = await store.project_tool_output(original)
        assert first == second and first.tool_output_id
        with database() as db:
            assert db.query(ToolOutputRecord).count() == 1
            source = db.get(MessageRecord, UUID(source_id))
            assert source.content == raw.content
            assert source.runtime_metadata['tool_output_id'] == first.tool_output_id
        # Child sources are in-memory, but still must match the actual completed invocation.
        assert await store.project_tool_output(replace(raw, content='wrong prefix'), ephemeral=True) is None
        assert (await store.project_tool_output(raw, ephemeral=True)).tool_output_id == first.tool_output_id
        with database() as db, db.begin():
            db.get(RunRecord, run.id).lease_owner = 'another-worker'
        from nexus_core.runtime import RuntimeFault
        with pytest.raises(RuntimeFault, match='interrupted'):
            await store.project_tool_output(original)
    asyncio.run(check())


def test_future_summary_uses_original_body_after_an_earlier_projection():
    from test_summary_first_context import assembler, prepare, Summary
    async def offload(projection, message):
        return (await projection.fit([message], 20, reason='test', token=CancellationToken()))[0]
    store, summary = ProjectionStore(), Summary()
    instance = assembler(summary, store)
    original = ModelMessage('tool', 'FACT-0: 10 ' + 'evidence ' * 1500, tool_call_id='old', source_id='old-result')
    projected = asyncio.run(offload(instance._tool_projection, original))
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'Compare results', source_id='goal'),
        ModelMessage('assistant', '', (ToolCall('old', 'echo', '{}'),), source_id='old-owner'),
        instance._tool_projection.restore(projected),
        ModelMessage('assistant', 'Older analysis ' * 300, source_id='analysis'),
        ModelMessage('assistant', '', (ToolCall('new', 'echo', '{}'),), source_id='new-owner'),
        ModelMessage('tool', 'FACT-1: 11', tool_call_id='new', source_id='new-result')]
    prepare(instance, history)
    assert 'FACT-0: 10' in summary.requests[0].messages[-1].content
    assert original.content == history[3].content


def test_child_store_delegates_only_when_its_reader_is_bound():
    from nexus_worker.subagent import ChildStore
    class Parent(ProjectionStore):
        async def project_tool_output(self, message, *, ephemeral=False):
            assert ephemeral
            return await super().project_tool_output(message)
    async def check():
        parent = Parent()
        raw = ModelMessage('tool', 'child evidence', tool_call_id='child')
        blocked = ChildStore(parent, False)
        assert await blocked.project_tool_output(raw) is None
        child = ChildStore(parent, True)
        assert (await child.project_tool_output(raw)).tool_output_id == 'host-owned'
        assert child.messages == [] and len(parent.projected) == 1
    asyncio.run(check())


def test_native_host_safety_cap_is_independent_of_request_classification():
    from test_tool_output_spill import Access, _echo_registry, _gateway
    from nexus_tools.gateway import OutputSpill
    async def check():
        access = Access()
        gateway = _gateway(_echo_registry('x' * 200001), access,
            {'echo': 'v1', 'read_tool_output': 'v1'}, OutputSpill(inline_limit=1000, preview_chars=500, page_chars=4000))
        gateway.defer_output_projection = True
        result = await gateway.execute(ToolCall('c', 'echo', '{}'), CancellationToken())
        assert not result.output_complete and result.tool_output_id is None
        assert result.data.startswith('x' * 200000) and '后续内容未保存' in result.data
        assert not access.spilled
    asyncio.run(check())


def test_protected_batch_leaves_no_checkpoint_room_avoids_pointless_paid_summary():
    from nexus_core.runtime import ExecutionBudget
    from test_summary_first_context import assembler, prepare, Summary
    store, summary = ProjectionStore(), Summary()
    history = [ModelMessage('system', 'rules'), ModelMessage('user', 'Compare results', source_id='goal'),
        ModelMessage('assistant', '', (ToolCall('old', 'echo', '{}'),), source_id='old-owner'),
        ModelMessage('tool', 'OLD-FACT ' * 150, tool_call_id='old', source_id='old-result'),
        ModelMessage('assistant', '', (ToolCall('new', 'echo', '{}'),), source_id='new-owner'),
        ModelMessage('tool', 'x' * 4690, tool_call_id='new', source_id='new-result')]
    current, wire, _, _, _ = prepare(assembler(summary, store), history, force=False,
        budget=ExecutionBudget(max_context_tokens=2000, max_output_tokens=400))
    assert summary.requests == []  # the projected request already fits, so no model call is needed
    assert [m.tool_call_id for m in store.projected] == ['new']
    assert any(name == 'context.tool_output_projected' and data['reason'] == 'protected_summary_envelope'
               for name, data in store.events)
    assert current[-1].content == history[-1].content
    assert wire[-1].content == 'artifact:host-owned'


def test_v2_public_tools_offload_marker_and_compaction_history_note(database):
    from nexus_core.native import NativePolicy
    from nexus_core.runtime import ExecutionBudget, RuntimeProgress
    from nexus_runtimes.native.context.assembler import ContextAssembler
    from nexus_tools.builtins.conversations import conversation_tools
    from nexus_tools.public import project_public

    # 1. ContextAssembler.freeze recognizes projected `history` with `read` action and formats v2 recovery note.
    originals = {t.definition.name: t.definition for t in conversation_tools()}
    public_defs = project_public(originals)
    store = ProjectionStore()
    from test_summary_first_context import Summary
    summary = Summary()
    ctx_assembler = ContextAssembler(summary, store, NativePolicy())
    ctx_assembler.freeze(public_defs)
    assert store.history_reader_enabled is True
    assert store.history_reader_public is True

    search_only = project_public({'search_conversations': originals['search_conversations']})
    store_no_read = ProjectionStore()
    ContextAssembler(None, store_no_read, NativePolicy()).freeze(search_only)
    assert store_no_read.history_reader_enabled is False

    history = [
        ModelMessage('system', 'rules'),
        ModelMessage('user', 'Old goal ' * 80, source_id='msg-old-1'),
        ModelMessage('assistant', 'Old reply ' * 80, source_id='msg-old-2'),
        ModelMessage('user', 'Current question', source_id='msg-cur-1'),
    ]
    compacted, removed = asyncio.run(ctx_assembler.compact(
        history, token=CancellationToken(),
        budget=ExecutionBudget(max_context_tokens=4000, max_output_tokens=200),
        progress=RuntimeProgress(), force=True, turn=1, definitions=public_defs,
    ))
    assert removed > 0
    assert 'use history(action="read", session_id="current", message_id="<source_id>")' in compacted[1].content

    # 2. DurableRuntimeStore.project_tool_output emits `read(mode="output", ...)` in public_tools_v2 runs.
    _, _, _, run, _ = stack(database, ['echo', 'read_tool_output'], {'context_window_k': 4, 'max_tokens': 100000})
    huge = 'PAYLOAD-LINE ' * 1200
    tools = registry(lambda args, context: ToolResult(huge))
    for item in tool_output_tools():
        tools.register(item)
    model = FakeModel([[call('echo', '{"text":"x"}', id='big1')], [ModelChunk('text', text='ok')]])
    assert run_once(database, 'w', model_factory=lambda _: model, registry_factory=lambda _: tools)
    second_turn_tools = [m.content for m in model.requests[1].messages if m.role == 'tool']
    assert second_turn_tools
    assert 'Call read(mode="output", handle="' in second_turn_tools[0]
    assert 'read_tool_output' not in second_turn_tools[0]
