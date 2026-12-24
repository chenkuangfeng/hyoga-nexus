from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from test_platform import database, create_agent_stack
from nexus_api.main import app
from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal, new_id, utc_now
from nexus_core.runtime import ModelChunk, ModelMessage, ModelRequest, RuntimeFault, ToolCall, ToolDefinition, ToolDisposition, ToolResult
from nexus_platform.agents.service import create_agent
from nexus_platform.errors import Conflict
from nexus_platform.models.service import create_model_profile
from nexus_platform.persistence.models import (AuditRecord, InputRequestRecord, MemoryDraftRecord, MessageRecord,
    NativeRunStateRecord, OutboxRecord, RunRecord, ToolInvocationRecord, WorkingCheckpointRecord)
from nexus_platform.runs.execution import prepare_execution, respond_input
from nexus_platform.runs.service import claim_next, create_run, list_events, request_cancel
from nexus_platform.sessions.service import create_session
from nexus_platform.tenants.service import create_tenant
from nexus_platform.authz.resources import grant_resource, register_resource, revoke_resource_grant
from nexus_runtimes.native.models.openai_compatible import OpenAICompatibleModel
from nexus_tools.registry import RegisteredTool, ToolRegistry
from nexus_worker.__main__ import run_once
from nexus_worker.native import DeploymentCredentialResolver


class FakeModel:
    def __init__(self, turns):
        self.turns = iter(turns)
        self.requests = []
        self.closed = False

    async def stream(self, request):
        self.requests.append(request)
        current = next(self.turns)
        if callable(current):
            async for chunk in current():
                yield chunk
            return
        for chunk in current:
            yield chunk
        yield ModelChunk('done', finish_reason='tool_calls' if any(chunk.kind == 'tool_call' for chunk in current) else 'stop')

    async def close(self):
        self.closed = True


def call(name, arguments='{}', id=None):
    return ModelChunk('tool_call', tool_call=ToolCall(id or str(new_id()), name, arguments))


def stack(factory, names=(), budgets=None, shared=False, message=None):
    if message is None:
        message = 'Hello, use the configured tools' if names else 'Hello'
    principal = Principal('native-owner', 'test')
    budgets = dict(budgets or {'max_tokens': 100000})
    window = budgets.pop('context_window_k', 200)
    timeout = budgets.pop('model_timeout_seconds', None)
    with factory() as db:
        tenant = create_tenant(db, principal, 'Native')
        source = create_tenant(db, principal, 'Tools') if shared else tenant
        with db.begin():
            for name in names:
                register_resource(db, tenant_id=source.id, kind='tool', resource_id=name, version_id='v1')
        grants = []
        if shared:
            for name in names:
                grants.append(grant_resource(db, principal, source_tenant_id=source.id,
                    target_tenant_id=tenant.id, kind='tool', resource_id=name, permissions=['use']))
        if timeout is not None:
            from nexus_platform.runs import space_settings
            values = space_settings.load(db, principal, tenant.id)
            values['defaults']['budgets']['model_timeout_seconds'] = max(1, timeout)
            values['defaults']['behavior']['model_retries'] = 0
            space_settings.save(db, principal, tenant.id, values['defaults'], values['version'])
        model = create_model_profile(db, principal, tenant.id, name='model', provider='test', model_name='fake', options={'context_window_k': window})
        agent = create_agent(db, principal, tenant.id, name='Native', description='', runtime_type='native',
            instructions='Use only authorized tools.', model_profile_id=model.id,
            budgets=budgets or {'max_tokens': 100000}, bindings=[{'kind': 'tool', 'resource_id': name,
                'resource_version_id': 'v1', 'source_tenant_id': str(source.id), 'config': {}} for name in names])
        session = create_session(db, principal, tenant.id, agent_id=agent.id)
        run, _ = create_run(db, principal, tenant.id, session.id, message=message, idempotency_key='first')
    return principal, tenant, session, run, grants


def run_row(factory, id):
    with factory() as db:
        return db.get(RunRecord, id)


