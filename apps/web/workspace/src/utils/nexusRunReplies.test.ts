import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { RunEvent } from '@nexus-web/core/api/native-run-types'
import { foldProgressIntoThinking } from './agentTimelinePresentation'
import { toAgentEventStream } from './nexusAgentEvents'
import { collectRunProcess, finalAnswerSealed, formatLiveElapsed, formatRunDuration, parseUtcTimestamp, partitionRunReplies, presentReplyAnswer, runPreview, shouldHideLiveActivity } from './nexusRunReplies'

function events(rows: [string, Record<string, unknown>][]): RunEvent[] {
  return rows.map(([event_type, payload], index) => ({
    event_type, payload, sequence: index + 1, event_id: `ev-${index}`, run_id: 'run',
    schema_version: 1, occurred_at: '',
  }))
}

test('durable replies absorb their own preceding steps and keep an independent live draft', () => {
  const input = events([
    ['message.delta', { turn: 1, text: 'first' }],
    ['reasoning.completed', { turn: 1, text: 'think before first output' }],
    ['message.completed', { turn: 1, text: 'first', interim: true }],
    ['tool.started', { invocation_id: 'c', name: 'search' }],
    ['tool.completed', { invocation_id: 'c', summary: 'found' }],
    ['reasoning.completed', { turn: 2, text: 'inspect result' }],
    ['message.delta', { turn: 2, text: 'second' }],
  ])
  const live = partitionRunReplies(toAgentEventStream(input, 'running'), false)
  assert.equal(live.replies.length, 1)
  assert.deepEqual(live.replies[0]?.steps.map(step => step.type), ['thinking'])
  assert.deepEqual(live.steps.map(step => step.type), ['tool_call', 'thinking'])
  assert.equal(live.draft?.content, 'second')
  const completed = { ...input[6]!, event_type: 'message.completed' }
  const replay = partitionRunReplies(toAgentEventStream([
    ...input.filter(event => event.event_type !== 'message.delta'), completed,
  ], 'completed'), true)
  assert.equal(replay.replies[0]?.answer.id, live.replies[0]?.answer.id)
  assert.equal(replay.replies[1]?.answer.id, live.draft?.id)
  assert.deepEqual(replay.replies[1]?.steps.map(step => step.type), ['tool_call', 'thinking'])
  assert.equal(replay.draft, undefined)
})

test('parallel calls use latest progress and pending interactions are separate', () => {
  const input = events([
    ['reasoning.delta', { turn: 1, text: 'previous reasoning' }],
    ['tool.started', { invocation_id: 'a', name: 'search' }],
    ['tool.started', { invocation_id: 'b', name: 'read_file' }],
    ['tool.progress', { invocation_id: 'b', text: 'reading' }],
    ['tool.progress', { invocation_id: 'a', text: 'found 12' }],
    ['input.requested', { input_request_id: 'question', question: 'Which date?' }],
  ])
  const live = partitionRunReplies(toAgentEventStream(input, 'waiting_input'), false)
  assert.equal(live.alerts[0]?.type, 'agent_prompt_required')
  assert.deepEqual(runPreview(live.steps, true), { toolCount: 2, toolName: 'search', toolNames: ['search', 'read_file'], completed: undefined, text: 'found 12' })
  assert.deepEqual(runPreview(live.steps, false), { toolCount: 0, toolName: undefined, toolNames: [], completed: undefined, text: '' })
})

test('tools are identifiable before reporting and after completion while the model waits', () => {
  const input = events([['tool.started', { invocation_id: 'tool', name: 'search' }]])
  const running = partitionRunReplies(toAgentEventStream(input, 'running'), false)
  assert.deepEqual(runPreview(running.steps, true).toolNames, ['search'])
  const snapshot = events([
    ['tool.started', { invocation_id: 'tool', name: 'search' }],
    ['tool.started', { invocation_id: 'later-call', name: 'read_file' }],
    ['tool.completed', { invocation_id: 'later-call', summary: 'read first' }],
    ['tool.completed', { invocation_id: 'tool', summary: 'found 12' }],
  ])
  const received = partitionRunReplies(toAgentEventStream(snapshot, 'running'), false)
  const preview = runPreview(received.steps, true)
  assert.deepEqual(preview.toolNames, [])
  assert.equal(preview.completed?.tool_name, 'search')
  assert.equal(preview.completed?.tool_data.summary, 'found 12')
})

