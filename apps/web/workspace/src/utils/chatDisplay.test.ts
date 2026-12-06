import assert from 'node:assert/strict'
import { test } from 'node:test'
import { projectDisplayEvents, type DisplayEvent } from './chatDisplay'
import { normalizeChatDisplay } from '@nexus-web/core/api/chat-display'

const call = (name: string, success = true): DisplayEvent => ({ type: 'tool_call', tool_name: name, success })
test('简洁模式合并连续调用但保留错误和交互边界，原始流不变', () => {
  const events = [call('read'), call('read'), call('read', false), call('read'),
    { type: 'agent_prompt_required' }, call('read'), { type: 'stop' }, { type: 'progress', content: '  ' }]
  const projected = projectDisplayEvents(events, 'new')
  assert.equal(projected.length, 5)
  assert.equal(projected[0]?.display_count, 2)
  assert.equal(projected[1]?.success, false)
  assert.equal(events.length, 8)
  assert.equal((events[0] as DisplayEvent).display_count, undefined)
})
test('完整和调试保留所有调用，隐藏模式保留错误和必要交互', () => {
  const events = [call('read'), call('read'), call('read', false), { type: 'tool_approval_required' },
    { type: 'memory_draft' }, { type: 'answer', content: 'done' }, { type: 'agent_complete' }]
  assert.equal(projectDisplayEvents(events, 'all').length, 6)
  assert.equal(projectDisplayEvents(events, 'verbose').length, 6)
  assert.deepEqual(projectDisplayEvents(events, 'off').map(e => e.type), ['tool_call', 'tool_approval_required', 'memory_draft', 'answer'])
})
test('并行调用未全部结束时仍显示进行中，旧偏好按字段回退', () => {
  assert.equal(projectDisplayEvents([{ ...call('read'), pending: true }, call('read')], 'new')[0]?.pending, true)
  assert.deepEqual(normalizeChatDisplay({ mode: 'bad', auto_collapse: false, friendly_tool_labels: 'false' }),
    { mode: 'new', auto_collapse: false, friendly_tool_labels: true })
})
