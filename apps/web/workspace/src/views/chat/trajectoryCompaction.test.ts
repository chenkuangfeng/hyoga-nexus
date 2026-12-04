import assert from 'node:assert/strict'
import { test } from 'node:test'
import { compactionInfo, compactionNumber, isModelRequest } from './trajectoryCompaction'
import type { RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'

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
