import * as runtimeUnits from '@nexus-web/core/utils/runtimeBudgetUnits'
import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'
import { invalidRuntimeFields } from './runtimeSettingsValidation'
import type { RuntimeSettings } from '@nexus-web/core/api/runtime-settings'
function policy(): RuntimeSettings {
  return { version: 1, defaults: { budgets: { max_rounds: 12, max_seconds: 120, max_model_attempts: 0, max_tokens: 0 },
    behavior: { model_retries: 2, compact_high_ratio: 1, compact_low_ratio: 0.6, tool_preview_chars: 500,
      tool_output_inline_limit: 2000, tool_repeat_warn_at: 3, tool_repeat_stop_at: 8, tool_turn_budget_chars: 20000 } }, hard_limits: {},
    fields: { budgets: [{ name: 'max_seconds', min: 1, max: 86400, integer: false },
      { name: 'max_model_attempts', min: 0, max: 100000, integer: true }, { name: 'max_tokens', min: 0, max: 10000000, integer: true }], behavior: [] } }
}
test('字段校验覆盖自动请求数、无限 Token 和跨字段关系', () => {
  const settings = policy()
  settings.hard_limits = { max_model_attempts: 20, max_tokens: 100000 }
  assert.deepEqual([...invalidRuntimeFields(settings)], ['cap.max_model_attempts'])
  settings.hard_limits.max_model_attempts = 40
  assert.equal(invalidRuntimeFields(settings).size, 0)
  settings.defaults.behavior.compact_low_ratio = 1
  assert.equal(invalidRuntimeFields(settings).has('behavior.compact_low_ratio'), true)
})
test('平台管理员加载并保存，冲突时保留编辑内容且显示重新加载提示', async t => {
  const f = fixture(t), writes: RuntimeSettings[] = [], messages: string[] = []
  let fail = false
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), {
    '@nexus-web/core/utils/runtimeBudgetUnits': runtimeUnits,
    '@nexus-web/core/directives/numberInputLabel': { vNumberInputLabel: {} },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@nexus-web/core/stores/auth': { useAuthStore: () => ({ user: { is_platform_admin: true } }) },
    '@nexus-web/core/api/runtime-settings': {
      getRuntimeSettings: async () => policy(),
      saveRuntimeSettings: async (input: RuntimeSettings) => { writes.push(input); if (fail) throw { $httpStatus: 409 }; return { ...input, version: 2 } },
    },
    'tdesign-vue-next': { MessagePlugin: { success: (message: string) => messages.push(message) } },
    './runtimeSettingsValidation': { invalidRuntimeFields },
  })
  await flush()
  assert.equal(vm.runtimeDisplayValue('max_seconds', vm.settings.defaults.budgets.max_seconds), 2)
  vm.setDefault('budgets', 'max_seconds', 10)
  vm.setCap('max_seconds', 15)
  await vm.save()
  assert.equal(writes[0]?.defaults.budgets.max_seconds, 600)
  assert.equal(writes[0]?.hard_limits.max_seconds, 900)
  assert.equal(vm.settings.version, 2)
  assert.equal(messages.length, 1)
  fail = true
  vm.settings.defaults.budgets.max_seconds = 900
  await vm.save()
  assert.equal(vm.failure, 'runtimeSettings.conflict')
  assert.equal(vm.settings.defaults.budgets.max_seconds, 900)
})
test('非平台管理员不请求全局配置', async t => {
  const f = fixture(t)
  let reads = 0
  f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), {
    '@nexus-web/core/utils/runtimeBudgetUnits': runtimeUnits,
    '@nexus-web/core/directives/numberInputLabel': { vNumberInputLabel: {} },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@nexus-web/core/stores/auth': { useAuthStore: () => ({ user: { is_platform_admin: false } }) },
    '@nexus-web/core/api/runtime-settings': { getRuntimeSettings: async () => { reads++; return policy() }, saveRuntimeSettings: async () => policy() },
    'tdesign-vue-next': { MessagePlugin: { success() {} } }, './runtimeSettingsValidation': { invalidRuntimeFields },
  })
  await flush()
  assert.equal(reads, 0)
})
