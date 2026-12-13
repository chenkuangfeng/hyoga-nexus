import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '../../test-utils/vueFixture'

const ready = {
  id: 'build-1', state: 'ready', stage: 'done', progress: { events: [
    { at: '2026-12-13T00:00:01Z', stage: 'extract', message: '已处理 1/2 个分段', done: 1, total: 2 },
    { at: '2026-12-13T00:00:02Z', stage: 'done', message: 'GraphRAG 构建完成' },
  ] }, mode: 'microsoft_graphrag',
  entity_count: 2, relation_count: 1, community_count: 1, error: null, attempts: 0,
  created_at: '2026-12-13T00:00:00Z', updated_at: '2026-12-13T00:00:00Z',
}

test('图谱浏览实体页只加载列表，不请求关系概览', async t => {
  let overviewCalls = 0
  const browseResources: string[] = []
  const s = fixture(t).component(new URL('./KnowledgeGraphBrowser.vue', import.meta.url), {
    'tdesign-vue-next': { MessagePlugin: { success() {}, error() {} } },
    '@nexus-web/core/api/nexus-knowledge': {
      fetchGraphStatus: async () => ({
        enabled: true,
        config: { mode: 'microsoft_graphrag', store: 'builtin', model_id: 'm', entity_types: [], relation_types: [],
          instructions: '', cache_type: 'json', language: 'Chinese' },
        ready, latest: null, history: [ready], unindexed_documents: 0,
      }),
      fetchGraphOverview: async () => {
        overviewCalls++
        throw new Error('实体页不应请求关系概览')
      },
      fetchGraphBrowse: async (_tenantId: string, _kbId: string, resource: string) => {
        browseResources.push(resource)
        const items = resource === 'entities'
          ? [{ id: 'e1', name: 'A', type: 'organization', description: 'A', degree: 1 }]
          : [{ id: 'r1', source: 'A', target: 'B', description: '关联', weight: 1 }]
        return { resource, items, total: items.length, offset: 0, limit: 20, build: ready }
      },
      rebuildGraph: async () => ready,
    },
  }, { tenantId: 'tenant', kbId: 'kb', canRebuild: true })

  await flush()
  assert.equal(s.vm.activeTab, 'entities')
  assert.deepEqual(browseResources, ['entities'])
  assert.equal(s.vm.items.length, 1)
  assert.equal(overviewCalls, 0)

  await s.vm.loadStatus(true)
  await flush()
  assert.deepEqual(browseResources, ['entities', 'entities'])
  assert.equal(overviewCalls, 0)

  s.vm.activeTab = 'relations'
  await flush()
  assert.deepEqual(browseResources, ['entities', 'entities', 'relations'])
  assert.equal(overviewCalls, 0)
  s.vm.activeTab = 'build'
  await flush()
  assert.equal(overviewCalls, 0)

  s.vm.onTaskRowClick({ row: ready })
  await flush()
  assert.equal(s.vm.selectedTask.id, 'build-1')
  assert.equal(s.vm.selectedTaskEvents.length, 2)
  assert.equal(s.vm.selectedTaskEvents[0].stage, 'done')
  assert.equal(s.vm.statusCards.find((card: { key: string }) => card.key === 'entities').value, 2)
})