def registry(handler, *, name='echo', side_effects=False, timeout=15):
    result = ToolRegistry()
    result.register(RegisteredTool(ToolDefinition(name, 'Echo', {'type': 'object', 'properties': {
        'text': {'type': 'string'}}, 'required': ['text'], 'additionalProperties': False},
        side_effects=side_effects, timeout_seconds=timeout), handler, lambda result: result.data))
    return result


def test_multitool_bad_arguments_hooks_and_session_history(database):
    principal, tenant, session, run, _ = stack(database, ['echo'])
    invoked = []
    async def echo(args, context):
        invoked.append(args['text'])
        return ToolResult(args['text'])
    model = FakeModel([[call('echo', '{bad'), call('echo', '{"text": 3}'), call('echo', '{"text":"a"}'), call('echo', '{"text":"b"}')],
                       [ModelChunk('text', text='Finished')]])
    phases = []
    async def hook(event):
        phases.append(event.phase)
        if event.phase == 'model.before':
            raise ValueError('private diagnostic')
    assert run_once(database, 'worker', model_factory=lambda _: model,
                    registry_factory=lambda _: registry(echo), hooks=(hook,))
    assert invoked == ['a', 'b']
    assert model.closed
    assert run_row(database, run.id).status == 'completed'
    assert not run_once(database, 'worker', model_factory=lambda _: model)
    assert {'agent.before', 'agent.after', 'turn.before', 'turn.after', 'model.before', 'model.after', 'tool.before', 'tool.after'} <= set(phases)
    with database() as db:
        invocations = list(db.scalars(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id).order_by(ToolInvocationRecord.started_at)))
        assert [row.status for row in invocations] == ['failed', 'failed', 'completed', 'completed']
        # '{bad' is cut off (unclosed): refused as truncated, never repaired (tool-call-hardening A).
        assert invocations[0].error_code == 'tool_arguments_truncated'
        assert invocations[1].error_code == 'tool_arguments_invalid'
    with database() as db:
        events = list_events(db, principal, tenant.id, run.id, 0)
        assert [event.sequence for event in events] == list(range(1, len(events) + 1))
        assert 'private diagnostic' not in str([event.payload for event in events])
    with database() as db:
        second, _ = create_run(db, principal, tenant.id, session.id, message='Continue', idempotency_key='second')
        second_id = second.id
        # A busy session queues the overlapping submission behind the Runs already admitted.
        overlap, _ = create_run(db, principal, tenant.id, session.id, message='Overlap', idempotency_key='overlap')
        assert overlap.status == 'queued'
        db.rollback()
    next_model = FakeModel([[ModelChunk('text', text='Again')]])
    run_once(database, 'worker', model_factory=lambda _: next_model, registry_factory=lambda _: registry(echo))
    assert any(message.content == 'Finished' for message in next_model.requests[0].messages)
    # Hermes continuation keeps prior complete exchanges as context, without executing them.
    assert any(message.role == 'tool' for message in next_model.requests[0].messages)
    assert run_row(database, second_id).status == 'completed'


