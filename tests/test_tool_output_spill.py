"""Externalized tool output (P2): gateway spill, paged reads bound to the Run, and budget-based view reduction."""
import asyncio
import json
import re
from uuid import uuid4

from nexus_core.runtime import ModelChunk, ModelMessage, ToolCall, ToolDefinition, ToolResult
from nexus_core.platform import Principal
from nexus_platform.persistence.models import ToolOutputRecord
from nexus_platform.runs.service import create_run
from nexus_runtimes.native.context.tool_history import trim_tool_history
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_tools.builtins.tool_output import tool_output_tools
from nexus_tools.gateway import AuthorizedToolGateway, OutputSpill
from nexus_tools.registry import RegisteredTool, ToolRegistry
from nexus_worker.__main__ import run_once

from test_platform import database  # noqa: F401 (pytest fixture)
from test_native_runtime import FakeModel, call, registry, stack

HANDLE = re.compile(r'artifact:([0-9a-f-]{36})')


class Access:
    """Minimal access port: records what the gateway persists, grants every binding."""
    def __init__(self):
        self.spilled, self.finished = [], []

    async def authorize(self, name, version):
        return 'binding-' + name

    async def start(self, call, binding_id):
        return str(uuid4())

    async def finish(self, invocation_id, status, summary, error_code):
        self.finished.append(summary)

    async def denied(self, name):
        pass

    async def spill(self, invocation_id, content):
        self.spilled.append(content)
        return str(uuid4())


def _echo_registry(output):
    tools = ToolRegistry()
    tools.register(RegisteredTool(ToolDefinition('echo', 'Echo', {'type': 'object', 'properties': {},
        'additionalProperties': False}), lambda arguments, context: ToolResult(output), lambda r: r.data))
    for tool in tool_output_tools():
        tools.register(tool)
    return tools


def _gateway(tools, access, bindings, spill):
    return AuthorizedToolGateway(tools, access, bindings, run_id=str(uuid4()), session_id=str(uuid4()),
                                 tenant_id=str(uuid4()), services=None, spill=spill)


def test_large_output_is_spilled_and_only_preview_reaches_the_run_when_reader_is_bound():
    access = Access()
    gateway = _gateway(_echo_registry('A' * 3000 + 'TAIL'), access, {'echo': 'v1', 'read_tool_output': 'v1'},
                       OutputSpill(inline_limit=2000, preview_chars=50, page_chars=4000))
    result = asyncio.run(gateway.execute(ToolCall('c1', 'echo', '{}'), CancellationToken()))
    assert len(access.spilled) == 1 and access.spilled[0].endswith('TAIL')  # full text went to the store
    assert 'TAIL' not in result.data and result.data.startswith('A' * 50)
    assert HANDLE.search(result.data)
    assert access.finished == [result.data]  # events carry the same public projection


def test_output_within_inline_limit_is_kept_whole_when_reader_is_bound():
    access = Access()
    gateway = _gateway(_echo_registry('B' * 3500), access, {'echo': 'v1', 'read_tool_output': 'v1'},
                       OutputSpill(inline_limit=4000, preview_chars=50, page_chars=4000))
    result = asyncio.run(gateway.execute(ToolCall('c1', 'echo', '{}'), CancellationToken()))
    assert access.spilled == [] and result.data == 'B' * 3500


def test_without_reader_binding_the_previous_4000_char_cap_still_applies():
    access = Access()
    gateway = _gateway(_echo_registry('C' * 5000), access, {'echo': 'v1'},
                       OutputSpill(inline_limit=2000, preview_chars=50, page_chars=4000))
    result = asyncio.run(gateway.execute(ToolCall('c1', 'echo', '{}'), CancellationToken()))
    assert access.spilled == [] and len(result.data) == 4000