test('final answer is sealed only once the last reply is finalized with nothing pending', () => {
  const interim = partitionRunReplies(toAgentEventStream(events([
    ['message.completed', { turn: 1, text: 'interim', interim: true }],
    ['tool.started', { invocation_id: 'c', name: 'search' }],
  ]), 'running'), false)
  assert.equal(finalAnswerSealed(interim), false)

  const streaming = partitionRunReplies(toAgentEventStream(events([
    ['message.completed', { turn: 1, text: 'interim', interim: true }],
    ['tool.started', { invocation_id: 'c', name: 'search' }],
    ['tool.completed', { invocation_id: 'c', summary: 'found' }],
    ['message.delta', { turn: 2, text: 'final' }],
  ]), 'running'), false)
  assert.equal(finalAnswerSealed(streaming), false)

  const empty = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.delta', { turn: 1, text: 'thinking' }],
  ]), 'running'), false)
  assert.equal(finalAnswerSealed(empty), false)

  const done = partitionRunReplies(toAgentEventStream(events([
    ['message.completed', { turn: 1, text: 'interim', interim: true }],
    ['tool.started', { invocation_id: 'c', name: 'search' }],
    ['tool.completed', { invocation_id: 'c', summary: 'found' }],
    ['message.completed', { turn: 2, text: 'final' }],
  ]), 'completed'), true)
  assert.equal(finalAnswerSealed(done), true)
})

test('live activity stays visible while streaming draft and hides on user prompts or sealed final answer', () => {
  const reasoningOnly = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.delta', { turn: 1, text: 'analyzing' }],
  ]), 'running'), false)
  assert.equal(shouldHideLiveActivity(reasoningOnly), false)

  const streamingDraft = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.delta', { turn: 1, text: 'analyzing' }],
    ['message.delta', { turn: 1, text: 'Here is the answer.' }],
  ]), 'running'), false)
  assert.equal(shouldHideLiveActivity(streamingDraft), false)

  const sealedFinal = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.completed', { turn: 1, text: 'analyzing' }],
    ['message.completed', { turn: 1, text: 'Here is the answer.' }],
  ]), 'running'), false)
  assert.equal(shouldHideLiveActivity(sealedFinal), true)

  const waitingInput = partitionRunReplies(toAgentEventStream(events([
    ['input.requested', { input_request_id: 'q1', question: 'Which env?' }],
  ]), 'waiting_input'), false)
  assert.equal(shouldHideLiveActivity(waitingInput), true)
})

test('interim reply presentation stays an answer event instead of folding into a progress step', () => {
  const parsed = partitionRunReplies(toAgentEventStream(events([
    ['message.completed', { turn: 1, text: 'First I will inspect logs.', interim: true }],
    ['tool.started', { invocation_id: 'c', name: 'read_file' }],
    ['tool.completed', { invocation_id: 'c', summary: 'ok' }],
    ['message.completed', { turn: 2, text: 'All clear.' }],
  ]), 'completed'), true)

  const interim = presentReplyAnswer(parsed.replies[0]!.answer, false)
  assert.equal(interim.superseded, false)
  assert.equal(interim.intermediate_answer, true)
  const folded = foldProgressIntoThinking([interim])
  assert.equal(folded.length, 1)
  assert.equal(folded[0]?.type, 'answer')

  const final = presentReplyAnswer(parsed.replies[1]!.answer, true)
  assert.equal(final.superseded, false)
  assert.equal(final.intermediate_answer, undefined)
})

