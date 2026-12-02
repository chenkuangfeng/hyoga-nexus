import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'
import { estimateResultTokens, toolResultDeliveries } from './trajectoryRelations'

const record = (sequence: number, messages: unknown[] = [], extra: Partial<RunTrajectoryRecord> = {}): RunTrajectoryRecord => ({
  id: `request-${sequence}`, run_id: 'run-a', sequence, turn: sequence, attempt: 1, purpose: 'assistant',
  status: 'completed', input_estimate_tokens: 300, run_total_tokens: 400,
  request_snapshot: { messages }, response_snapshot: {}, usage: { input: 300, output: 100 },
  error_code: null, started_at: '2026-12-01T00:00:00Z', completed_at: '2026-12-01T00:00:01Z', ...extra,
})
const result = (id: string, content: string) => ({ role: 'tool', tool_call_id: id, content })

test('tools share a subsequent request without attributing its complete usage to either tool', () => {
  const origin = record(1)
  const next = record(2, [result('a', '短结果'), result('b', 'abcdefghijkl')])
  const a = toolResultDeliveries([next], origin, 'a'), b = toolResultDeliveries([next], origin, 'b')
  assert.equal(a[0]?.record.id, b[0]?.record.id)
  assert.equal(a[0]?.estimatedTokens, 3)
  assert.equal(b[0]?.estimatedTokens, 3)
  assert.notEqual(a[0]?.estimatedTokens, next.usage.input)
})

test('retries and later compacted views preserve sent text and request status in sequence order', () => {
  const origin = record(1)
  const first = record(2, [result('a', 'tool preview')], { status: 'failed' })
  const retry = record(3, [result('a', 'tool preview')], { status: 'running' })
  const later = record(4, [result('a', '索引')])
  const found = toolResultDeliveries([later, retry, first], origin, 'a')
  assert.deepEqual(found.map(item => item.record.status), ['failed', 'running', 'completed'])
  assert.deepEqual(found.map(item => item.content), ['tool preview', 'tool preview', '索引'])
  assert.equal(found[2]?.estimatedTokens, 2)
})

test('no guessing from missing IDs, other runs, assistant calls or preceding requests', () => {
  const origin = record(2)
  assert.deepEqual(toolResultDeliveries([
    record(1, [result('a', 'before')]),
    record(2, [result('a', 'same')]),
    record(3, [result('a', 'other')], { run_id: 'run-b' }),
    record(4, [{ role: 'tool', content: 'legacy' }, { role: 'assistant', tool_call_id: 'a', content: 'text' }]),
  ], origin, 'a'), [])
})

test('empty result is still carried and estimates zero; CJK estimates are explicit text heuristics', () => {
  assert.equal(toolResultDeliveries([record(2, [result('a', '')])], record(1), 'a')[0]?.estimatedTokens, 0)
  assert.equal(estimateResultTokens('中文abcd'), 3)
})

test('request total uses recorded protocol accounting, and never guesses legacy cache semantics', async () => {
  const { requestTokens } = await import('./trajectoryRelations')
  const anthropic = record(1, [], { usage: { input: 10, output: 2, cache_read: 20, cache_creation: 30 },
    response_snapshot: { total_tokens: 62 } })
  assert.equal(requestTokens(anthropic), 62)
  assert.equal(requestTokens(record(1)), null)
  assert.equal(requestTokens(record(1, [], { response_snapshot: { total_tokens: -1 } })), null)
})

test('progressive tool calls display the real tool and only its own arguments', async () => {
  const { toolCallPresentation } = await import('./trajectoryRelations')
  const shown = toolCallPresentation('tool_call', JSON.stringify({ name: 'weather_lookup', arguments: { city: '北京' } }))
  assert.equal(shown.name, 'weather_lookup')
  assert.deepEqual(JSON.parse(shown.arguments), { city: '北京' })
  assert.equal(toolCallPresentation('echo', '{bad').arguments, '{bad')
  assert.equal(toolCallPresentation('tool_call', '{bad').name, 'tool_call')
  assert.equal(toolCallPresentation('tool_call', JSON.stringify({ name: 'echo', arguments: null })).name, 'tool_call')
  assert.deepEqual(JSON.parse(toolCallPresentation('tool_call', JSON.stringify({ name: 'echo', arguments: '{"text":"x"}' })).arguments), { text: 'x' })
})