def test_waiting_input_keeps_plan_and_memory_draft_without_checkpoint(database):
    principal, tenant, session, run, _ = stack(database, ['ask_user', 'todo', 'save_checkpoint', 'propose_memory_draft'], message='记住并问我市场')
    model = FakeModel([[call('plan', '{"op":"set","items":[{"text":"remember this task","status":"pending"}]}'),
                       call('memory', '{"action":"propose","kind":"sop","diff":"proposed only"}'),
                       call('ask_user', '{"question":"Which market?"}')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run.id).status == 'waiting_input'
    with database() as db:
        request = db.scalar(select(InputRequestRecord).where(InputRequestRecord.run_id == run.id))
        assert db.get(WorkingCheckpointRecord, session.id) is None
        assert db.get(NativeRunStateRecord, run.id).progress['state']['todos'][0]['text'] == 'remember this task'
        draft = db.scalar(select(MemoryDraftRecord))
        assert draft.status == 'pending_review'
        assert draft.source_run_id == run.id
        assert db.get(NativeRunStateRecord, run.id).progress['turns'] == 1
    with database() as db:
        respond_input(db, principal, tenant.id, run.id, request.id, 'A shares', 'answer-1')
        respond_input(db, principal, tenant.id, run.id, request.id, 'A shares', 'answer-1')
        with pytest.raises(Conflict):
            respond_input(db, principal, tenant.id, run.id, request.id, 'US', 'answer-2')
    resumed = FakeModel([[ModelChunk('text', text='Understood')]])
    run_once(database, 'worker', model_factory=lambda _: resumed)
    assert run_row(database, run.id).status == 'completed'
    assert not run_once(database, 'worker')
    assert not any(message.context_source == 'session:checkpoint'
               for message in resumed.requests[0].messages)
    system = resumed.requests[0].messages[0].content
    assert system.startswith('## Core behavior\n') and system.count('## Core behavior') == 1
    assert '## Agent role\nUse only authorized tools.\n\n## Communication' in system
    assert 'proposed only' not in resumed.requests[0].messages[0].content
    assert sum(message.content == 'A shares' for message in resumed.requests[0].messages) == 1
    with database() as db:
        assert db.get(NativeRunStateRecord, run.id).progress['turns'] == 2


def test_revoke_grant_between_calls_denies_next_call(database):
    principal, tenant, _, run, grants = stack(database, ['echo'], shared=True)
    seen = []
    async def echo(args, context):
        seen.append(args['text'])
        with database() as db:
            revoke_resource_grant(db, principal, grants[0].id)
        return ToolResult('first result')
    model = FakeModel([[call('echo', '{"text":"first"}'), call('echo', '{"text":"denied"}')], [ModelChunk('text', text='Denied')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry(echo))
    assert seen == ['first']
    with database() as db:
        rows = list(db.scalars(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id).order_by(ToolInvocationRecord.started_at)))
        assert rows[1].error_code == 'tool_authorization_denied'
        denial = db.scalar(select(AuditRecord).where(AuditRecord.action == 'tool.denied'))
        assert denial.result == 'denied'
    # Context containing now-revoked data must not be sent to another model turn.
    assert run_row(database, run.id).error_code == 'run_authorization_denied'


@pytest.mark.parametrize('side_effects,expected', [(False, 'cancelled'), (True, 'interrupted')])
def test_tool_cancellation_classifies_uncertain_side_effects(database, side_effects, expected):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    async def echo(args, context):
        with database() as db:
            request_cancel(db, principal, tenant.id, run.id)
        await asyncio.sleep(20)
        return ToolResult('should not finish')
    model = FakeModel([[call('echo', '{"text":"go"}')]])
    run_once(database, 'worker', model_factory=lambda _: model,
        registry_factory=lambda _: registry(echo, side_effects=side_effects))
    assert run_row(database, run.id).status == expected
    with database() as db:
        invocation = db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id))
        assert invocation.status == expected
    assert model.closed


def test_active_model_cancellation_closes_stream(database):
    principal, tenant, _, run, _ = stack(database)
    closed = []
    async def stream():
        try:
            yield ModelChunk('text', text='partial')
            with database() as db:
                request_cancel(db, principal, tenant.id, run.id)
            await asyncio.sleep(20)
        finally:
            closed.append(True)
    model = FakeModel([stream])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run.id).status == 'cancelled'
    assert closed and model.closed


@pytest.mark.parametrize('budgets,turns,code', [
    ({'max_rounds': 1}, [[call('unknown')]], 'budget_exhausted'),
    ({'max_tokens': 1}, [[ModelChunk('text', text='too much')]], 'budget_exhausted'),
])
def test_engine_budgets_end_explicitly(database, budgets, turns, code):
    _, _, _, run, _ = stack(database, budgets=budgets)
    model = FakeModel(turns)
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run.id).error_code == code
    assert model.closed


