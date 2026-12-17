import assert from 'node:assert/strict'
import { test } from 'node:test'
import { contextSourceRows, contextStatus, compactionInfo, compactionNumber, compactionPhaseLabel, isModelRequest } from './trajectoryCompaction'
import type { RunEvent, RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'

const record = (purpose: string, request_snapshot = {}, response_snapshot = {}): RunTrajectoryRecord => ({
  id: '1', run_id: 'r', sequence: 1, turn: 1, attempt: 1, purpose, status: 'completed',
  request_snapshot, response_snapshot, input_estimate_tokens: 9000, usage: {}, run_total_tokens: 66,
  error_code: null, started_at: '', completed_at: '',
})
test('only real model requests count, preserving legacy purposes', () => {
  const rows = ['assistant', 'context_compaction', 'context_summary'].map(value => record(value))
  assert.equal(rows.filter(isModelRequest).length, 2)
  assert.equal(isModelRequest(record('legacy')), true)
})
test('running operations retain request metadata, completed results add measured output', () => {
  const row = record('context_compaction', { compaction: {tokens_before:9000, trigger_tokens:8500} },
    { compaction: {tokens_after:1800, strategy:'model_summary'} })
  assert.deepEqual(compactionInfo(row), { tokens_before:9000, trigger_tokens:8500, tokens_after:1800, strategy:'model_summary' })
  assert.equal(compactionNumber(compactionInfo(row), 'tokens_before'), 9000)
  assert.equal(compactionNumber(compactionInfo(row), 'target_tokens'), null)
  assert.equal(compactionNumber({tokens_after:'1800'}, 'tokens_after'), null)
  assert.equal(compactionNumber({tokens_after:-1}, 'tokens_after'), null)
  assert.deepEqual(compactionInfo(record('assistant', {compaction:[]}, {compaction:null})), {})
})


test('phase labels use explicit stages and avoid guessing old mixed tool/history operations', () => {
  assert.equal(compactionPhaseLabel({phase:'tool',strategy:'hermes_tool_prune'}),'tool')
  assert.equal(compactionPhaseLabel({phase:'history',strategy:'bounded_excerpts',model_called:true}),'history')
  assert.equal(compactionPhaseLabel({strategy:'model_summary'}),'model')
  assert.equal(compactionPhaseLabel({strategy:'tool_trim_and_excerpts'}),'unknown')
})

test('sync state only uses matching Run confirmations, never the assembly watermark', () => {
  const events = [
    { run_id: 'r', event_type: 'context.assembled', payload: { blocks: [{}, {}], source_watermark: 99 } },
    { run_id: 'r', event_type: 'runtime.thread_restarted', payload: {} },
    { run_id: 'other', event_type: 'runtime.thread_synced', payload: { sequence: 90 } },
    { run_id: 'r', event_type: 'runtime.thread_synced', payload: { sequence: 12 } },
  ] as RunEvent[]
  assert.equal(contextStatus('r', events.slice(0, 3)).confirmedSequence, null)
  assert.deepEqual(contextStatus('r', events), { sourceCount: 2, rebuilt: true, confirmedSequence: 12 })
})

test('context sources only expose authorized categories with positive integer counts', () => {
  const item = record('assistant')
  assert.deepEqual(contextSourceRows(item), [])
  item.context_sources = null
  assert.deepEqual(contextSourceRows(item), [])
  item.context_sources = { private_name: 8, memory: -1, plugin: 2, agent: 1, channel: 0, session: 1.5 }
  assert.deepEqual(contextSourceRows(item), [{ key: 'agent', count: 1 }, { key: 'plugin', count: 2 }])
})
