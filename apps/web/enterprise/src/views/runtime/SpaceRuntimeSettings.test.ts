import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive } from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'
import * as units from '@nexus-web/core/utils/runtimeBudgetUnits'
import type { RuntimeDefaults, SpaceRuntimeSettings } from '@nexus-web/core/api/runtime-settings'
import { invalidRuntimeFields } from './runtimeSettingsValidation'

function policy(timeout = 30): SpaceRuntimeSettings {
  const defaults = { budgets: { max_seconds: 600, max_rounds: 12, max_model_attempts: 0 },
    behavior: { summary_timeout_seconds: timeout, compact_high_ratio: .5, compact_low_ratio: .2, model_retries: 2 } }
  return { version: 0, global_version: 1, defaults, inherited_defaults: structuredClone(defaults),
    overrides: { budgets: {}, behavior: {} }, hard_limits: { max_seconds: 900 },
    fields: { budgets: [{ name: 'max_seconds', min: 1, max: 86400, integer: false }],
      behavior: [{ name: 'summary_timeout_seconds', min: 1, max: 3600, integer: true }] } }
}
function deps(auth: object, api: object) {
  return { '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    '@nexus-web/core/api/runtime-settings': {
      getRuntimeSettings: () => assert.fail('space panel must not read platform API'),
      saveRuntimeSettings: () => assert.fail('space panel must not write platform API'), ...api },
    '@nexus-web/core/utils/runtimeBudgetUnits': units,
    '@nexus-web/core/directives/numberInputLabel': { vNumberInputLabel: {} },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    'tdesign-vue-next': { MessagePlugin: { success() {} } }, './runtimeSettingsValidation': { invalidRuntimeFields } }
}

test('space admin edits sparse overrides, keeps global ceilings read-only and resets inheritance', async t => {
  const f = fixture(t)
  const auth = reactive({ user: { is_platform_admin: false }, currentTenantRole: 'admin', effectiveTenantId: 'a' })
  const writes: Array<{ id: string; overrides: RuntimeDefaults; version: number }> = []
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), deps(auth, {
    getSpaceRuntimeSettings: async (id: string) => { assert.equal(id, 'a'); return policy() },
    saveSpaceRuntimeSettings: async (id: string, overrides: RuntimeDefaults, version: number) => {
      writes.push({ id, overrides, version }); return { ...policy(), version: 1, overrides }
    },
  }), { scope: 'space' })
  await flush()
  assert.equal(vm.allowed, true)
  assert.equal(vm.isOverridden('behavior', 'summary_timeout_seconds'), false)
  vm.setOverride('behavior', 'summary_timeout_seconds', true)
  vm.setDefault('behavior', 'summary_timeout_seconds', 45)
  await vm.save()
  assert.deepEqual(JSON.parse(JSON.stringify(writes)), [{ id: 'a', overrides: { budgets: {}, behavior: { summary_timeout_seconds: 45 } }, version: 0 }])
  assert.deepEqual({ ...vm.settings.hard_limits }, { max_seconds: 900 })
  vm.resetOverrides()
  assert.equal(vm.settings.defaults.behavior.summary_timeout_seconds, 30)
  await vm.save()
  assert.deepEqual(JSON.parse(JSON.stringify(writes[1]?.overrides)), { budgets: {}, behavior: {} })
})

test('late space load and save cannot overwrite the selected space', async t => {
  const f = fixture(t)
  const auth = reactive({ user: { is_platform_admin: false }, currentTenantRole: 'owner', effectiveTenantId: 'a' })
  let finishA!: (value: SpaceRuntimeSettings) => void
  let finishSave!: (value: SpaceRuntimeSettings) => void
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), deps(auth, {
    getSpaceRuntimeSettings: (id: string) => id === 'a' ? new Promise(resolve => { finishA = resolve }) : Promise.resolve(policy(60)),
    saveSpaceRuntimeSettings: () => new Promise(resolve => { finishSave = resolve }),
  }), { scope: 'space' })
  auth.effectiveTenantId = 'b'
  await flush()
  assert.equal(vm.settings.defaults.behavior.summary_timeout_seconds, 60)
  finishA(policy(10)); await flush()
  assert.equal(vm.settings.defaults.behavior.summary_timeout_seconds, 60)
  vm.setOverride('behavior', 'summary_timeout_seconds', true)
  const pending = vm.save()
  auth.effectiveTenantId = 'c'; await flush()
  finishSave({ ...policy(10), version: 2 }); await pending
  assert.equal(vm.settings.defaults.behavior.summary_timeout_seconds, 60)
  assert.equal(vm.settings.version, 0)
})

test('ordinary member never calls space settings APIs', async t => {
  const f = fixture(t)
  const { vm } = f.component(new URL('./RuntimeSettingsPage.vue', import.meta.url), deps({
    user: { is_platform_admin: false }, currentTenantRole: 'viewer', effectiveTenantId: 'a',
  }, { getSpaceRuntimeSettings: () => assert.fail('viewer must not fetch settings') }), { scope: 'space' })
  await flush()
  assert.equal(vm.allowed, false)
})
