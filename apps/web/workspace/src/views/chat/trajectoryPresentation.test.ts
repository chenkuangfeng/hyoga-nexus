import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readableValue, presentedToolCalls, requestSegments, toolDefinitions } from './trajectoryPresentation'

test('structured content uses fields while literal and malformed text stays unchanged', () => {
  assert.deepEqual(readableValue('{"rows":[{"ok":false,"n":0}]}'), { rows: [{ ok: false, n: 0 }] })
  assert.deepEqual(readableValue('[1,"two",null]'), [1, 'two', null])
  for (const text of ['普通对话', '{bad', '66', 'false', 'null', '']) assert.equal(readableValue(text), text)
})

test('request sections preserve message/call/result order and match tool names only by call ID', () => {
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
  assert.deepEqual(segments.map(segment => segment.kind), ['conversation', 'conversation', 'conversation', 'call', 'call', 'result', 'result'])
  assert.deepEqual(segments[3], { kind: 'call', call: { id: 'a', name: 'lookup', arguments: { query: 'alpha' } } })
  assert.deepEqual(segments[5], { kind: 'result', id: 'a', name: 'lookup', content: { answer: '第一项' } })
  assert.deepEqual(segments[6], { kind: 'result', id: 'missing', name: '', content: '未知对应调用' })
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