def test_reader_output_is_never_externalized():
    access = Access()
    tools = ToolRegistry()
    for tool in tool_output_tools():
        tools.register(RegisteredTool(tool.definition, lambda arguments, context: ToolResult('D' * 3000),
                                      lambda r: r.data))
    gateway = _gateway(tools, access, {'read_tool_output': 'v1'},
                       OutputSpill(inline_limit=2000, preview_chars=50, page_chars=4000))
    result = asyncio.run(gateway.execute(ToolCall('c1', 'read_tool_output', '{"handle":"%s"}' % ('0' * 36)), CancellationToken()))
    assert access.spilled == [] and result.data == 'D' * 3000


def test_budget_trim_reduces_old_large_results_and_keeps_latest_results():
    messages = [
        ModelMessage('user', 'question'),
        ModelMessage('assistant', '', tool_calls=(ToolCall('a', 'echo', '{}'),)),
        ModelMessage('tool', 'first line\n' + 'long body ' * 200, tool_call_id='a'),
        ModelMessage('assistant', '', tool_calls=(ToolCall('b', 'echo', '{}'),)),
        ModelMessage('tool', 'second result', tool_call_id='b'),
    ]
    trimmed = trim_tool_history(messages, token_budget=200)
    assert trimmed[2].content == '[echo] (2,011 chars result)'
    assert trimmed[4].content == 'second result'  # newest exchange, untouched
    assert messages[2].content == 'first line\n' + 'long body ' * 200  # the source history is not modified
    assert trim_tool_history(messages, token_budget=10000) == messages  # enough budget, untouched


