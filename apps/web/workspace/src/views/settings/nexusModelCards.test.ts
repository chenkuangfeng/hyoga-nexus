import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { ModelSettingsView } from '@nexus-web/core/api/nexus-models'
import {
  chatModelOptions, countByType, defaultChatModelId, filterCards, flattenModelCards, manageableProviders,
  modelOptionsFor, planSave, type ModelEditorForm,
} from './nexusModelCards.ts'

const view: ModelSettingsView = {
  providers: [
    { id: 'p1', name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', scope: 'tenant', key_configured: true, key_mask: '•', models: [
      { id: 'm1', name: 'deepseek-chat', model_type: 'chat', options: { temperature: 0.5 } },
      { id: 'm2', name: 'bge-m3', model_type: 'embedding', options: {} },
    ] },
    { id: 'p2', name: 'Mine', base_url: 'https://example.com/v1', scope: 'personal', key_configured: true, key_mask: '•', models: [
      { id: 'm3', name: 'gpt-x', model_type: 'chat', options: {} },
    ] },
  ],
  defaults: { personal: { chat: 'm3' }, tenant: { chat: 'm1' } },
  can_manage_tenant: false,
}

const form: ModelEditorForm = {
  model_type: 'chat', model_name: 'x', provider_id: '', provider_name: 'New', base_url: 'https://n.example/v1',
  api_key: 'sk', scope: 'personal', protocol: 'openai_chat_completions', context_window_k: 128, max_concurrency: 0,
  reasoning_effort: '',
}

test('cards flatten providers, mark defaults and management rights', () => {
  const cards = flattenModelCards(view)
  assert.equal(cards.length, 3)
  assert.deepEqual(cards.find(c => c.model.id === 'm1')!.defaultScopes, ['tenant'])
  assert.deepEqual(cards.find(c => c.model.id === 'm3')!.defaultScopes, ['personal'])
  assert.equal(cards.find(c => c.model.id === 'm1')!.canManage, false)
  assert.equal(cards.find(c => c.model.id === 'm3')!.canManage, true)
  assert.deepEqual(countByType(cards), { all: 3, chat: 2, embedding: 1, rerank: 0, vision: 0, speech: 0 })
  assert.deepEqual(filterCards(cards, 'chat', 'deep').map(c => c.model.id), ['m1'])
  assert.deepEqual(manageableProviders(view).map(p => p.id), ['p2'])
})

test('agent model options list chat models only; personal default wins', () => {
  assert.deepEqual(chatModelOptions(view).map(o => o.value), ['m1', 'm3'])
  assert.equal(defaultChatModelId(view), 'm3')
  assert.equal(defaultChatModelId({ ...view, defaults: { tenant: { chat: 'm1' } } }), 'm1')
})

test('save plan creates a provider once and reuses it on retry', () => {
  assert.deepEqual(planSave(form, null), { kind: 'create-provider-then-add' })
  assert.deepEqual(planSave(form, null, 'p9'), { kind: 'add', providerId: 'p9' })
  assert.deepEqual(planSave({ ...form, provider_id: 'p2' }, null), { kind: 'add', providerId: 'p2' })
})

test('editing updates the provider only when its fields change', () => {
  const card = flattenModelCards(view).find(c => c.model.id === 'm3')!
  const same = { ...form, provider_name: 'Mine', base_url: 'https://example.com/v1', api_key: '' }
  assert.deepEqual(planSave(same, card), { kind: 'edit', providerId: 'p2', profileId: 'm3', updateProvider: false })
  assert.equal((planSave({ ...same, api_key: 'new' }, card) as { updateProvider: boolean }).updateProvider, true)
})

test('non-chat models send a configured concurrency cap; chat keeps known options', () => {
  assert.deepEqual(modelOptionsFor({ ...form, model_type: 'embedding' }, { temperature: 1 }), {})
  assert.deepEqual(modelOptionsFor({ ...form, model_type: 'embedding', max_concurrency: 3 }, {}), { max_concurrency: 3 })
  assert.deepEqual(modelOptionsFor(form, { temperature: 0.5, base_url: 'x' }), { temperature: 0.5, protocol: 'openai_chat_completions', context_window_k: 128 })
})

test('clearing a saved concurrency cap persists zero', () => {
  assert.deepEqual(modelOptionsFor(form, { max_concurrency: 3 }), {
    protocol: 'openai_chat_completions', context_window_k: 128, max_concurrency: 0,
  })
})

test('chat model context window is persisted as K tokens', () => {
  assert.equal(modelOptionsFor({ ...form, context_window_k: 256 }).context_window_k, 256)
})

test('reasoning effort is written when selected and omitted when following provider default', () => {
  const selected = modelOptionsFor({ ...form, reasoning_effort: 'none' }, { reasoning_effort: 'high' })
  assert.equal(selected.reasoning_effort, 'none')
  const cleared = modelOptionsFor({ ...form, reasoning_effort: '' }, { reasoning_effort: 'high' })
  assert.equal('reasoning_effort' in cleared, false)
})
