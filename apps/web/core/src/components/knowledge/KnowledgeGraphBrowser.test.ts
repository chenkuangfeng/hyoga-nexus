import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '../../test-utils/vueFixture'

const ready = {
  id: 'build-1', state: 'ready', stage: 'done', progress: {}, mode: 'microsoft_graphrag',
  entity_count: 2, relation_count: 1, community_count: 1, error: null, attempts: 0,
  created_at: '2026-12-13T00:00:00Z', updated_at: '2026-12-13T00:00:00Z',
}

test('图谱浏览只在实体页加载概览，并显示概览失败状态', async t => {
  let overviewCalls = 0
  let failOverview = false
  const s = fixture(t).component(new URL('./KnowledgeGraphBrowser.vue', import.meta.url), {
    'tdesign-vue-next': { MessagePlugin: { success() {}, error() {} } },
    './KnowledgeGraphCanvas.vue': { default: {} },
    '@nexus-web/core/api/nexus-knowledge': {
      fetchGraphStatus: async () => ({
        enabled: true,
        config: { mode: 'microsoft_graphrag', store: 'builtin', model_id: 'm', entity_types: [], relation_types: [],
          instructions: '', cache_type: 'json', language: 'Chinese' },
        ready, latest: null, history: [ready], unindexed_documents: 0,
      }),
      fetchGraphOverview: async () => {
        overviewCalls++
        if (failOverview) throw new Error('offline')
        return {
          nodes: [{ id: 'e1', name: 'A', type: 'organization', description: 'A', degree: 1 }],
          edges: [], communities: [], truncated: false, build: ready,
        }
      },
      fetchGraphBrowse: async () => ({ resource: 'entities', items: [], total: 0, offset: 0, limit: 20, build: ready }),
      rebuildGraph: async () => ready,
    },
  }, { tenantId: 'tenant', kbId: 'kb', canRebuild: true })

  await flush()
  assert.equal(s.vm.activeTab, 'entities')
  assert.equal(overviewCalls, 1)

  s.vm.activeTab = 'relations'
  await flush()
  assert.equal(overviewCalls, 1)

  failOverview = true
  await s.vm.loadOverview()
  assert.match(s.vm.overviewError, /加载失败/)
})
