import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { ConversationMessage, RunEvent } from '@nexus-web/core/api/native-run-types'
import { buildChatRows, runsNeedingEvents, runTimingFromEvents, statusFromEvents, transcriptMarkdown } from './nexusChatTranscript.ts'

let seq = 0
function msg(role: string, content: string, runId: string | null): ConversationMessage {
  seq += 1
  return { id: `m${seq}`, run_id: runId, sequence: seq, role, content, created_at: `2026-11-05T10:00:0${seq % 10}Z` }
}
function ev(runId: string, type: string, payload: Record<string, unknown> = {}, sequence = 1): RunEvent {
  return { event_id: `${runId}-${sequence}`, run_id: runId, sequence, event_type: type, schema_version: 1, payload, occurred_at: '' } as RunEvent
}

test('user messages and one assistant row per run, tool rows folded into the run', () => {
  const messages = [msg('user', 'hi', 'r1'), msg('assistant', '', 'r1'), msg('tool', 'out', 'r1'), msg('assistant', 'Answer', 'r1'),
    msg('user', 'again', 'r2'), msg('assistant', 'Second', 'r2')]
  const rows = buildChatRows(messages, new Map())
  assert.deepEqual(rows.map(r => r.role), ['user', 'assistant', 'user', 'assistant'])
  const first = rows[1] as { content: string; isAgentMode: boolean; is_completed: boolean }
  assert.equal(first.content, 'Answer')
  assert.equal(first.isAgentMode, false)
  assert.equal(first.is_completed, true)
})

test('a run with events renders its timeline', () => {
  const messages = [msg('user', 'hi', 'r1'), msg('assistant', 'Hello', 'r1')]
  const events = new Map([['r1', [ev('r1', 'message.delta', { text: 'Hello', turn: 0 }, 1), ev('r1', 'run.completed', {}, 2)]]])
  const row = buildChatRows(messages, events)[1] as { isAgentMode: boolean; agentEventStream: Array<{ type: string; done?: boolean }> }
  assert.equal(row.isAgentMode, true)
  assert.equal(row.agentEventStream[0].type, 'answer')
  assert.equal(row.agentEventStream[0].done, true)
})

test('pending inputs and the live run are appended until persisted', () => {
  const live = { id: 'r9', status: 'running', events: [ev('r9', 'message.delta', { text: 'typing', turn: 0 })] }
  const rows = buildChatRows([msg('user', 'hi', 'r1'), msg('assistant', 'a', 'r1')], new Map(), ['next'], live)
  assert.deepEqual(rows.map(r => r.role), ['user', 'assistant', 'user', 'assistant'])
  assert.equal((rows[3] as { is_completed: boolean }).is_completed, false)
  const persisted = buildChatRows([msg('user', 'x', 'r9'), msg('assistant', 'done', 'r9')], new Map(), [],
    { id: 'r9', status: 'completed', events: live.events })
  assert.equal(persisted.filter(r => r.role === 'assistant').length, 1)
})

test('terminal status comes from the run event; events are requested once per finished run', () => {
  assert.equal(statusFromEvents([ev('r', 'run.started'), ev('r', 'run.cancelled', {}, 2)]), 'cancelled')
  assert.equal(statusFromEvents([]), 'completed')
  const messages = [msg('user', 'a', 'r1'), msg('assistant', 'b', 'r1'), msg('user', 'c', 'r2')]
  assert.deepEqual(runsNeedingEvents(messages, new Set(['r1']), 'r3'), ['r2'])
})

test('copy as markdown lists turns under the title', () => {
  const rows = buildChatRows([msg('user', 'Q', 'r1'), msg('assistant', 'A', 'r1')], new Map())
  assert.equal(transcriptMarkdown('T', rows, { user: 'User', assistant: 'Assistant' }), '# T\n\n## User\n\nQ\n\n## Assistant\n\nA\n')
})

