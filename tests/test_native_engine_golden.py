"""Golden event-sequence baseline for the Native engine (OpenSpec 2026-11-04-native-engine-split, task 2).

Each scenario runs through the worker entry point and records the ordered event kinds, the terminal
Run status and the tool invocation statuses. The engine refactor must keep every baseline identical;
an intentional behaviour change requires updating GOLDEN together with the OpenSpec change.
Timestamps and identifiers are excluded on purpose.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from test_platform import database  # noqa: F401  (pytest fixture)
from test_native_runtime import FakeModel, call, registry, run_row, stack
from nexus_core.runtime import ModelChunk, ToolResult
from nexus_platform.persistence.models import ToolInvocationRecord
from nexus_platform.persistence.models import RunTrajectoryRecord
from nexus_platform.runs.service import list_events
from nexus_worker.__main__ import run_once


def observe(database, principal, tenant, run):
    """Return the comparable shape of one finished Run."""
    with database() as db:
        events = [event.event_type for event in list_events(db, principal, tenant.id, run.id, 0)]
    with database() as db:
        invocations = list(db.scalars(select(ToolInvocationRecord)
            .where(ToolInvocationRecord.run_id == run.id).order_by(ToolInvocationRecord.started_at)))
        statuses = [(row.status, row.error_code) for row in invocations]
    return {'events': events, 'status': run_row(database, run.id).status, 'tools': statuses}


def echo_tool():
    async def echo(args, context):
        return ToolResult(args['text'])
    return registry(echo)


SCENARIOS = {}


def scenario(name):
    def register(fn):
        SCENARIOS[name] = fn
        return fn
    return register


@scenario('text_answer')
def _text_answer(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[ModelChunk('text', text='Done')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    return observe(database, principal, tenant, run)


@scenario('multi_tool_then_answer')
def _multi_tool(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[call('echo', '{"text":"a"}'), call('echo', '{"text":"b"}')],
                       [ModelChunk('text', text='Finished')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    return observe(database, principal, tenant, run)


@scenario('invalid_arguments_then_answer')
def _invalid_arguments(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[call('echo', '{bad'), call('echo', '{"text":"ok"}')],
                       [ModelChunk('text', text='Finished')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    return observe(database, principal, tenant, run)


@scenario('truncated_tool_call_then_answer')
def _truncated(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])

    async def truncated_turn():
        yield call('echo', '{"text":"cut')
        yield ModelChunk('done', finish_reason='length')
    model = FakeModel([truncated_turn, [ModelChunk('text', text='Finished')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    return observe(database, principal, tenant, run)


@scenario('empty_response_retry_then_answer')
def _empty_retry(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[ModelChunk('text', text='')], [ModelChunk('text', text='Finished')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    return observe(database, principal, tenant, run)


@scenario('waiting_input')
def _waiting_input(database):
    principal, tenant, _, run, _ = stack(database, ['ask_user'], message='Please clarify the market')
    model = FakeModel([[call('ask_user', '{"question":"Which market?"}')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    return observe(database, principal, tenant, run)


# Recorded on main before the engine split (commit d32b48d). Do not edit to match a refactor;
# a mismatch means observable behaviour changed. The one deliberate change since: a turn that produced text
# also stores `message.completed` right after `model.completed` (openspec 2026-11-07-run-event-streaming).
# Context assembly adds a metadata event after Run preparation and before each new request snapshot
# (openspec 2026-11-01-context-token-performance/context-assembly.md); lifecycle/tool ordering is unchanged.
GOLDEN = {
    'empty_response_retry_then_answer': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'message.delta', 'model.completed', 'model.recovery',
                   'turn.completed', 'turn.started', 'context.assembled', 'model.started', 'message.delta',
                   'model.completed', 'message.completed', 'turn.completed', 'run.completed'],
        'status': 'completed', 'tools': []},
    'invalid_arguments_then_answer': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'model.completed', 'tool.started', 'tool.failed', 'tool.started',
                   'tool.completed', 'turn.completed', 'turn.started', 'context.assembled', 'model.started',
                   'message.delta', 'model.completed', 'message.completed', 'turn.completed',
                   'run.completed'],
        'status': 'completed', 'tools': [('failed', 'tool_arguments_truncated'), ('completed', None)]},
    'multi_tool_then_answer': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'model.completed', 'tool.started', 'tool.completed', 'tool.started',
                   'tool.completed', 'turn.completed', 'turn.started', 'context.assembled', 'model.started',
                   'message.delta', 'model.completed', 'message.completed', 'turn.completed',
                   'run.completed'],
        'status': 'completed', 'tools': [('completed', None), ('completed', None)]},
    'text_answer': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'message.delta', 'model.completed', 'message.completed', 'turn.completed',
                   'run.completed'],
        'status': 'completed', 'tools': []},
    'truncated_tool_call_then_answer': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'model.completed', 'turn.completed', 'turn.started', 'context.assembled', 'model.started',
                   'message.delta', 'model.completed', 'message.completed', 'turn.completed',
                   'run.completed'],
        'status': 'completed', 'tools': []},
    'waiting_input': {
        'events': ['run.queued', 'run.started', 'context.assembled', 'turn.started', 'context.assembled', 'model.started',
                   'model.completed', 'tool.started', 'tool.completed', 'turn.completed',
                   'input.requested', 'run.waiting_input'],
        'status': 'waiting_input', 'tools': [('completed', None)]},
}


@pytest.mark.parametrize('name', sorted(SCENARIOS))
def test_engine_event_sequence_matches_baseline(database, name):
    observed = SCENARIOS[name](database)
    assert observed == GOLDEN[name], f'{name} observed={observed!r}'


def test_model_events_record_request_estimate_and_run_total(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[ModelChunk('text', text='Done')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    with database() as db:
        events = list_events(db, principal, tenant.id, run.id, 0)
    started = next(event for event in events if event.event_type == 'model.started')
    completed = next(event for event in events if event.event_type == 'model.completed')
    assert started.payload['input_estimate_tokens'] > 0
    assert completed.payload['request_input_estimate_tokens'] == started.payload['input_estimate_tokens']
    assert completed.payload['run_total_tokens'] == completed.payload['tokens']
    # The effective window travels with the request so the workbench can show usage from either
    # the live event or the persisted trajectory (openspec 2026-12-05-context-usage-indicator).
    assert started.payload['max_context_tokens'] > 0
    assert completed.payload['max_context_tokens'] == started.payload['max_context_tokens']
    with database() as db:
        records = list(db.scalars(select(RunTrajectoryRecord)
            .where(RunTrajectoryRecord.run_id == run.id).order_by(RunTrajectoryRecord.sequence)))
    assert len(records) == 1
    assert records[0].status == 'completed'
    assert records[0].input_estimate_tokens == started.payload['input_estimate_tokens']
    assert records[0].request_snapshot['messages']
    assert records[0].request_snapshot['max_context_tokens'] == started.payload['max_context_tokens']
    assert records[0].response_snapshot['text'] == 'Done'
    assert records[0].run_total_tokens == completed.payload['tokens']


def test_tool_round_commits_interim_text_and_separate_reasoning(database):
    principal, tenant, _, run, _ = stack(database, ['echo'])
    model = FakeModel([[ModelChunk('reasoning', text='Check the date'),
                        ModelChunk('text', text='I will check the date.'),
                        call('echo', '{"text":"ok"}')],
                       [ModelChunk('text', text='Checked.')]])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    with database() as db:
        events = list_events(db, principal, tenant.id, run.id, 0)
    reasoning = next(event for event in events if event.event_type == 'reasoning.completed')
    interim, final = [event for event in events if event.event_type == 'message.completed']
    assert reasoning.payload['text'] == 'Check the date'
    assert interim.payload['text'] == 'I will check the date.'
    assert interim.payload['interim'] is True
    assert final.payload['text'] == 'Checked.'
    assert 'interim' not in final.payload


def test_interactive_run_gets_public_progress_prompt_without_storing_it_as_history(database):
    from uuid import UUID

    from starlette.requests import Request

    from nexus_api.http.platform import create_run as submit_http_run
    from nexus_api.schemas.platform import RunCreate
    from nexus_platform.persistence.models import MessageRecord
    from nexus_runtimes.native.context.assembler import PUBLIC_PROGRESS_HINT

    principal, tenant, session, background, _ = stack(database, ['echo'])
    original = FakeModel([[ModelChunk('text', text='Previous answer.')]])
    assert run_once(database, 'worker', model_factory=lambda _: original)
    assert all(PUBLIC_PROGRESS_HINT not in message.content for message in original.requests[0].messages)
    assert 'public_progress' not in background.config_snapshot
    with database() as db:
        reply = submit_http_run(tenant.id, session.id, RunCreate(message='Check the date.'),
                                Request({'type': 'http'}), 'workbench-run', principal, db)
        run_id = UUID(str(reply.id))

    model = FakeModel([
        [ModelChunk('text', text='I will check the date.'), call('echo', '{"text":"ok"}')],
        [ModelChunk('text', text='Checked.')],
    ])
    assert run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: echo_tool())
    assert len(model.requests) == 2
    for request in model.requests:
        assert request.messages[0].role == 'system'
        assert 'Use only authorized tools.' in request.messages[0].content
        assert sum(message.content.count(PUBLIC_PROGRESS_HINT) for message in request.messages) == 1
    with database() as db:
        events = list_events(db, principal, tenant.id, run_id, 0)
        history = db.scalars(select(MessageRecord).where(MessageRecord.session_id == session.id)).all()
    assert all(PUBLIC_PROGRESS_HINT not in message.content for message in history)
    assert any(event.event_type == 'message.completed' and event.payload.get('interim') is True for event in events)
