import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { RunEvent, RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'
import { usageFromEvents, usageFromTrajectory } from './contextUsage'

function event(type: string, payload: Record<string, unknown>, sequence: number): RunEvent {
  return { event_id: `e${sequence}`, run_id: 'r1', sequence, event_type: type, schema_version: 1, payload, occurred_at: '' }
}

function trajectory(overrides: Partial<RunTrajectoryRecord> = {}): RunTrajectoryRecord {
  return {
    id: 't1', run_id: 'r1', sequence: 1, turn: 1, attempt: 1, purpose: 'assistant', status: 'completed',
    input_estimate_tokens: 50_000, run_total_tokens: 9_000,
    request_snapshot: { max_context_tokens: 200_000, messages: [] }, response_snapshot: {}, usage: {},
    error_code: null, started_at: '2026-12-05T10:00:00Z', completed_at: null,
    ...overrides,
  }
}

test('live events use the request input estimate and the effective window', () => {
  const usage = usageFromEvents([
    event('model.started', { input_estimate_tokens: 40_000, max_context_tokens: 200_000 }, 1),
    event('model.completed', { request_input_estimate_tokens: 40_000, max_context_tokens: 200_000 }, 2),
    event('model.started', { input_estimate_tokens: 84_000, max_context_tokens: 200_000 }, 3),
  ])
  assert.deepEqual(usage, { usedTokens: 84_000, windowTokens: 200_000, percent: 42, level: 'normal' })
})

test('model.completed is a fallback and malformed or missing windows are ignored', () => {
  assert.deepEqual(usageFromEvents([
    event('model.completed', { request_input_estimate_tokens: 10_000, max_context_tokens: 100_000 }, 1),
  ]), { usedTokens: 10_000, windowTokens: 100_000, percent: 10, level: 'normal' })
  assert.equal(usageFromEvents([
    event('model.started', { input_estimate_tokens: 10_000 }, 1),
    event('model.started', { input_estimate_tokens: '10000', max_context_tokens: 100_000 }, 2),
    event('model.started', { input_estimate_tokens: 10_000, max_context_tokens: 0 }, 3),
  ]), null)
})

test('percent is rounded, clamped and graded without changing the raw counts', () => {
  const usage = usageFromEvents([
    event('model.started', { input_estimate_tokens: 250_000, max_context_tokens: 200_000 }, 1),
  ])
  assert.deepEqual(usage, { usedTokens: 250_000, windowTokens: 200_000, percent: 100, level: 'danger' })
  assert.equal(usageFromEvents([
    event('model.started', { input_estimate_tokens: 150_000, max_context_tokens: 200_000 }, 1),
  ])?.level, 'warning')
  assert.equal(usageFromEvents([
    event('model.started', { input_estimate_tokens: 148_000, max_context_tokens: 200_000 }, 1),
  ])?.level, 'normal')
})

test('reloaded sessions use the latest persisted assistant request only', () => {
  const usage = usageFromTrajectory([
    trajectory({ sequence: 1, started_at: '2026-12-05T10:00:00Z' }),
    trajectory({ sequence: 2, started_at: '2026-12-05T10:05:00Z', input_estimate_tokens: 120_000 }),
    // Compaction operations never describe conversation occupancy.
    trajectory({ sequence: 3, started_at: '2026-12-05T10:09:00Z', purpose: 'context_compaction', input_estimate_tokens: 190_000 }),
    trajectory({ sequence: 4, started_at: '2026-12-05T10:10:00Z', purpose: 'context_summary', input_estimate_tokens: 190_000 }),
    // Older records carry no window.
    trajectory({ sequence: 5, started_at: '2026-12-05T10:11:00Z', request_snapshot: { messages: [] } }),
  ])
  assert.deepEqual(usage, { usedTokens: 120_000, windowTokens: 200_000, percent: 60, level: 'normal' })
})

test('no persisted window yields no indicator', () => {
  assert.equal(usageFromTrajectory([trajectory({ request_snapshot: { messages: [] } })]), null)
  assert.equal(usageFromTrajectory([]), null)
})

test('Codex last request includes cache and replaces estimates identically after reload', () => {
  const fields = { max_context_tokens: 2000, context_input_tokens: 400 }
  const live = usageFromEvents([event('model.completed', { ...fields, usage: { input_tokens: 1900 } }, 2)])
  assert.equal(live?.source, 'measured')
  assert.equal(live?.percent, 20)
  assert.deepEqual(usageFromTrajectory([trajectory({
    request_snapshot: { runtime: 'codex', max_context_tokens: 2000 },
    response_snapshot: { context_input_tokens: 400 },
  })]), live)
})

test('Codex without a measurement clears stale usage and never substitutes the turn delta', () => {
  const live = usageFromEvents([
    event('model.started', { max_context_tokens: 2000, input_estimate_tokens: 500 }, 1),
    event('model.started', { max_context_tokens: 2000, context_input_tokens: null }, 2),
  ])
  assert.equal(live?.source, 'unknown')
  assert.equal(live?.percent, null)
  assert.deepEqual(usageFromTrajectory([trajectory({
    request_snapshot: { runtime: 'codex', max_context_tokens: 2000 },
  })]), live)
})
