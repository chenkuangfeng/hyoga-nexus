import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { RunEvent, RunView } from '@nexus-web/core/api/native-run-types'
import {
  appendEvent,
  assistantSegments,
  canCancel,
  canSteer,
  steerReceipts,
  changesRunView,
  dropEphemeral,
  emptyRunState,
  failureCode,
  isTerminal,
  isCompacting,
  compactionPhase,
  needsInput,
  showWatchdogBanner,
  toolCalls,
} from './nativeRunState'

function run(overrides: Partial<RunView> = {}): RunView {
  return {
    id: 'run-1',
    tenant_id: 'tenant-1',
    session_id: 'session-1',
    principal_id: 'user-1',
    status: 'running',
    attempt: 1,
    error_code: null,
    error_message: null,
    created_at: '2026-11-04T00:00:00Z',
    started_at: null,
    ended_at: null,
    queue_position: null,
    attention_required: false,
    ...overrides,
  }
}

function event(sequence: number, eventType: string, payload: Record<string, unknown> = {}): RunEvent {
  return {
    event_id: `e${sequence}`,
    run_id: 'run-1',
    sequence,
    event_type: eventType,
    schema_version: 1,
    payload,
    occurred_at: '2026-11-04T00:00:00Z',
  }
}

test('appendEvent keeps one copy per sequence and ignores replays after a reconnect', () => {
  let state = emptyRunState(run())
  state = appendEvent(state, event(1, 'run.started'))
  state = appendEvent(state, event(2, 'message.delta', { text: 'Hi', turn: 1 }))
  const replayed = appendEvent(state, event(2, 'message.delta', { text: 'Hi', turn: 1 }))
  assert.equal(replayed, state)
  assert.deepEqual(replayed.events.map(e => e.sequence), [1, 2])
  assert.equal(replayed.lastSequence, 2)
})

test('appendEvent ignores an older sequence that arrives late', () => {
  let state = emptyRunState()
  state = appendEvent(state, event(5, 'tool.started', { invocation_id: 'a' }))
  state = appendEvent(state, event(3, 'tool.started', { invocation_id: 'b' }))
  assert.deepEqual(state.events.map(e => e.sequence), [5])
})

test('assistant text joins deltas per turn in order and separates turns', () => {
  const events = [
    event(1, 'message.delta', { text: 'Hel', turn: 1 }),
    event(2, 'message.delta', { text: 'lo', turn: 1 }),
    event(3, 'tool.started', { invocation_id: 'x', name: 'echo' }),
    event(4, 'message.delta', { text: 'World', turn: 2 }),
    event(5, 'message.delta', { turn: 2 }),
  ]
  assert.deepEqual(assistantSegments(events), [{ turn: 1, text: 'Hello' }, { turn: 2, text: 'World' }])
})

test('tool calls update in place when their completion arrives', () => {
  const events = [
    event(1, 'tool.started', { invocation_id: 'a', name: 'search', signature: 'search:x' }),
    event(2, 'tool.started', { invocation_id: 'b', name: 'fetch' }),
    event(3, 'tool.completed', { invocation_id: 'a', status: 'completed', summary: 'ok', error_code: null }),
    event(4, 'tool.failed', { invocation_id: 'b', status: 'failed', summary: '', error_code: 'tool_timeout' }),
  ]
  assert.deepEqual(toolCalls(events), [
    { invocationId: 'a', name: 'search', status: 'completed', summary: 'ok', errorCode: null },
    { invocationId: 'b', name: 'fetch', status: 'failed', summary: '', errorCode: 'tool_timeout' },
  ])
})

test('watchdog banner shows only for unfinished Runs the server flags', () => {
  assert.equal(showWatchdogBanner(run({ attention_required: true })), true)
  assert.equal(showWatchdogBanner(run({ attention_required: false })), false)
  assert.equal(showWatchdogBanner(run({ attention_required: true, status: 'cancelled' })), false)
  assert.equal(showWatchdogBanner(null), false)
})

test('actions follow the Run status', () => {
  assert.equal(canCancel(run({ status: 'running' })), true)
  assert.equal(canCancel(run({ status: 'waiting_input' })), true)
  assert.equal(canCancel(run({ status: 'completed' })), false)
  assert.equal(canSteer(run({ status: 'running' })), true)
  assert.equal(canSteer(run({ status: 'queued' })), false)
  assert.equal(needsInput(run({ status: 'waiting_input' })), true)
  assert.equal(needsInput(run({ status: 'running' })), false)
  assert.equal(isTerminal(run({ status: 'interrupted' })), true)
})

test('only Run-changing events trigger a Run refresh', () => {
  assert.equal(changesRunView(event(1, 'message.delta', { text: 'a' })), false)
  assert.equal(changesRunView(event(2, 'tool.progress', { text: 'a' })), false)
  assert.equal(changesRunView(event(3, 'run.watchdog_alert', { rule: 'idle' })), true)
  assert.equal(changesRunView(event(4, 'input.requested', {})), true)
})

test('failure codes are exposed only for failed or interrupted Runs', () => {
  assert.equal(failureCode(run({ status: 'failed', error_code: 'model_timeout', error_message: 'secret detail' })), 'model_timeout')
  assert.equal(failureCode(run({ status: 'completed', error_code: null })), null)
  assert.equal(failureCode(null), null)
})