def test_model_timeout_and_lost_worker_do_not_replay(database):
    _, _, _, run, _ = stack(database, budgets={'model_timeout_seconds': 0.02})
    async def hanging():
        await asyncio.sleep(20)
        yield ModelChunk('text', text='late')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([hanging]))
    assert run_row(database, run.id).error_code == 'model_timeout'
    principal = Principal('other-owner', 'test')
    tenant, _, _, session = create_agent_stack(database, principal)
    with database() as db:
        recover_run, _ = create_run(db, principal, tenant.id, session.id, message='Recover', idempotency_key='recover')
        task = claim_next(db, 'lost-worker')
    context = prepare_execution(database, task, 'lost-worker')
    with database() as db, db.begin():
        outbox = db.get(OutboxRecord, task)
        outbox.lease_until = utc_now()
        db.add(ToolInvocationRecord(id=new_id(), run_id=recover_run.id, operation_id='side-effect',
            status='running', input_summary={}, output_summary={}, started_at=utc_now()))
    model = FakeModel([])
    run_once(database, 'recovery-worker', model_factory=lambda _: model)
    assert not model.requests
    assert run_row(database, recover_run.id).status == 'interrupted'
    with database() as db:
        assert db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == context.run_id)).status == 'interrupted'


def test_sse_replay_cursor_input_and_session_isolation(database):
    principal, tenant, session, run, _ = stack(database, ['ask_user'], message='问我问题')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('ask_user', '{"question":"Choose"}')]]))
    app.state.session_factory = database
    def override_db():
        with database() as db:
            yield db
    app.dependency_overrides[get_database_session] = override_db
    identity = {'principal': principal}
    app.dependency_overrides[get_principal] = lambda: identity['principal']
    base = f'/api/v1/tenants/{tenant.id}/runs/{run.id}'
    try:
        with TestClient(app) as client:
            pending = client.get(base + '/input').json()
            assert pending['question'] == 'Choose'
            with client.stream('GET', base + '/events', headers={'Accept': 'text/event-stream', 'Last-Event-ID': '2'}) as response:
                assert response.status_code == 200
                text = ''.join(response.iter_text())
            assert 'id: 1\n' not in text
            assert 'event: run.event' in text and 'input.requested' in text
            assert client.get(base + '/events', headers={'Last-Event-ID': 'bad'}).status_code == 422
            body = {'input_request_id': pending['input_request_id'], 'response': 'yes'}
            assert client.post(base + '/input', json=body, headers={'Idempotency-Key': 'respond'}).status_code == 202
            assert client.post(base + '/input', json=body, headers={'Idempotency-Key': 'respond'}).status_code == 202
            history_url = f'/api/v1/tenants/{tenant.id}/sessions/{session.id}/messages'
            assert sum(row['content'] == 'yes' for row in client.get(history_url).json()['messages']) == 1
            identity['principal'] = Principal('stranger', 'test')
            assert client.get(base + '/events', headers={'Accept': 'text/event-stream'}).status_code == 404
            assert client.get(history_url).status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.state.session_factory = None


