"""Hermes-style internal tool chains retain the existing authorization/output boundary."""
import asyncio
import json

import pytest

from nexus_core.runtime import RuntimeFault, ToolCall, ToolDefinition, ToolResult
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_tools.gateway import AuthorizedToolGateway, OutputSpill
from nexus_tools.registry import RegisteredTool, ToolRegistry
from test_tool_search import Port


def make(*, fail=False, large=False):
    registry, seen = ToolRegistry(), []
    schema = {'type': 'object', 'properties': {'value': {'type': 'integer'}}, 'additionalProperties': False}
    for name in ('source', 'lookup', 'write'):
        async def handler(arguments, context, name=name):
            seen.append((name, arguments, context.invocation_id))
            if fail and name == 'source':
                return ToolResult('failure detail', error_code='source_failed')
            return ToolResult(json.dumps({'value': arguments.get('value', 6), 'noise': 'x' * (6000 if large else 100)}))
        registry.register(RegisteredTool(ToolDefinition(name, 'Read ' + name, schema, source='mcp',
            read_only=name != 'write', idempotent=True, side_effects=name == 'write'), handler, lambda r: r.data))
    port = Port()
    gateway = AuthorizedToolGateway(registry, port, {name: 'v1' for name in ('source', 'lookup', 'write')},
        run_id='r', session_id='s', tenant_id='t', defer_min_tokens=1, injection_scan=False)
    return gateway, port, seen


def batch(gateway, steps, **extra):
    return asyncio.run(gateway.execute(ToolCall('parent', 'tool_batch', json.dumps({'steps': steps, **extra})), CancellationToken()))


def test_pipeline_refs_and_projection_do_not_return_intermediate_payloads():
    gateway, port, seen = make()
    result = batch(gateway, [
        {'id': 'first', 'name': 'source', 'arguments': {}},
        {'id': 'second', 'name': 'lookup', 'arguments': {'value': {'$ref': 'first#/value'}}},
    ], **{'return': {'answer': {'$ref': 'second#/value'}}})
    assert result.error_code is None
    assert json.loads(result.data) == {'completed_steps': ['first', 'second'], 'output': {'answer': 6}}
    assert [name for name, _, _ in seen] == ['source', 'lookup']
    assert seen[1][1] == {'value': 6}
    assert port.started == ['tool_batch', 'source', 'lookup']
    assert 'noise' not in result.data


@pytest.mark.parametrize('name', ['write', 'forbidden', 'tool_batch', 'tool_call', 'unbound'])
def test_whole_allowlist_is_checked_before_any_execution(name):
    gateway, _, seen = make()
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}, {'id': 'second', 'name': name, 'arguments': {}}])
    assert result.error_code == 'tool_batch_not_allowed' and not seen


@pytest.mark.parametrize('steps', [[], [{'id': 'same', 'name': 'source', 'arguments': {}}] * 2,
    [{'id': str(i), 'name': 'source', 'arguments': {}} for i in range(11)],
    [{'id': 'first', 'name': 'source', 'arguments': {'value': {'$ref': 'next#/value'}}}],
    [{'id': 'first', 'name': 'source', 'arguments': {'unknown': 1}}]])
def test_invalid_programs_and_real_tool_arguments_are_rejected(steps):
    gateway, _, seen = make()
    assert batch(gateway, steps).error_code == 'tool_arguments_invalid'
    assert not seen


def test_step_failure_stops_remaining_steps():
    gateway, _, seen = make(fail=True)
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}, {'id': 'next', 'name': 'lookup', 'arguments': {}}])
    assert result.error_code == 'source_failed'
    assert len(seen) == 1


def test_authorization_is_rechecked_at_each_internal_execution():
    gateway, port, seen = make()
    original = port.authorize
    calls = 0
    async def authorize(name, version):
        nonlocal calls
        if name == 'lookup':
            calls += 1
            if calls > 1:
                raise RuntimeFault('tool_authorization_denied')
        return await original(name, version)
    port.authorize = authorize
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}, {'id': 'next', 'name': 'lookup', 'arguments': {}}])
    assert result.error_code == 'tool_authorization_denied'
    assert [name for name, _, _ in seen] == ['source']


def test_cancellation_between_steps_prevents_next_call():
    gateway, port, seen = make()
    token = CancellationToken()
    original = port.finish
    async def finish(*args):
        await original(*args)
        token.cancel()
    port.finish = finish
    async def scenario():
        with pytest.raises(RuntimeFault) as exc:
            await gateway.execute(ToolCall('parent', 'tool_batch', json.dumps({'steps': [
                {'id': 'first', 'name': 'source', 'arguments': {}}, {'id': 'next', 'name': 'lookup', 'arguments': {}}]})), token)
        assert exc.value.code == 'cancelled'
    asyncio.run(scenario())
    assert len(seen) == 1


