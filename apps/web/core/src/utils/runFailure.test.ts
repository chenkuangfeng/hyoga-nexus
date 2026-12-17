import assert from 'node:assert/strict'
import test from 'node:test'
import { describeRunFailure } from './runFailure'
import { runtimeFailuresZh, runtimeFailuresEn } from '../i18n/runtimeFailureMessages'
import { isRunFailureDetails } from '../api/native-run-types'
function translate(messages: typeof runtimeFailuresZh | typeof runtimeFailuresEn) {
  return (key: string, values: Record<string, string | number> = {}) => {
    const [root, ...parts] = key.split('.')
    assert.equal(root, 'runtimeFailures')
    let value: unknown = messages
    for (const part of parts) value = (value as Record<string, unknown>)[part]
    assert.equal(typeof value, 'string', key)
    return (value as string).replace(/\{(\w+)\}/g, (_, name: string) => String(values[name]))
  }
}
const t = translate(runtimeFailuresZh)
test('duration failures show minutes and counts while retaining stable classification', () => {
  const text = describeRunFailure('budget_exhausted', { reason: 'max_seconds', used: 603, limit: 600 }, t)
  assert.match(text, /10.05 分钟/)
  assert.match(text, /10 分钟/)
  assert.match(text, /budget_exhausted/)
  assert.match(describeRunFailure('budget_exhausted', { reason: 'max_errors', used: 4, limit: 4 }, t), /不要求连续失败/)
  assert.match(describeRunFailure('budget_exhausted', { reason: 'max_model_attempts', used: 36, limit: 36 }, t), /包含传输重试/)
})
test('historical generic failures do not guess token exhaustion or cancellation', () => {
  assert.match(describeRunFailure('budget_exhausted', undefined, t), /未保存具体预算项/)
  assert.match(describeRunFailure('interrupted', {}, t), /未保存具体中断来源/)
  assert.match(describeRunFailure('interrupted', { reason: 'worker_shutdown' }, t), /Worker 正在关闭/)
  assert.match(describeRunFailure('interrupted', { reason: 'worker_monitor_failed' }, t), /监测失败/)
  assert.match(describeRunFailure('interrupted', { reason: 'codex_process_exited' }, t), /Codex 子进程/)
  assert.match(describeRunFailure('interrupted', { reason: 'codex_buffer_overflow' }, t), /缓冲上限/)
  assert.match(describeRunFailure('codex_mcp_url_not_configured', undefined, t), /mcp_base_url/)
})
test('unknown reasons, private messages and nonfinite counters never reach the explanation', () => {
  const text = describeRunFailure('budget_exhausted', { reason: 'max_seconds', used: Infinity, limit: 600, message: 'secret-provider-body' }, t)
  assert.match(text, /未保存具体预算项/)
  assert.doesNotMatch(text, /Infinity|secret-provider-body/)
  assert.doesNotMatch(describeRunFailure('sk-private-api-key', { reason: 'secret', message: 'private' }, t), /sk-private|secret|private/)
  assert.equal(isRunFailureDetails({ reason: 'max_errors', used: 4, limit: 4 }), true)
  assert.equal(isRunFailureDetails({ used: NaN }), false)
  assert.equal(isRunFailureDetails(null), false)
})
test('every controlled cause has a localized, complete message in Chinese and English', () => {
  for (const messages of [runtimeFailuresZh, runtimeFailuresEn]) {
    const tr = translate(messages)
    for (const reason of Object.keys(messages.reasons)) {
      const text = describeRunFailure('budget_exhausted', { reason, used: 600, limit: 600 }, tr)
      assert.doesNotMatch(text, /undefined|\{used\}|\{limit\}/)
    }
    for (const code of Object.keys(messages.errors)) assert.ok(describeRunFailure(code, undefined, tr).length > 30)
  }
})

test('Codex configuration and disconnect diagnostics use controlled values', () => {
  assert.match(describeRunFailure('codex_model_protocol_unsupported', {}, t), /OpenAI Responses/)
  const failure = { reason: 'codex_process_exited', phase: 'initialize', exit_code: 1, diagnostic: 'configuration' }
  const text = describeRunFailure('interrupted', failure, t)
  assert.match(text, /初始化握手/)
  assert.match(text, /退出码 1/)
  assert.match(text, /模型协议/)
  assert.match(describeRunFailure('interrupted', { ...failure, exit_code: -9 }, t), /退出码 -9/)
  assert.doesNotMatch(describeRunFailure('interrupted', {
    ...failure, phase: 'private', diagnostic: 'secret', exit_code: 2 ** 32,
  }, t), /private|secret|退出码/)
  assert.equal(isRunFailureDetails(failure), true)
  assert.equal(isRunFailureDetails({ ...failure, exit_code: 'secret' }), false)
})