test('assistant rows carry the memories their Run used', () => {
  const messages = [msg('user', '你好', 'r1'), msg('assistant', '好的', 'r1')]
  const events = new Map([['r1', [
    ev('r1', 'memory.used', { source: 'resident', entries: [{ id: 'p1', title: '风格', kind: 'profile', version: 1 }] }, 1),
    ev('r1', 'run.completed', {}, 2),
  ]]])
  const [, row] = buildChatRows(messages, events)
  assert.equal(row.role, 'assistant')
  assert.deepEqual(row.role === 'assistant' ? row.used_memories : null, [{ id: 'p1', kind: 'profile', content: '风格' }])
})

test('knowledge citations of a Run are merged by handle onto its answer row', () => {
  const rows = buildChatRows([
    { id: 'u', run_id: 'r1', sequence: 1, role: 'user', content: 'q', created_at: '' },
    { id: 'a1', run_id: 'r1', sequence: 2, role: 'assistant', content: 'x [ID:2] [ID:1]', created_at: '',
      citations: [{ handle: 2, chunk_id: 'c2', filename: 'b.md' }, { handle: 1, chunk_id: 'c1', filename: 'a.md' }] },
    { id: 'a2', run_id: 'r1', sequence: 3, role: 'assistant', content: 'y [ID:1]', created_at: '',
      citations: [{ handle: 1, chunk_id: 'c1', filename: 'a.md' }] },
  ] as never, new Map(), [], null)
  const answer = rows.find(row => row.role === 'assistant')
  assert.ok(answer && answer.role === 'assistant')
  assert.deepEqual(answer.citations.map(item => item.handle), [1, 2])
})

test('latest failed Run explains its snapshot even when no terminal events were loaded yet', async () => {
  const { describeRunFailure } = await import('@nexus-web/core/utils/runFailure')
  const { runtimeFailuresZh } = await import('@nexus-web/core/i18n/runtimeFailureMessages')
  const t = (key: string, values: Record<string, string | number> = {}) => {
    const template = key.split('.').slice(1).reduce<unknown>((value, name) => (value as Record<string, unknown>)[name], runtimeFailuresZh)
    return String(template).replace(/\{(\w+)\}/g, (_, name: string) => String(values[name]))
  }
  const failureMessage = (code: string, details?: unknown) => describeRunFailure(code, details, t)
  const messages = [msg('user', 'check', 'r1'), msg('assistant', 'partial answer', 'r1')]
  const rows = buildChatRows(messages, new Map(), [], { id: 'r1', status: 'failed', events: [], options: {
    failureCode: 'budget_exhausted', failureDetails: { reason: 'max_seconds', used: 603, limit: 600 },
  } }, { failureMessage })
  const answer = rows.at(-1) as { agentEventStream: Array<{ type: string; content?: string; done?: boolean }> }
  assert.match(answer.agentEventStream.at(-1)?.content ?? '', /已用 10.05 分钟，上限 10 分钟/)
  assert.equal(answer.agentEventStream.at(-1)?.done, true)
})

test('historical interruption uses its own terminal diagnostic rather than a newer Run budget', () => {
  const messages = [msg('user', 'old', 'old'), msg('assistant', 'old partial', 'old'), msg('user', 'new', 'new')]
  const events = new Map([['old', [ev('old', 'run.interrupted', { error_code: 'interrupted', error_details: { reason: 'worker_shutdown' } })]]])
  const rows = buildChatRows(messages, events, [], { id: 'new', status: 'failed', events: [], options: {
    failureCode: 'budget_exhausted', failureDetails: { reason: 'max_tokens', used: 1000, limit: 1000 },
  } }, { failureMessage: (_code, details) => String((details as { reason?: string })?.reason) })
  const old = rows[1] as { agentEventStream: Array<{ content?: string }> }
  assert.equal(old.agentEventStream.at(-1)?.content, 'worker_shutdown')
  const recent = rows.at(-1) as { agentEventStream: Array<{ content?: string }> }
  assert.equal(recent.agentEventStream.at(-1)?.content, 'max_tokens')
})