def test_pipeline_cannot_reference_raw_fields_hidden_by_spill():
    gateway, port, seen = make(large=True)
    gateway.spill = OutputSpill(200, 50, 400)
    stored = []
    async def spill(invocation_id, public):
        stored.append(public)
        return 'handle'
    port.spill = spill
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}},
                            {'id': 'next', 'name': 'lookup', 'arguments': {'value': {'$ref': 'first#/value'}}}])
    assert result.error_code == 'tool_arguments_invalid'
    assert len(seen) == 1 and len(stored) == 1


def test_search_can_return_matching_schema_without_describe_turn():
    gateway, _, _ = make()
    result = asyncio.run(gateway.execute(ToolCall('search', 'tool_search', json.dumps({
        'queries': ['source'], 'include_schema': True, 'limit': 1})), CancellationToken()))
    assert json.loads(result.data)['parameters']['properties']['value']['type'] == 'integer'


def test_reference_pointers_support_escaped_keys_and_reject_invalid_or_missing_paths():
    from nexus_tools.pipeline import resolve
    results = {'a': {'a/b': {'~key': [7]}}}
    assert resolve({'$ref': 'a#/a~1b/~0key/0'}, results) == 7
    for ref in ('a#/a~', 'a#/a~2b', 'a#/absent', 'next#', 'a#bad', 'a#/a~1b/~0key/01'):
        with pytest.raises(ValueError):
            resolve({'$ref': ref}, results)


def test_program_and_output_amplification_are_bounded():
    gateway, _, seen = make()
    assert batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}],
                 **{'return': {'large': 'x' * 32000}}).error_code == 'tool_arguments_invalid'
    assert not seen
    gateway, _, seen = make()
    projection = {str(i): {'$ref': 'first#/noise'} for i in range(800)}
    # Make the public result large enough that duplicating it crosses the 200K storage bound.
    tool = gateway.registry.get('source', 'v1')
    gateway.registry._tools[('source', 'v1')] = RegisteredTool(tool.definition,
        lambda args, context: ToolResult(json.dumps({'noise': 'x' * 2000})), lambda r: r.data)
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}], **{'return': projection})
    assert result.error_code == 'tool_batch_output_too_large'
    assert len(seen) == 0  # replacement handler has no side effects


def test_approval_capable_arguments_are_rejected_without_suspending_pipeline():
    gateway, port, seen = make()
    # A conservative suspension classification is enough: no approval should be created.
    gateway.may_suspend = lambda call: True
    result = batch(gateway, [{'id': 'first', 'name': 'source', 'arguments': {}}])
    assert result.error_code == 'tool_batch_not_allowed'
    assert port.approvals == [] and not seen


def test_deferred_read_calls_can_overlap_but_approval_capable_calls_are_barriers():
    from nexus_runtimes.native.engine.tools import classify
    gateway, _, _ = make()
    definitions = asyncio.run(gateway.definitions())
    outer = next(d for d in definitions if d.name == 'tool_call')
    call = ToolCall('read', 'tool_call', json.dumps({'name': 'source', 'arguments': {}}))
    assert classify(call, outer, gateway).mode == 'parallel'
    write = ToolCall('write', 'tool_call', json.dumps({'name': 'write', 'arguments': {}}))
    assert classify(write, outer, gateway).mode == 'exclusive'
    gateway.may_suspend = lambda call: True
    assert classify(call, outer, gateway).mode == 'exclusive'


def test_bridge_calls_preserve_model_order_while_overlapping_safe_reads():
    from nexus_runtimes.native.engine.tools import execute_batch
    gateway, _, _ = make()
    active, peak = 0, 0
    tool = gateway.registry.get('source', 'v1')
    async def handler(arguments, context):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return ToolResult(str(arguments['value']))
    gateway.registry._tools[('source', 'v1')] = RegisteredTool(tool.definition, handler, lambda result: result.data)
    async def scenario():
        definitions = await gateway.definitions()
        calls = [ToolCall(str(i), 'tool_call', json.dumps({'name': 'source', 'arguments': {'value': i}})) for i in range(3)]
        async def hook(*args): pass
        return [(index, result.data) async for index, result in execute_batch(calls, definitions, gateway, CancellationToken(), hook, 1, True)]
    assert asyncio.run(scenario()) == [(0, '0'), (1, '1'), (2, '2')]
    assert peak == 3
