"""Multi-call wire controls reuse Native's existing read concurrency setting."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from nexus_core.runtime import ModelChunk, ToolDefinition
from test_model_terminals import PROTOCOLS, REQUEST, fixtures, model_for
from test_native_runtime import FakeModel, call, database, registry, run_row, run_once, stack, ToolResult


@pytest.mark.parametrize('protocol', PROTOCOLS)
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('with_tools', [False, True])
def test_protocol_parallel_controls_are_present_only_with_tools(protocol, enabled, with_tools):
    definition = ToolDefinition('echo', 'Echo', {'type': 'object'}, read_only=True, idempotent=True)
    request = replace(REQUEST, tools=(definition,) if with_tools else (), parallel_tool_calls=enabled)
    payloads = []
    def handler(wire_request):
        payload = json.loads(wire_request.content)
        payloads.append(payload)
        if not with_tools:
            assert 'parallel_tool_calls' not in payload and 'tool_choice' not in payload
        elif protocol == 'anthropic_messages':
            assert payload['tool_choice'] == {'type': 'auto', 'disable_parallel_tool_use': not enabled}
        else:
            assert payload['parallel_tool_calls'] is enabled
        data, _ = fixtures(protocol)
        return httpx.Response(200, json=data)
    async def scenario():
        model = model_for(protocol, handler, streaming=False)
        try:
            assert [chunk.kind async for chunk in model.stream(request)] == ['text', 'done']
        finally:
            await model.close()
    asyncio.run(scenario())
    assert len(payloads) == 1


@pytest.mark.parametrize('protocol', PROTOCOLS)
def test_one_response_preserves_two_distinct_tool_calls(protocol):
    data, _ = fixtures(protocol, calls=True)
    if protocol == 'openai_chat_completions':
        calls = data['choices'][0]['message']['tool_calls']
        calls.append({**calls[0], 'id': 'call_b'})
    elif protocol == 'openai_responses':
        data['output'].append({**data['output'][-1], 'id': 'item_b', 'call_id': 'call_b'})
    else:
        data['content'].append({**data['content'][-1], 'id': 'call_b'})
    async def scenario():
        model = model_for(protocol, lambda _: httpx.Response(200, json=data), streaming=False)
        try:
            chunks = [chunk async for chunk in model.stream(REQUEST)]
            assert [chunk.tool_call.id for chunk in chunks if chunk.tool_call] == ['call_a', 'call_b']
        finally:
            await model.close()
    asyncio.run(scenario())


def test_two_tools_feed_one_followup_request_in_the_real_worker(database):
    _, _, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[call('echo', '{"text":"a"}', id='a'), call('echo', '{"text":"b"}', id='b')],
                       [ModelChunk('text', text='Both checked')]])
    run_once(database, 'worker', model_factory=lambda _: model,
             registry_factory=lambda _: registry(lambda args, _: ToolResult(args['text'])))
    assert run_row(database, run.id).status == 'completed'
    assert len(model.requests) == 2
    assert model.requests[0].parallel_tool_calls is True
    results = [message for message in model.requests[1].messages if message.role == 'tool']
    assert [(message.tool_call_id, message.content) for message in results] == [('a', 'a'), ('b', 'b')]


def test_pipeline_worker_keeps_intermediate_outputs_out_of_model_history(database):
    from sqlalchemy import select
    from nexus_platform.persistence.models import RunTrajectoryRecord, ToolInvocationRecord
    from nexus_tools.registry import RegisteredTool, ToolRegistry
    _, _, _, run, _ = stack(database, ['query'], budgets={'max_tokens': 100000, 'behavior': {'tool_search_min_tokens': 1}})
    tools = ToolRegistry()
    definition = ToolDefinition('query', 'Read structured data', {'type': 'object', 'properties': {
        'value': {'type': 'integer'}}, 'additionalProperties': False}, read_only=True, idempotent=True, deferrable=True)
    tools.register(RegisteredTool(definition, lambda args, _: ToolResult(json.dumps({
        'value': args.get('value', 7), 'irrelevant': 'x' * 500})), lambda r: r.data))
    program = {'steps': [
        {'id': 'first', 'name': 'query', 'arguments': {}},
        {'id': 'next', 'name': 'query', 'arguments': {'value': {'$ref': 'first#/value'}}}],
        'return': {'answer': {'$ref': 'next#/value'}}}
    model = FakeModel([[call('tool_batch', json.dumps(program), id='pipeline')], [ModelChunk('text', text='Answer: 7')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: tools)
    assert run_row(database, run.id).status == 'completed'
    assert len(model.requests) == 2
    results = [message for message in model.requests[1].messages if message.role == 'tool']
    assert len(results) == 1 and results[0].tool_call_id == 'pipeline'
    assert json.loads(results[0].content)['output'] == {'answer': 7}
    assert 'irrelevant' not in results[0].content
    with database() as db:
        invocations = list(db.scalars(select(ToolInvocationRecord).where(ToolInvocationRecord.run_id == run.id)))
        assert len(invocations) == 3 and all(row.status == 'completed' for row in invocations)
        assert len(list(db.scalars(select(RunTrajectoryRecord).where(RunTrajectoryRecord.run_id == run.id)))) == 2


def test_snapshot_keeps_normalized_total_and_no_usage_is_not_an_actual_zero():
    from nexus_runtimes.native.engine.orchestrator import _trajectory_response_snapshot
    from nexus_runtimes.native.engine.turn import TurnResponse
    response = TurnResponse(tokens=62, usage={'input': 10, 'output': 2, 'cache_read': 20, 'cache_creation': 30})
    assert _trajectory_response_snapshot(response)['total_tokens'] == 62
    assert _trajectory_response_snapshot(TurnResponse())['total_tokens'] is None


def test_existing_parallel_reads_optout_reaches_model_request(database):
    _, _, _, run, _ = stack(database, budgets={'max_tokens': 100000, 'behavior': {'parallel_reads': False}})
    model = FakeModel([[ModelChunk('text', text='Done')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run.id).status == 'completed'
    assert model.requests[0].parallel_tool_calls is False


def test_dependent_direct_tools_require_an_extra_model_roundtrip(database):
    _, _, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[call('echo', '{"text":"first result"}', id='first')],
                       [call('echo', '{"text":"derived from first result"}', id='next')],
                       [ModelChunk('text', text='Finished')]])
    run_once(database, 'worker', model_factory=lambda _: model,
             registry_factory=lambda _: registry(lambda args, _: ToolResult(args['text'])))
    assert run_row(database, run.id).status == 'completed'
    assert len(model.requests) == 3  # The equivalent preplanned pipeline is covered above: two requests.
