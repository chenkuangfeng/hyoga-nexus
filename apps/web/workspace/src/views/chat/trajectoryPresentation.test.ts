import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readableValue, presentedToolCalls, requestSegments, toolDefinitions } from './trajectoryPresentation'

test('structured content uses fields while literal and malformed text stays unchanged', () => {
  assert.deepEqual(readableValue('{"rows":[{"ok":false,"n":0}]}'), { rows: [{ ok: false, n: 0 }] })
  assert.deepEqual(readableValue('[1,"two",null]'), [1, 'two', null])
  for (const text of ['普通对话', '{bad', '66', 'false', 'null', '']) assert.equal(readableValue(text), text)
})

test('request sections preserve conversation/call order and group results only by call ID', () => {
  const snapshot = { messages: [
    { role: 'system', content: '系统说明' },
    { role: 'user', content: '查资料' },
    { role: 'assistant', content: '先查询', tool_calls: [
      { id: 'a', name: 'tool_call', arguments: '{"name":"lookup","arguments":{"query":"alpha"}}' },
      { id: 'b', name: 'read', arguments: '{"path":"b"}' },
    ] },
    { role: 'tool', tool_call_id: 'a', content: '{"answer":"第一项"}' },
    { role: 'tool', tool_call_id: 'missing', content: '未知对应调用' },
  ], tools: [{ name: 'hidden_definition', parameters: {} }] }
  const segments = requestSegments(snapshot)
  assert.deepEqual(segments.map(segment => segment.kind), ['conversation', 'conversation', 'conversation', 'call', 'call', 'result'])
  assert.deepEqual(segments[3], { kind: 'call', call: { id: 'a', name: 'lookup', arguments: { query: 'alpha' } }, result: { content: { answer: '第一项' } } })
  assert.deepEqual(segments[5], { kind: 'result', id: 'missing', name: '', content: '未知对应调用' })
  assert.ok(!JSON.stringify(segments).includes('hidden_definition'))
})

test('an assistant tool call with no text remains visible and invalid snapshot shapes are safe', () => {
  assert.deepEqual(requestSegments({ messages: [{ role: 'assistant', content: '', tool_calls: [{ id: 'a', name: 'read', arguments: '{bad' }] }] }),
    [{ kind: 'call', call: { id: 'a', name: 'read', arguments: '{bad' } }])
  assert.deepEqual(requestSegments({ messages: null }), [])
  assert.deepEqual(requestSegments({ messages: [null, 42] }), [])
  assert.deepEqual(presentedToolCalls([null, {}, { name: 42 }]), [])
})

test('tool definitions retain nested schemas and metadata independently from messages', () => {
  const schema = { type: 'object', properties: { query: { type: 'string', enum: ['a', 'b'] }, options: { type: 'object', additionalProperties: true } }, required: ['query'] }
  const definition = Object.freeze({ name: 'lookup', description: '查询资料', parameters: schema, side_effects: false, requires_approval: true })
  const result = toolDefinitions({ tools: [null, {}, definition] })
  assert.deepEqual(result, [{ name: 'lookup', description: '查询资料', parameters: schema, metadata: { side_effects: false, requires_approval: true } }])
  assert.equal(result[0]?.parameters, schema)
  assert.deepEqual(toolDefinitions({ tools: 'bad' }), [])
})

test('parallel results pair by ID in reverse order; ambiguous and missing IDs remain standalone', () => {
  const call = (id: string) => ({ id, name: 'read', arguments: '{}' })
  const segments = requestSegments({ messages: [
    { role: 'assistant', tool_calls: [call('a'), call('b'), call('duplicate'), call('duplicate'), call('')] },
    { role: 'tool', tool_call_id: 'b', content: 'B' },
    { role: 'tool', tool_call_id: 'a', content: 'A' },
    { role: 'tool', tool_call_id: 'duplicate', content: 'ambiguous' },
    { role: 'tool', content: 'missing' },
    { role: 'tool', tool_call_id: 'a', content: 'extra' },
  ] })
  assert.equal(segments.length, 8)
  assert.deepEqual(segments.slice(0, 2), [
    { kind: 'call', call: { id: 'a', name: 'read', arguments: {} }, result: { content: 'A' } },
    { kind: 'call', call: { id: 'b', name: 'read', arguments: {} }, result: { content: 'B' } },
  ])
  assert.deepEqual(segments.slice(5).map(segment => segment.kind), ['result', 'result', 'result'])
  assert.ok(segments.slice(2, 5).every(segment => segment.kind === 'call' && !segment.result))
})
