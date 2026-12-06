import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive } from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'
import * as units from '@nexus-web/core/utils/runtimeBudgetUnits'
import type { SpaceRuntimeSettings } from '@nexus-web/core/api/runtime-settings'
import { invalidRuntimeFields } from './runtimeSettingsValidation'

function policy(): SpaceRuntimeSettings {
  return { version: 1, defaults: { budgets: { max_seconds: 600, max_rounds: 12, max_tokens: 0, max_output_tokens: 2048,
    model_timeout_seconds: 60, compaction_threshold_percent: 80 }, behavior: { model_retries: 2 } },
    fields: { budgets: [{ name: 'max_seconds', min: 1, max: 86400, integer: false },
      { name: 'compaction_threshold_percent', min: 1, max: 100, integer: true }],
      behavior: [{ name: 'model_retries', min: 0, max: 5, integer: true }] } }
}
function deps(auth: object, api: object) {
  return { '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    '@nexus-web/core/api/runtime-settings': api,
    '@nexus-web/core/utils/runtimeBudgetUnits': units,
    '@nexus-web/core/directives/numberInputLabel': { vNumberInputLabel: {} },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    'tdesign-vue-next': { MessagePlugin: { success() {} } }, './runtimeSettingsValidation': { invalidRuntimeFields } }
}

test('space admin saves a complete document with CAS', async t => {
  const f = fixture(t), auth = reactive({ currentTenantRole: 'admin', effectiveTenantId: 'a' })
  const writes: unknown[] = []
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), deps(auth, {
    getSpaceRuntimeSettings: async () => policy(),
    saveSpaceRuntimeSettings: async (id: string, defaults: unknown, version: number) => {
      writes.push({ id, defaults, version }); return { ...policy(), version: 2 }
    },
  }))
  await flush()
  vm.setDefault('behavior', 'model_retries', 4)
  vm.setDefault('budgets', 'compaction_threshold_percent', 70)
  await vm.save()
  const expected = policy().defaults; expected.behavior.model_retries = 4
  expected.budgets.compaction_threshold_percent = 70
  assert.deepEqual(JSON.parse(JSON.stringify(writes)), [{ id: 'a', defaults: expected, version: 1 }])
  assert.equal(vm.settings.version, 2)
})

test('losing space permission clears data and stale requests cannot repopulate it', async t => {
  const f = fixture(t), auth = reactive({ currentTenantRole: 'admin', effectiveTenantId: 'a' })
  let resolve!: (value: SpaceRuntimeSettings) => void
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), deps(auth, {
    getSpaceRuntimeSettings: () => new Promise<SpaceRuntimeSettings>(r => { resolve = r }),
  }))
  await flush()
  auth.currentTenantRole = 'viewer'
  resolve(policy()); await flush()
  assert.equal(vm.allowed, false); assert.equal(vm.settings, null)
})

test('validation rejects fractional retries and out-of-range compaction percentages', () => {
  const value = policy(); value.defaults.behavior.model_retries = 1.5
  value.defaults.budgets.compaction_threshold_percent = 101
  assert.deepEqual([...invalidRuntimeFields(value)], ['budgets.compaction_threshold_percent', 'behavior.model_retries'])
})
