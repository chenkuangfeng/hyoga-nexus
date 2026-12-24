import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readableValue, presentedToolCalls, requestSegments, groupRequestSegments, toolDefinitions, prepareTrajectoryMarkdown, type RequestGroup } from './trajectoryPresentation'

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

test('consecutive tool calls collapse into one boxed group without merging separate turns', () => {
  const segments = requestSegments({ messages: [
    { role: 'user', content: '查' },
    { role: 'assistant', tool_calls: [{ id: 'a', name: 'read', arguments: '{}' }, { id: 'b', name: 'search', arguments: '{}' }] },
    { role: 'tool', tool_call_id: 'a', content: 'A' },
    { role: 'tool', tool_call_id: 'b', content: 'B' },
    { role: 'assistant', content: '中间回答' },
    { role: 'assistant', tool_calls: [{ id: 'c', name: 'write', arguments: '{}' }] },
    { role: 'tool', tool_call_id: 'c', content: 'C' },
  ] })
  const groups = groupRequestSegments(segments)
  assert.deepEqual(groups.map(group => group.kind), ['conversation', 'calls', 'conversation', 'calls'])
  const calls = groups.filter((group): group is Extract<RequestGroup, { kind: 'calls' }> => group.kind === 'calls')
  assert.equal(calls.length, 2)
  assert.equal(calls[0]!.calls.length, 2)
  assert.equal(calls[1]!.calls.length, 1)
  assert.deepEqual(calls[0]!.calls.map(call => call.call.name), ['read', 'search'])
  assert.equal(groupRequestSegments([]).length, 0)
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

test('prepareTrajectoryMarkdown isolates custom XML fences so Markdown and line breaks survive sanitization', () => {
  const customPrompt = [
    '## Skills',
    'Load when needed.',
    '<reference_data source="skills:catalog">',
    '- skill-a: desc',
    '- skill-b: desc',
    '</reference_data>',
    '',
    '<environment_context>',
    '  <cwd>/workspace</cwd>',
    '  <shell>bash</shell>',
    '</environment_context>',
    '',
    '```xml',
    '<reference_data source="literal">',
    '```',
  ].join('\n')

  const prepared = prepareTrajectoryMarkdown(customPrompt)
  assert.match(prepared, /\n\n`<reference_data source="skills:catalog">`\n\n- skill-a: desc\n- skill-b: desc\n\n`<\/reference_data>`/)
  assert.match(prepared, /`<environment_context>`\n\n`<cwd>\/workspace<\/cwd>`\n`<shell>bash<\/shell>`\n\n`<\/environment_context>`/)
  assert.match(prepared, /```xml\n<reference_data source="literal">\n```/)

  const transcript = '<prior_conversation_transcript>\nHistorical reference only.\n\n[user] 你好\n[assistant] 你好！\n</prior_conversation_transcript>'
  const preparedTranscript = prepareTrajectoryMarkdown(transcript)
  assert.equal(
    preparedTranscript,
    '`<prior_conversation_transcript>`\n\nHistorical reference only.\n\n[user] 你好\n[assistant] 你好！\n\n`</prior_conversation_transcript>`',
  )
})
