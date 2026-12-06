import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { RunEvent } from '@nexus-web/core/api/native-run-types'
import { toAgentEventStream } from './nexusAgentEvents'
import { partitionRunReplies, runPreview } from './nexusRunReplies'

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
  assert.deepEqual(runPreview(live.steps, true), { toolCount: 2, toolName: 'search', text: 'found 12' })
  assert.deepEqual(runPreview(live.steps, false), { toolCount: 0, toolName: undefined, text: '' })
})
