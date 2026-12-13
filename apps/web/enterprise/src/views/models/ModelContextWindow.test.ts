import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture } from '@nexus-web/core/test-utils/vueFixture'
import type { ModelCard } from './modelTypes'

function editor(t: Parameters<typeof fixture>[0], editing?: ModelCard) {
  const writes: unknown[][] = [], checks: unknown[][] = []
  const api = {
    enterpriseModelProtocol: (value: unknown) => value || 'openai_chat_completions',
    createEnterpriseModelWithProvider: async (...args: unknown[]) => { writes.push(args) },
    saveEnterpriseModel: async (...args: unknown[]) => { writes.push(args) },
    testEnterpriseModelDraft: async (...args: unknown[]) => { checks.push(args); return { ok: true, message: 'ok' } },
    discoverEnterpriseModels: async () => ({ ok: true, models: [] }),
  }
  const f = fixture(t)
  const result = f.component(new URL('./ModelEditorDialog.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@nexus-web/core/api/enterprise-models': api,
    '@nexus-web/core/directives/numberInputLabel': { vNumberInputLabel: {} },
    './providerConfig': { providerPresets: [], isApiAddress: (value: string) => value.startsWith('https://') },
    './modelTypes': { modelTypes: ['chat', 'embedding', 'rerank', 'vision', 'speech'], modelTypeIcons: {} },
  }, { tenant: 'space-a', initialType: 'chat', editing })
  return { ...result, writes, checks }
}

function card(type: 'chat' | 'embedding' = 'chat'): ModelCard {
  const model = { id: 'm', name: 'model', display_name: 'Model', model_type: type,
    options: { protocol: 'openai_chat_completions', context_window_k: 10, max_concurrency: 2 } }
  return { model, provider: { id: 'p', name: 'Custom', base_url: 'https://models.example/v1', scope: 'tenant',
    key_configured: true, key_mask: 'configured', models: [model] } }
}

test('new enterprise chat defaults to 200K and saves/tests the administrator’s 10K input', async t => {
  const { vm, writes, checks } = editor(t)
  assert.equal(vm.form.contextWindowK, 200)
  vm.form.name = 'chat'; vm.form.baseUrl = 'https://models.example/v1'; vm.form.apiKey = 'test-key'
  vm.form.contextWindowK = 10
  await vm.testConnection(); await vm.save()
  assert.equal((checks[0]![2] as { options: Record<string, unknown> }).options.context_window_k, 10)
  assert.equal((writes[0]![2] as { options: Record<string, unknown> }).options.context_window_k, 10)
})

test('editing preserves the saved window and submits an updated window without a replacement key', async t => {
  const { vm, writes } = editor(t, card())
  assert.equal(vm.form.contextWindowK, 10)
  await vm.save()
  assert.equal((writes[0]![3] as { options: Record<string, unknown> }).options.context_window_k, 10)
  vm.form.contextWindowK = 128
  await vm.save()
  assert.equal((writes[1]![3] as { options: Record<string, unknown> }).options.context_window_k, 128)
})

test('invalid context capacities never reach save or connection-test APIs', async t => {
  const { vm, writes, checks } = editor(t, card())
  for (const value of [0, 2001, 1.5, undefined]) {
    vm.form.contextWindowK = value
    await vm.testConnection(); await vm.save()
    assert.equal(vm.error, 'adminModels.contextWindowInvalid')
  }
  assert.equal(writes.length + checks.length, 0)
})

test('embedding models do not submit a chat context window', async t => {
  const { vm, writes } = editor(t, card('embedding'))
  assert.equal(vm.hasContextWindow, false)
  await vm.save()
  assert.equal('context_window_k' in (writes[0]![3] as { options: Record<string, unknown> }).options, false)
})

test('new model type changes omit capacity for embedding and restore it for vision', async t => {
  const { vm, writes } = editor(t)
  vm.form.name = 'model'; vm.form.baseUrl = 'https://models.example/v1'; vm.form.apiKey = 'test-key'
  vm.form.contextWindowK = 10
  vm.selectType('embedding'); await vm.save()
  assert.equal('context_window_k' in (writes[0]![2] as { options: Record<string, unknown> }).options, false)
  vm.selectType('vision'); await vm.save()
  assert.equal((writes[1]![2] as { options: Record<string, unknown> }).options.context_window_k, 10)
})

test('model concurrency is editable and rejects values outside 0..1024', async t => {
  const { vm, writes } = editor(t, card('embedding'))
  assert.equal(vm.form.maxConcurrency, 2)
  vm.form.maxConcurrency = 4
  await vm.save()
  assert.equal((writes[0]![3] as { options: Record<string, unknown> }).options.max_concurrency, 4)
  for (const value of [-1, 1025, 1.5, undefined]) {
    vm.form.maxConcurrency = value
    await vm.save()
    assert.equal(vm.error, 'adminModels.maxConcurrencyInvalid')
  }
  assert.equal(writes.length, 1)
})