test('live-only text is kept in arrival order, never moves the resume cursor, and is dropped on resync', () => {
  const stored = (sequence: number, event_type: string, payload: Record<string, unknown> = {}): RunEvent =>
    ({ event_id: `s${sequence}`, run_id: 'run-1', sequence, event_type, schema_version: 1, payload, occurred_at: '' })
  let state = emptyRunState(run())
  state = appendEvent(state, stored(4, 'run.started'))
  // Same sequence as the last stored event, yet it must not be taken for a replay.
  state = appendEvent(state, { ...stored(4, 'message.delta', { text: '你', turn: 1 }), ephemeral: true })
  state = appendEvent(state, { ...stored(4, 'message.delta', { text: '好', turn: 1 }), ephemeral: true })
  assert.equal(state.events.length, 3)
  assert.equal(state.lastSequence, 4)
  assert.deepEqual(assistantSegments(state.events), [{ turn: 1, text: '你好' }])
  state = dropEphemeral(state)
  assert.deepEqual(state.events.map(event => event.event_type), ['run.started'])
  assert.equal(state.lastSequence, 4)
  // The stored whole text then supplies the answer.
  state = appendEvent(state, stored(5, 'message.completed', { turn: 1, text: '你好吗' }))
  assert.deepEqual(assistantSegments(state.events), [{ turn: 1, text: '你好吗' }])
})


test('context compaction survives replay and resync, and ends only for matching operation', () => {
  const start = event(1, 'context.compaction.started', {operation_id:'c1'})
  let state = appendEvent(emptyRunState(run()), start)
  assert.equal(isCompacting(state), true)
  state = appendEvent(state, start)
  assert.equal(state.events.length, 1)
  assert.equal(isCompacting(dropEphemeral(state)), true)
  state = appendEvent(state, event(2, 'context.compaction.finished', {operation_id:'old'}))
  assert.equal(isCompacting(state), true)
  state = appendEvent(state, event(3, 'context.compaction.finished', {operation_id:'c1',status:'completed'}))
  assert.equal(isCompacting(state), false)
  assert.equal(isCompacting({...state, events:[start, ...state.events.slice(1)]}), false)
})

test('context compaction hides after failure, terminal status or the next model attempt', () => {
  const start = event(1, 'context.compaction.started', {operation_id:'c1'})
  const state = appendEvent(emptyRunState(run()), start)
  for (const status of ['completed','failed','cancelled','interrupted','waiting_input','waiting_approval'] as const) {
    assert.equal(isCompacting({...state,run:run({status})}), false, status)
  }
  for (const kind of ['model.started','run.started','run.completed','run.failed','run.cancelled','run.interrupted']) {
    assert.equal(isCompacting(appendEvent(state,event(2,kind))), false, kind)
  }
  assert.equal(isCompacting(appendEvent(state,event(2,'context.compaction.finished',{operation_id:'c1',status:'failed'}))), false)
  assert.equal(isCompacting({...state,events:[{...start,run_id:'another-run'}]}), false)
  assert.equal(isCompacting(emptyRunState(run())), false)
})


test('compaction stages distinguish tools, model summary and local fallback on replay', () => {
  let state = appendEvent(emptyRunState(run()), event(1,'context.compaction.started',{operation_id:'a',phase:'tool'}))
  assert.equal(compactionPhase(state),'tool')
  state = appendEvent(state,event(2,'context.compaction.phase',{operation_id:'a',phase:'model'}))
  assert.equal(compactionPhase(state),'model')
  state = appendEvent(state,event(3,'context.compaction.phase',{operation_id:'a',phase:'history'}))
  assert.equal(compactionPhase(dropEphemeral(state)),'history')
  state = appendEvent(state,event(4,'context.compaction.finished',{operation_id:'a'}))
  state = appendEvent(state,event(5,'context.compaction.phase',{operation_id:'a',phase:'tool'}))
  assert.equal(compactionPhase(state),null)
  assert.equal(compactionPhase(appendEvent(emptyRunState(run()),event(1,'context.compaction.started',{operation_id:'old'}))),'unknown')
})

test('Codex requires this run’s ready event and reconstructs receipts after replay', () => {
  const current = run({ runtime_type: 'codex' })
  const ready = event(1, 'runtime.steer_ready')
  assert.equal(canSteer(current), false)
  assert.equal(canSteer(current, [{ ...ready, run_id: 'other' }]), false)
  assert.equal(canSteer(current, [ready]), true)
  assert.equal(canSteer({ ...current, status: 'completed' }, [ready]), false)
  const events = [ready, event(2, 'input.queued', { directive_id: 'a' }),
    event(3, 'input.injected', { directive_id: 'a' }), event(4, 'input.failed', { directive_id: 'b' }),
    event(5, 'input.queued', { directive_id: 'a' }), event(6, 'input.queued', { directive_id: 'c' })]
  assert.deepEqual(steerReceipts({ run: current, events, lastSequence: 6 }), { accepted: 1, queued: 1, failed: 1 })
})