test('an earlier Run that failed before any assistant message still gets exactly one failure answer', () => {
  const messages = [msg('user', 'first instruction', 'early'), msg('user', 'correction', 'early'), msg('system', 'internal note', 'early'),
    msg('user', 'later instruction', 'later'), msg('assistant', 'later answer', 'later')]
  const events = new Map([['early', [ev('early', 'run.failed', { error_code: 'model_authentication_failed' })]]])
  const rows = buildChatRows(messages, events, [], null, { failureMessage: code => `Failure: ${code}` })
  assert.deepEqual(rows.map(row => row.role), ['user', 'user', 'assistant', 'user', 'assistant'])
  const failed = rows[2] as { run_id: string; agentEventStream: Array<{ content?: string }> }
  assert.equal(failed.run_id, 'early')
  assert.equal(failed.agentEventStream.at(-1)?.content, 'Failure: model_authentication_failed')
})

test('mid-run steers share one final answer and one event timeline after all user inputs', () => {
  const messages = [msg('user', '调查问题', 'r1'), msg('assistant', '正在检查', 'r1'),
    msg('tool', '第一次结果', 'r1'), msg('user', '补充检查日志', 'r1'),
    msg('assistant', '继续检查', 'r1'), msg('tool', '第二次结果', 'r1'),
    msg('user', '也检查配置', 'r1'), msg('assistant', '最终结论', 'r1')]
  const events = [ev('r1', 'message.delta', { text: '最终结论', turn: 2 }), ev('r1', 'run.completed', {}, 2)]
  const rows = buildChatRows(messages, new Map([['r1', events]]))
  assert.deepEqual(rows.map(row => row.role), ['user', 'user', 'user', 'assistant'])
  const answers = rows.filter(row => row.role === 'assistant')
  assert.equal(answers.length, 1)
  assert.equal(new Set(rows.map(row => row.id)).size, rows.length)
  assert.equal(answers[0].content, '正在检查\n\n继续检查\n\n最终结论')
  assert.equal(answers[0].assistant_message_id, messages.at(-1)?.id)
  assert.equal(answers[0].agentEventStream.filter(event => event.type === 'answer').length, 1)
  assert.equal(transcriptMarkdown('调查', rows, { user: '用户', assistant: '助手' }).match(/最终结论/g)?.length, 1)
})

test('steered history without loaded events merges texts and citations once', () => {
  const messages = [msg('user', '问题', 'r1'),
    { ...msg('assistant', '线索', 'r1'), citations: [{ handle: 1, chunk_id: 'c1', filename: 'a.md' }] },
    msg('user', '补充', 'r1'),
    { ...msg('assistant', '结论', 'r1'), citations: [{ handle: 2, chunk_id: 'c2', filename: 'b.md' }] }]
  const rows = buildChatRows(messages, new Map())
  assert.deepEqual(rows.map(row => row.role), ['user', 'user', 'assistant'])
  const answer = rows[2]
  assert.ok(answer.role === 'assistant')
  assert.equal(answer.isAgentMode, false)
  assert.equal(answer.content, '线索\n\n结论')
  assert.deepEqual(answer.citations.map(citation => citation.handle), [1, 2])
})

test('pending steers precede the live answer and do not move earlier Run answers', () => {
  const messages = [msg('user', '旧问题', 'old'), msg('assistant', '旧回答', 'old'),
    msg('user', '当前问题', 'live'), msg('assistant', '正在检查', 'live'), msg('tool', '结果', 'live')]
  const live = { id: 'live', status: 'running', events: [ev('live', 'message.delta', { text: '正在检查', turn: 0 })] }
  const rows = buildChatRows(messages, new Map(), ['补充一', '补充二'], live)
  assert.deepEqual(rows.map(row => row.role), ['user', 'assistant', 'user', 'user', 'user', 'assistant'])
  assert.deepEqual(rows.filter(row => row.role === 'assistant').map(row => row.run_id), ['old', 'live'])
  assert.equal(rows.at(-1)?.role === 'assistant' && rows.at(-1)?.id, 'live')
  const settled = buildChatRows([...messages, msg('user', '补充一', 'live'), msg('user', '补充二', 'live'),
    msg('assistant', '完成', 'live')], new Map(), [], { ...live, status: 'completed' })
  assert.deepEqual(settled.map(row => row.role), rows.map(row => row.role))
})

test('identical answers from separate Runs remain distinct after steering', () => {
  const rows = buildChatRows([msg('user', '问题一', 'r1'), msg('assistant', '', 'r1'),
    msg('user', '补充', 'r1'), msg('assistant', '相同回答', 'r1'),
    msg('user', '问题二', 'r2'), msg('assistant', '相同回答', 'r2')], new Map())
  assert.deepEqual(rows.filter(row => row.role === 'assistant').map(row => row.content), ['相同回答', '相同回答'])
})

