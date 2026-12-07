import assert from 'node:assert/strict'
import { test } from 'node:test'
import { toolFailuresZh } from '@nexus-web/core/i18n/toolFailureMessages'
import { buildToolFailureView } from './toolFailureDisplay.ts'

const dict: Record<string, string> = {
  'toolFailures.unknown': toolFailuresZh.unknown,
  ...Object.fromEntries(Object.entries(toolFailuresZh.codes).map(([k, v]) => [`toolFailures.codes.${k}`, v])),
}
const t = (key: string) => dict[key] ?? key
const te = (key: string) => Object.hasOwn(dict, key)

test('returns null for pending or successful tool calls', () => {
  assert.equal(buildToolFailureView({ type: 'tool_call', pending: true, success: false }, t, te), null)
  assert.equal(buildToolFailureView({ type: 'tool_call', pending: false, success: true }, t, te), null)
  assert.equal(buildToolFailureView({ type: 'tool_call', pending: false }, t, te), null)
})

test('explains bare skill error codes with Chinese headline and keeps code badge', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: { summary: 'skill_draft_unread', error_code: 'skill_draft_unread' },
  }, t, te)
  assert.deepEqual(view, {
    headline: toolFailuresZh.codes.skill_draft_unread,
    detail: '',
    code: 'skill_draft_unread',
    expandable: false,
  })
})

test('splits leading error code prefix into readable headline plus concrete detail', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: {
      summary: 'skill_manage_missing_argument: action "edit" requires "skill_md" (pass the full SKILL.md text in `skill_md`, not `content`)',
      error_code: 'skill_manage_missing_argument',
    },
  }, t, te)
  assert.deepEqual(view, {
    headline: toolFailuresZh.codes.skill_manage_missing_argument,
    detail: 'action "edit" requires "skill_md" (pass the full SKILL.md text in `skill_md`, not `content`)',
    code: 'skill_manage_missing_argument',
    expandable: false,
  })
})

test('preserves multiline scan findings after leading code newline', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: {
      summary: 'skill_scan_blocked\nFindings: scripts/run.py:12 dangerous_exec',
      error_code: 'skill_scan_blocked',
    },
  }, t, te)
  assert.deepEqual(view, {
    headline: toolFailuresZh.codes.skill_scan_blocked,
    detail: 'Findings: scripts/run.py:12 dangerous_exec',
    code: 'skill_scan_blocked',
    expandable: false,
  })
})

test('shows natural-language tool errors directly without duplicating generic headline', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: {
      summary: '工具调用被安全规则拒绝（RULE-1）：禁止访问敏感路径。',
      error_code: 'tool_guard_denied',
    },
  }, t, te)
  assert.deepEqual(view, {
    headline: '',
    detail: '工具调用被安全规则拒绝（RULE-1）：禁止访问敏感路径。',
    code: 'tool_guard_denied',
    expandable: false,
  })
})

test('marks long multiline failure output as expandable while keeping code badge', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: {
      summary: 'line 1\nline 2\nline 3\nline 4',
      error_code: 'command_failed',
    },
  }, t, te)
  assert.equal(view?.headline, '')
  assert.equal(view?.detail, 'line 1\nline 2\nline 3\nline 4')
  assert.equal(view?.code, 'command_failed')
  assert.equal(view?.expandable, true)
})

test('falls back cleanly when both summary and error_code are missing', () => {
  const view = buildToolFailureView({
    type: 'tool_call',
    pending: false,
    success: false,
    tool_data: {},
  }, t, te)
  assert.deepEqual(view, {
    headline: toolFailuresZh.unknown,
    detail: '',
    code: '',
    expandable: false,
  })
})