def test_provider_fragmented_calls_usage_and_error_redaction():
    async def verify():
        requests = []
        def transport(request):
            requests.append(json.loads(request.content))
            chunks = [
                {'choices': [{'delta': {'content': 'Hi'}, 'index': 0, 'finish_reason': None}]},
                {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'call_1', 'type': 'function',
                    'function': {'name': 'echo', 'arguments': '{"text":'}}]}, 'index': 0, 'finish_reason': None}]},
                {'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': '"ok"}'}}]},
                    'index': 0, 'finish_reason': 'tool_calls'}]},
                {'choices': [], 'usage': {'prompt_tokens': 4, 'completion_tokens': 3, 'total_tokens': 7}},
            ]
            body = ''.join('data: ' + json.dumps({'id': 'stream', 'object': 'chat.completion.chunk',
                'created': 1, 'model': 'fake', **chunk}) + '\n\n' for chunk in chunks) + 'data: [DONE]\n\n'
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=body)
        model = OpenAICompatibleModel(model='fake', api_key='private-value', http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
        request = ModelRequest((ModelMessage('user', 'Hello'),), (), 100)
        chunks = [chunk async for chunk in model.stream(request)]
        assert [chunk.tool_call for chunk in chunks if chunk.kind == 'tool_call'] == [ToolCall('call_1', 'echo', '{"text":"ok"}')]
        assert any(chunk.total_tokens == 7 for chunk in chunks)
        assert chunks[-1].finish_reason == 'tool_calls'
        await model.close()
        def broken(request):
            return httpx.Response(429, json={'error': {'message': 'private-value', 'type': 'rate_limit', 'code': 'rate_limit'}})
        model = OpenAICompatibleModel(model='fake', api_key='private-value', http_client=httpx.AsyncClient(transport=httpx.MockTransport(broken)))
        with pytest.raises(RuntimeFault) as error:
            _ = [chunk async for chunk in model.stream(request)]
        assert str(error.value) == 'model_rate_limited'
        assert 'private-value' not in str(error.value)
        await model.close()
    asyncio.run(verify())


def test_environment_credentials_are_allowlisted_and_not_repr(deployment_config):
    from nexus_core.platform import CredentialRef
    deployment_config('')
    reference = CredentialRef(new_id(), 'environment', 'env://MODEL_TEST_KEY', 'tenant')
    resolver = DeploymentCredentialResolver()
    with pytest.raises(RuntimeFault):
        resolver.resolve(reference, principal_id=new_id(), run_id=new_id())
    deployment_config('[model_credentials]\nMODEL_TEST_KEY = "private-value"\n')
    lease = resolver.resolve(reference, principal_id=new_id(), run_id=new_id())
    assert 'private-value' not in repr(lease)
    assert lease.reveal_for_call() == 'private-value'


def test_context_compaction_preserves_tool_exchanges_and_original_messages(database):
    from nexus_runtimes.native.context import compact_history, resolve_incomplete_exchanges
    original = (ModelMessage('system', 'Rules'), ModelMessage('user', 'a' * 2000),
        ModelMessage('assistant', 'b' * 2000), ModelMessage('user', 'Current question'),
        ModelMessage('assistant', '', (ToolCall('one', 'echo', '{}'),)),
        ModelMessage('tool', 'result', tool_call_id='one'))
    compacted, removed = compact_history(original, 1000)
    assert removed == 2
    assert compacted[-3:] == original[-3:]
    assert 'partial' in compacted[1].content
    assert len(original[1].content) == 2000
    incomplete = resolve_incomplete_exchanges((original[-2], ModelMessage('user', 'Continue after crash')))
    assert incomplete[1].role == 'tool'
    assert incomplete[1].tool_call_id == 'one'
    assert 'unknown' in incomplete[1].content
    principal, tenant, session, run, _ = stack(database)
    other_session = None
    with database() as db:
        other_session = create_session(db, principal, tenant.id, agent_id=session.agent_id)
        from nexus_platform.runs.execution import add_message
        with db.begin():
            db.add(MessageRecord(id=new_id(), session_id=other_session.id, sequence=1, role='user',
                                 content='foreign session private text', runtime_metadata={}, created_at=utc_now()))
    model = FakeModel([[ModelChunk('text', text='Safe')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert 'foreign session private text' not in str(model.requests)


def test_tool_timeout_exit_and_continuation_protocol(database):
    principal, tenant, session, run, _ = stack(database, ['echo'])
    async def slow(args, context):
        await asyncio.sleep(20)
        return ToolResult('late')
    model = FakeModel([[call('echo', '{"text":"go"}')], [ModelChunk('text', text='timeout handled')]])
    run_once(database, 'worker', model_factory=lambda _: model,
             registry_factory=lambda _: registry(slow, timeout=0.02))
    assert run_row(database, run.id).status == 'completed'
    with database() as db:
        assert db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id)).error_code == 'tool_timeout'
    with database() as db:
        second, _ = create_run(db, principal, tenant.id, session.id, message='Next', idempotency_key='next')
    async def continuing(args, context):
        return ToolResult('ok', continuation='Continue with evidence')
    model = FakeModel([[call('echo', '{"text":"a"}'), call('echo', '{"text":"b"}')], [ModelChunk('text', text='complete')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry(continuing))
    roles = [message.role for message in model.requests[1].messages]
    assert roles[-4:] == ['assistant', 'tool', 'tool', 'user']
    with database() as db:
        third, _ = create_run(db, principal, tenant.id, session.id, message='Exit', idempotency_key='exit')
    async def exit_tool(args, context):
        return ToolResult('explicit failure', disposition=ToolDisposition.EXIT, exit_status='failed', error_code='explicit_exit')
    model = FakeModel([[call('echo', '{"text":"go"}')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry(exit_tool))
    assert run_row(database, third.id).status == 'failed'
    assert run_row(database, third.id).error_code == 'explicit_exit'


def test_waiting_cancel_and_unbound_tools_cannot_execute(database):
    principal, tenant, _, run, _ = stack(database, ['ask_user'], message='问我问题')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('ask_user', '{"question":"Proceed?"}')]]))
    with database() as db:
        pending = db.scalar(select(InputRequestRecord).where(InputRequestRecord.run_id == run.id))
    with database() as db:
        request_cancel(db, principal, tenant.id, run.id)
        with pytest.raises(Conflict):
            respond_input(db, principal, tenant.id, run.id, pending.id, 'yes', 'answer')
    assert run_row(database, run.id).status == 'cancelled'
    assert not run_once(database, 'worker')
    _, _, _, second, _ = stack(database, [])
    seen = []
    async def forbidden(args, context):
        seen.append(True)
        return ToolResult('forbidden')
    model = FakeModel([[call('echo', '{"text":"go"}')], [ModelChunk('text', text='No access')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry(forbidden))
    assert not seen
    with database() as db:
        assert db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == second.id)).error_code == 'tool_not_registered'


def test_duration_budget_and_incomplete_provider_stream(database):
    _, _, _, run, _ = stack(database, ['echo'], budgets={'max_seconds': 1})
    async def slow(args, context):
        await asyncio.sleep(20)
        return ToolResult('late')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('echo', '{"text":"go"}')]]),
             registry_factory=lambda _: registry(slow))
    assert run_row(database, run.id).error_code == 'budget_exhausted'
    _, _, _, second, _ = stack(database)
    async def broken_stream():
        yield ModelChunk('text', text='incomplete')
    model = FakeModel([broken_stream])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, second.id).error_code == 'model_stream_invalid'
    assert model.closed