test('交错到达的 Run 消息只渲染一次对应的回答', () => {
  const rows = buildChatRows([
    msg('user', '原问题', 'r1'),
    msg('assistant', '处理中', 'r1'),
    msg('user', '下一轮问题', 'r2'),
    msg('user', '补充要求', 'r1'),
    msg('assistant', '最终结果', 'r1'),
  ], new Map())
  assert.deepEqual(rows.filter(row => row.role === 'assistant').map(row => [row.id, row.content]), [
    ['r1', '处理中\n\n最终结果'],
  ])
})

test('即时追加按 ID 与持久消息接续，相同正文的独立追加各占一行', () => {
  const original = msg('user', '原问题', 'r1')
  const first = { id: 'steer1', runId: 'r1', content: '补充要求' }
  const second = { ...first, id: 'steer2' }
  const live = { id: 'r1', status: 'running', events: [] }
  const persisted = { ...msg('user', first.content, 'r1'), id: first.id }
  const previews = [first, first, second, { ...first, id: 'old', runId: 'old-run' }]
  for (const messages of [[original], [original, persisted]]) {
    const users = buildChatRows(messages, new Map(), previews, live).filter(row => row.role === 'user')
    assert.deepEqual(users.map(row => row.id), [original.id, first.id, second.id])
  }
})

test('只有常驻记忆事件时不生成助手占位', () => {
  const events = [ev('r1', 'memory.used', { entries: [{ id: 'memory1', title: '回复偏好', kind: 'preference' }] })]
  const rows = buildChatRows([], new Map(), ['你好'], { id: 'r1', status: 'running', events })
  assert.deepEqual(rows.map(row => row.role), ['user'])
})

test('runTimingFromEvents derives start timestamp and elapsed duration onto assistant row', () => {
  const timed = [
    { ...ev('r1', 'run.queued', {}, 1), occurred_at: '2026-12-07T10:00:00Z' },
    { ...ev('r1', 'run.started', {}, 2), occurred_at: '2026-12-07T10:00:01Z' },
    { ...ev('r1', 'message.completed', { turn: 1, text: 'done' }, 3), occurred_at: '2026-12-07T10:00:13Z' },
    { ...ev('r1', 'run.completed', {}, 4), occurred_at: '2026-12-07T10:00:14Z' },
  ]
  assert.deepEqual(runTimingFromEvents(timed), {
    startedAtMs: Date.parse('2026-12-07T10:00:01Z'),
    durationMs: 13_000,
  })
  const rows = buildChatRows([msg('user', 'hi', 'r1'), msg('assistant', 'done', 'r1')], new Map([['r1', timed]]))
  const assistant = rows[1]
  assert.equal(assistant.role, 'assistant')
  if (assistant.role === 'assistant') {
    assert.equal(assistant.started_at_ms, Date.parse('2026-12-07T10:00:01Z'))
    assert.equal(assistant.duration_ms, 13_000)
  }
})

test('user rows preserve file_refs both while a pending turn is running and after persistence', () => {
  const persistedRef = { name: 'old.pdf', path: '/uploads/old.pdf', revision: '1:10' }
  const pendingRef = { name: 'new.pdf', path: '/uploads/new.pdf', revision: '2:20' }
  const messages: ConversationMessage[] = [
    { ...msg('user', 'first', 'r1'), file_refs: [persistedRef] },
    msg('assistant', 'ok', 'r1'),
  ]
  const live = { id: 'r2', status: 'running', events: [ev('r2', 'message.delta', { text: 'working', turn: 0 })] }
  const rows = buildChatRows(messages, new Map(), [{ content: 'second', file_refs: [pendingRef] }], live)
  assert.deepEqual(rows.map(row => row.role), ['user', 'assistant', 'user', 'assistant'])
  assert.deepEqual(rows[0].role === 'user' ? rows[0].file_refs : null, [persistedRef])
  assert.deepEqual(rows[2].role === 'user' ? rows[2].file_refs : null, [pendingRef])
})
