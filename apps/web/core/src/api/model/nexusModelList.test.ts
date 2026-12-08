import assert from 'node:assert/strict'
import { test } from 'node:test'

import { modelsFromSettings } from './nexusModelList.ts'

test('Nexus models become WeKnora model configs keyed by profile id', () => {
  const rows = modelsFromSettings({
    providers: [{ id: 'p', name: 'OpenAI', base_url: 'https://x/v1', scope: 'personal', key_configured: true, key_mask: '',
      models: [
        { id: 'm1', name: 'text-embedding-3', model_type: 'embedding', options: {} },
        { id: 'm2', name: 'gpt', model_type: 'chat', options: {} },
      ] }],
    defaults: { personal: { embedding: 'm1' } }, can_manage_tenant: false,
  } as never)
  assert.deepEqual(rows.map(row => [row.id, row.type, row.is_default]), [['m1', 'Embedding', true], ['m2', 'KnowledgeQA', false]])
})