test('collectRunProcess aggregates reasoning rounds and tool calls across replies and splits interim vs final', () => {
  const parsed = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.completed', { turn: 1, text: 'check logs' }],
    ['message.completed', { turn: 1, text: 'I will check logs.', interim: true }],
    ['tool.started', { invocation_id: 't1', name: 'read_file' }],
    ['tool.completed', { invocation_id: 't1', summary: 'ok' }],
    ['reasoning.completed', { turn: 2, text: 'check config' }],
    ['message.completed', { turn: 2, text: 'Now checking config.', interim: true }],
    ['tool.started', { invocation_id: 't2', name: 'search_knowledge' }],
    ['tool.completed', { invocation_id: 't2', summary: 'found' }],
    ['message.completed', { turn: 3, text: 'Root cause identified.' }],
  ]), 'completed'), true)

  const overview = collectRunProcess(parsed)
  assert.equal(overview.reasoningRounds, 2)
  assert.equal(overview.toolCalls, 2)
  assert.deepEqual(overview.interimReplies.map(s => s.answer.content), ['I will check logs.', 'Now checking config.'])
  assert.equal(overview.finalReply?.answer.content, 'Root cause identified.')

  // While still running with only interim narration and a pending tool, there is no finalReply yet.
  const running = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.completed', { turn: 1, text: 'check logs' }],
    ['message.completed', { turn: 1, text: 'I will check logs.', interim: true }],
    ['tool.started', { invocation_id: 't1', name: 'read_file' }],
  ]), 'running'), false)
  const liveOverview = collectRunProcess(running)
  assert.equal(liveOverview.reasoningRounds, 1)
  assert.equal(liveOverview.toolCalls, 1)
  assert.equal(liveOverview.interimReplies.length, 1)
  assert.equal(liveOverview.finalReply, undefined)
})

test('failed tool calls stay inside steps timeline instead of surfacing in alerts', () => {
  const parsed = partitionRunReplies(toAgentEventStream(events([
    ['reasoning.completed', { turn: 1, text: 'try editing skill' }],
    ['tool.started', { invocation_id: 't1', name: 'manage_skill' }],
    ['tool.failed', { invocation_id: 't1', summary: 'skill_draft_unread', error_code: 'skill_draft_unread' }],
    ['tool.started', { invocation_id: 't2', name: 'manage_skill' }],
    ['tool.completed', { invocation_id: 't2', summary: 'draft updated' }],
    ['message.completed', { turn: 2, text: '已更新技能草稿。' }],
  ]), 'completed'), true)

  const overview = collectRunProcess(parsed)
  assert.equal(overview.alerts.length, 0)
  assert.equal(overview.toolCalls, 2)
  assert.equal(overview.steps.filter(step => step.type === 'tool_call').length, 2)
  assert.equal(overview.steps.some(step => step.type === 'tool_call' && step.success === false), true)
})

test('formatRunDuration formats seconds and minute-second pairs per locale', () => {
  assert.equal(formatRunDuration(300, 'zh-CN'), '1 秒')
  assert.equal(formatRunDuration(12_400, 'zh-CN'), '12 秒')
  assert.equal(formatRunDuration(60_000, 'zh-CN'), '1 分')
  assert.equal(formatRunDuration(125_000, 'zh-CN'), '2 分 5 秒')
  assert.equal(formatRunDuration(12_400, 'en-US'), '12s')
  assert.equal(formatRunDuration(125_000, 'en-US'), '2m 5s')
})

test('formatLiveElapsed returns minute-second pairs once elapsed reaches 60s', () => {
  assert.equal(formatLiveElapsed(0, 'zh-CN'), null)
  assert.equal(formatLiveElapsed(59, 'zh-CN'), null)
  assert.equal(formatLiveElapsed(60, 'zh-CN'), '1 分 0 秒')
  assert.equal(formatLiveElapsed(83, 'zh-CN'), '1 分 23 秒')
  assert.equal(formatLiveElapsed(125, 'zh-CN'), '2 分 5 秒')
  assert.equal(formatLiveElapsed(60, 'en-US'), '1m 0s')
  assert.equal(formatLiveElapsed(125, 'en-US'), '2m 5s')
})

test('parseUtcTimestamp treats naive ISO timestamps as UTC without altering zoned timestamps', () => {
  assert.equal(parseUtcTimestamp('2026-12-09T13:40:00'), Date.parse('2026-12-09T13:40:00Z'))
  assert.equal(parseUtcTimestamp('2026-12-09 13:40:00'), Date.parse('2026-12-09T13:40:00Z'))
  assert.equal(parseUtcTimestamp('2026-12-09T13:40:00+00:00'), Date.parse('2026-12-09T13:40:00Z'))
  assert.equal(parseUtcTimestamp('2026-12-09T21:40:00+08:00'), Date.parse('2026-12-09T13:40:00Z'))
  assert.equal(Number.isNaN(parseUtcTimestamp('')), true)
})