@pytest.mark.parametrize('failure,expected', [('timeout', 'model_timeout'), ('invalid', 'model_stream_invalid'), ('context', 'model_context_exceeded')])
def test_provider_deadline_invalid_stream_and_context_errors(failure, expected):
    async def verify():
        def transport(request):
            if failure == 'timeout':
                raise httpx.ReadTimeout('private-value', request=request)
            if failure == 'context':
                return httpx.Response(400, json={'error': {'message': 'private-value', 'type': 'invalid_request_error', 'code': 'context_length_exceeded'}})
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content='data: [DONE]\n\n')
        model = OpenAICompatibleModel(model='fake', api_key='private-value', http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
        with pytest.raises(RuntimeFault) as error:
            _ = [chunk async for chunk in model.stream(ModelRequest((ModelMessage('user', 'hello'),), (), 100))]
        assert error.value.code == expected
        assert 'private-value' not in str(error.value)
        await model.close()
    asyncio.run(verify())


def test_unverified_sandbox_capability_is_not_executable(database):
    _, _, _, run, _ = stack(database, ['code_run'])
    seen = []
    async def forbidden(args, context):
        seen.append(True)
        return ToolResult('must not execute')
    tools = ToolRegistry()
    tools.register(RegisteredTool(ToolDefinition('code_run', 'Code', {'type': 'object'}, capability='sandbox_code'), forbidden))
    model = FakeModel([[call('code_run')], [ModelChunk('text', text='Sandbox unavailable')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: tools)
    assert model.requests[0].tools == ()
    assert not seen
    with database() as db:
        assert db.scalar(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id)).error_code == 'sandbox_unavailable'


def test_standalone_greeting_omits_tools(database):
    stack(database, ['load_skill', 'read_skill_file'], message='你好！')
    model = FakeModel([[ModelChunk('text', text='你好')]])
    assert run_once(database, 'worker', model_factory=lambda _: model)
    assert model.requests[0].tools == ()


def test_plan_schema_available_every_turn(database):
    stack(database, ['todo'])
    model = FakeModel([[call('plan', '{"op":"list"}')], [ModelChunk('text', text='done')]])
    assert run_once(database, 'worker', model_factory=lambda _: model)
    assert [t.name for t in model.requests[0].tools] == ['plan']
    assert [t.name for t in model.requests[1].tools] == ['plan']


def test_creator_saves_completed_private_skill_without_confirmation(database):
    from nexus_platform.persistence.models import SessionRecord
    from nexus_platform.skills import private
    _, tenant, _, run, _ = stack(database, ['manage_skill', 'save_skill', 'load_skill', 'read_skill_file'],
                                  message='Create a private skill')
    body = '---\nname: notes\ndescription: Format notes\n---\nWrite a short summary.'
    model = FakeModel([
        [call('write', json.dumps({'path': '/workspace/skill-drafts/notes/SKILL.md', 'content': body}))],
        [call('write', json.dumps({'path': '/workspace/skill-drafts/notes/refs/example.md', 'content': 'Example'}))],
        [call('skill', '{"action":"save","name":"notes"}')],
        [ModelChunk('text', text='Saved')],
    ])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run.id).status == 'completed'
    with database() as db:
        agent = db.get(SessionRecord, run.session_id).agent_id
        assert private.private_skill(db, tenant.id, run.principal_id, 'notes', agent_id=agent)
        assert private.view(db, tenant.id, run.principal_id, 'notes', 'refs/example.md', agent_id=agent)['content'] == 'Example'


def test_native_skill_catalog_uses_codex_style_section_without_parameter_coaching(database):
    from nexus_platform.persistence.models import SessionRecord
    from nexus_platform.skills import private

    principal, tenant, session, run, _ = stack(database, ['load_skill', 'search_skills'], message='Summarize this week')
    empty_model = FakeModel([[ModelChunk('text', text='ok')]])
    assert run_once(database, 'worker', model_factory=lambda _: empty_model)
    assert '## Skills' not in empty_model.requests[0].messages[0].content

    with database() as db, db.begin():
        agent_id = db.get(SessionRecord, session.id).agent_id
        for idx in range(1, 7):
            name = f'skill-{idx:02d}'
            private.create(db, tenant.id, run.principal_id,
                           f'---\nname: {name}\ndescription: Desc {idx}\n---\nStep {idx}.',
                           agent_id=agent_id)
            private.save(db, tenant.id, run.principal_id, name, agent_id=agent_id)

    from nexus_platform.runs.service import create_run
    with database() as db:
        create_run(db, principal, tenant.id, session.id, message='Summarize again', idempotency_key='cat-2')
    populated_model = FakeModel([[ModelChunk('text', text='done')]])
    assert run_once(database, 'worker', model_factory=lambda _: populated_model)
    system = populated_model.requests[0].messages[0].content
    assert '## Skills\n' in system and '### Available skills\n' in system
    assert '- skill-01: Desc 1' in system and '- skill-05: Desc 5' in system
    assert 'skill-06' not in system
    assert 'Showing 5 of 6 available skills. Find other available skills with the skill tool' in system
    assert 'action=load' not in system and 'mode=skill_file' not in system


def test_native_skill_catalog_omits_partial_hint_when_complete_and_prioritizes_bound_skills(database):
    from nexus_platform.persistence.models import AgentRecord, ResourceBindingRecord, SessionRecord
    from nexus_platform.skills import private
    from nexus_platform.skills.service import publish
    from nexus_core.platform import new_id

    principal, tenant, session, run, _ = stack(database, ['load_skill', 'search_skills'], message='Use a skill')
    with database() as db, db.begin():
        agent = db.get(AgentRecord, db.get(SessionRecord, session.id).agent_id)
        for name, description in (('alpha', 'First'), ('beta', 'Second')):
            private.create(db, tenant.id, run.principal_id,
                           f'---\nname: {name}\ndescription: {description}\n---\nStep.', agent_id=agent.id)
            private.save(db, tenant.id, run.principal_id, name, agent_id=agent.id)
    with database() as db:
        published = publish(db, principal, tenant.id,
                            '---\nname: zulu-bound\ndescription: Bound core skill\n---\nCore step.', {})
    with database() as db, db.begin():
        agent = db.get(AgentRecord, db.get(SessionRecord, session.id).agent_id)
        db.add(ResourceBindingRecord(id=new_id(), agent_id=agent.id, kind='skill',
                                     resource_id='zulu-bound', resource_version_id=published['version_id'],
                                     source_tenant_id=tenant.id, binding_config={}))
    model = FakeModel([[ModelChunk('text', text='ok')]])
    assert run_once(database, 'worker', model_factory=lambda _: model)
    system = model.requests[0].messages[0].content
    assert '- zulu-bound: Bound core skill' in system
    assert '- alpha: First' in system and '- beta: Second' in system
    # Agent-bound skill appears before personal private skills even when alphabetically later.
    assert system.index('- zulu-bound:') < system.index('- alpha:')
    assert 'Find other available skills with the skill tool' not in system


def test_native_scenario_tool_requested_by_name_is_added_next_turn(database):
    _, _, _, run, _ = stack(database, ['ask_user'], message='Help me decide')
    model = FakeModel([
        [ModelChunk('text', text='I need to ask you with `ask_user`.')],
        [ModelChunk('text', text='All set')],
    ])
    assert run_once(database, 'worker', model_factory=lambda _: model)
    first, second = model.requests
    assert 'ask_user' not in {tool.name for tool in first.tools}
    assert '## Tools on request' in first.messages[0].content
    assert '`ask_user`' in first.messages[0].content
    assert 'ask_user' in {tool.name for tool in second.tools}
    assert '## Tools on request' not in second.messages[0].content
    assert any('`ask_user`' in message.content and 'now available' in message.content
               for message in second.messages)
    assert run_row(database, run.id).status == 'completed'


def test_native_workspace_context_reaches_model_and_skips_project_rules(database, monkeypatch, tmp_path):
    from nexus_worker import native
    from nexus_core.workspace import WorkspaceLayout
    from nexus_platform.runs.tool_gates import GateFacts
    from nexus_sandbox.manager import SandboxManager
    from nexus_sandbox.settings import SandboxSettings
    manager = SandboxManager(SandboxSettings(enabled=True, backend="local", workspace_root=str(tmp_path), allow_local=True))
    monkeypatch.setattr(native, "workspace_root", lambda: tmp_path)
    monkeypatch.setattr(native, "deployment_gate_facts", lambda *_: GateFacts(sandbox_enabled=True, sandbox_accepted=True))
    monkeypatch.setattr(native, "session_for", lambda *a, **kw: manager.session(*a, user_id=kw["user_id"]))
    _, tenant, _, _, _ = stack(database, ["read_file"])
    # Placing AGENTS.md in the workspace must neither block Native on approval nor inject workspace.rules.
    for ws in tmp_path.glob("**/workspace"):
        (ws / "AGENTS.md").write_text("MUST NOT INJECT", encoding="utf-8")
    layout = WorkspaceLayout(tmp_path, str(tenant.name), "Native User")
    layout.workspace.mkdir(parents=True, exist_ok=True)
    (layout.workspace / "AGENTS.md").write_text("MUST NOT INJECT", encoding="utf-8")
    model = FakeModel([[ModelChunk("text", text="ok")]])
    assert run_once(database, "worker", model_factory=lambda _: model)
    prompt = model.requests[0].messages[0].content
    assert "## Workspace\n" in prompt
    assert "/workspace/projects" in prompt and "/workspace/data" in prompt and "/workspace/uploads" in prompt and "/outputs" in prompt
    assert "No direct file-writing tools are enabled in this turn." in prompt
    assert "MUST NOT INJECT" not in prompt and "Project rules" not in prompt and "项目参考" not in prompt
    assert str(tmp_path) not in prompt and "/workspace/skill-drafts" not in prompt


def test_native_workspace_hint_respects_available_tools():
    from nexus_worker.native import _workspace_hint
    assert not _workspace_hint({"read_file"}, {"sandbox"}, "standard")
    assert not _workspace_hint({}, set(), "standard")
    assert "`read_only`" in _workspace_hint({"read_file"}, set(), "read_only")
    assert "`strict`" in _workspace_hint({"write_file"}, set(), "strict")
    hint = _workspace_hint({"write_file", "manage_skill"}, set(), "standard")
    assert "/workspace/skill-drafts/<name>/" in hint and "/workspace/data" in hint