def test_end_to_end_spill_then_page_within_the_same_run(database):
    principal, tenant, session, run, _ = stack(database, ['echo', 'read_tool_output'], {'max_tokens': 100000, 'context_window_k': 10})
    body = 'A' * 40000 + 'SECRET-TAIL'
    async def echo(arguments, context):
        return ToolResult(body)
    tools = registry(echo)
    for tool in tool_output_tools():
        tools.register(tool)

    async def reader_turn():
        # Callable turns are async generators; the handle is only known from the request just sent.
        handle = HANDLE.search(next(m.content for m in model.requests[-1].messages if m.role == 'tool')).group(1)
        yield ModelChunk('tool_call', tool_call=ToolCall('read-1', 'read', json.dumps({'mode': 'output', 'handle': handle, 'offset': 0})))
        yield ModelChunk('done', finish_reason='tool_calls')
    model = FakeModel([[call('echo', '{"text":"go"}', id='echo-1')], reader_turn, [ModelChunk('text', text='final')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: tools)

    spilled = next(m.content for m in model.requests[1].messages if m.role == 'tool')
    assert len(spilled) < len(body) and HANDLE.search(spilled)
    assert len(model.requests) == 3
    page = next(m.content for m in model.requests[2].messages if m.role == 'tool' and m.tool_call_id == 'read-1')
    assert page.startswith('A' * 1000) and 'SECRET-TAIL' not in page
    assert 'offset=4000' in page
    with database() as db:
        row = db.query(ToolOutputRecord).one()
        assert row.content == body and row.size_chars == len(body) and row.run_id == run.id
        from nexus_platform.persistence.models import MessageRecord, RunRecord, ToolInvocationRecord
        source = db.query(MessageRecord).filter_by(run_id=run.id, role='tool').order_by(MessageRecord.sequence).first()
        assert source.content == body and source.runtime_metadata['tool_output_id'] == str(row.id)
        assert db.get(RunRecord, run.id).status == 'completed'
        assert db.query(ToolInvocationRecord).filter_by(run_id=run.id).count() == 2
        assert sum(bool(HANDLE.search(m.content)) for m in model.requests[2].messages if m.role == 'tool') == 1


def test_handle_from_another_run_is_not_found(database):
    principal, tenant, session, run, _ = stack(database, ['echo', 'read_tool_output'], {'max_tokens': 100000, 'context_window_k': 4})
    async def echo(arguments, context):
        return ToolResult('E' * 20000)
    tools = registry(echo)
    for tool in tool_output_tools():
        tools.register(tool)
    first = FakeModel([[call('echo', '{"text":"go"}')], [ModelChunk('text', text='first')]])
    run_once(database, 'worker', model_factory=lambda _: first, registry_factory=lambda _: tools)
    with database() as db:
        handle = str(db.query(ToolOutputRecord.id).scalar())
    with database() as db:
        create_run(db, principal, tenant.id, session.id, message='Again', idempotency_key='again')

    async def reader_turn():
        yield ModelChunk('tool_call', tool_call=ToolCall('read-x', 'read', json.dumps({'mode': 'output', 'handle': handle, 'offset': 0})))
        yield ModelChunk('done', finish_reason='tool_calls')
    later = FakeModel([reader_turn, [ModelChunk('text', text='nope')]])
    run_once(database, 'worker', model_factory=lambda _: later, registry_factory=lambda _: tools,
             compaction_model_factory=lambda: FakeModel([[ModelChunk('text', text='Prior answer retained; continue the task.')]]))
    result = next(m.content for m in later.requests[1].messages if m.role == 'tool' and m.tool_call_id == 'read-x')
    assert result == 'tool_output_not_found'


def test_without_reader_bound_fitting_result_is_kept_whole_end_to_end(database):
    principal, tenant, session, run, _ = stack(database, ['echo'])
    async def echo(arguments, context):
        return ToolResult('F' * 5000)
    model = FakeModel([[call('echo', '{"text":"go"}')], [ModelChunk('text', text='ok')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry(echo))
    content = next(m.content for m in model.requests[1].messages if m.role == 'tool')
    assert content == 'F' * 5000 and 'artifact:' not in content
    with database() as db:
        assert db.query(ToolOutputRecord).count() == 0


def test_repeated_long_tool_results_are_summarized_before_leaving_context(database):
    from nexus_platform.persistence.models import MessageRecord, RunRecord, RunTrajectoryRecord, ToolInvocationRecord
    _, _, _, run, _ = stack(database, ['echo'], {'max_tokens': 100000, 'context_window_k': 2})
    body = 'stable result with details\n' * 100
    model = FakeModel([[call('echo', '{"text":"same"}', id='old')],
                       [call('echo', '{"text":"same"}', id='new')],
                       [ModelChunk('text', text='done')]])
    summary = FakeModel([[ModelChunk('text', text='The first tool result was stable with details.')]])
    run_once(database, 'worker', model_factory=lambda _: model, compaction_model_factory=lambda: summary,
             registry_factory=lambda _: registry(lambda arguments, context: ToolResult(body)))
    with database() as db:
        row = db.get(RunRecord, run.id)
        assert row.status == 'completed', (row.error_code, row.error_details)
    sent = {m.tool_call_id: m.content for m in model.requests[2].messages if m.role == 'tool'}
    assert 'old' not in sent
    assert 'stable result with details' in summary.requests[0].messages[-1].content
    assert sent['new'] == body and len(model.requests) == 3
    with database() as db:
        assert db.get(RunRecord, run.id).status == 'completed'
        traces = db.query(RunTrajectoryRecord).filter_by(run_id=run.id).order_by(RunTrajectoryRecord.sequence).all()
        saved_view = {m['tool_call_id']: m['content'] for m in traces[-1].request_snapshot['messages'] if m['role'] == 'tool'}
        assert saved_view == sent
        # Both real executions happened; shortening the model context is never a tool-result cache.
        assert db.query(ToolInvocationRecord).filter_by(run_id=run.id, status='completed').count() == 2
        source = db.query(MessageRecord).filter_by(run_id=run.id, role='tool').all()
        assert len(source) == 2 and all(row.content == body for row in source)


def test_tool_handler_cannot_assign_a_host_output_reference():
    access = Access()
    tools = registry(lambda args, ctx: ToolResult('short', tool_output_id=str(uuid4()), output_complete=False))
    gateway = _gateway(tools, access, {'echo': 'v1', 'read_tool_output': 'v1'},
                       OutputSpill(inline_limit=2000, preview_chars=50, page_chars=4000))
    result = asyncio.run(gateway.execute(ToolCall('call', 'echo', '{"text":"go"}'), CancellationToken()))
    assert result.data == 'short' and result.tool_output_id is None and result.output_complete
