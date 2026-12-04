import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fixture } from '../test-utils/vueFixture'

const contexts = new WeakMap<object, ReturnType<typeof fixture>>()

function setup(t: Parameters<typeof fixture>[0], result: unknown) {
  const calls: unknown[][] = []
  if (!contexts.has(t)) contexts.set(t, fixture(t))
  const api = contexts.get(t)!.evaluate(readFileSync(new URL('./enterprise-models.ts', import.meta.url), 'utf8'), {
    '../utils/request': { post: async (...args: unknown[]) => { calls.push(args); return result } },
  })
  return { api, calls }
}

test('discovery sends the draft without requiring a model name or returning a stored Key', async t => {
  const { api, calls } = setup(t, { ok: true, models: ['model-a'], truncated: false })
  await api.discoverEnterpriseModels('tenant/a', { name: 'Example', base_url: 'https://models.example/v1', scope: 'tenant' },
    'openai_chat_completions', 'saved-provider')
  assert.equal(calls[0]![0], '/api/v1/tenants/tenant%2Fa/admin/model-settings/discover-models')
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0]![1])), {
    base_url: 'https://models.example/v1', protocol: 'openai_chat_completions', provider_id: 'saved-provider',
  })
})

test('discovery forwards only a replacement Key and validates the returned list', async t => {
  const { api, calls } = setup(t, { ok: false, models: [], truncated: false, code: 'model_discovery_unsupported', message: 'Unavailable' })
  const reply = await api.discoverEnterpriseModels('t', { name: 'Example', base_url: 'https://models.example/v1', scope: 'tenant', api_key: 'replacement' }, 'anthropic_messages')
  assert.equal(reply.ok, false)
  assert.equal((calls[0]![1] as { api_key: string }).api_key, 'replacement')
  for (const bad of [{ ok: true, models: 'wrong', truncated: false }, { ok: true, models: [''], truncated: false },
    { ok: true, models: [3], truncated: false }, { ok: true, models: [], truncated: 'false' }]) {
    await assert.rejects(setup(t, bad).api.discoverEnterpriseModels('t', {}, 'openai_chat_completions'), /enterprise_model_response_invalid/)
  }
})
