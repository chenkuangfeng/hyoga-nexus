import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import * as vue from 'vue'
import * as stall from '../../utils/knowledgeProcessingStall.ts'
import * as folders from '@nexus-web/core/components/knowledge/documents/folderTree'
import { useDocumentViewMode } from '@nexus-web/core/components/knowledge/documents/useDocumentViewMode'
import { change, fixture, flush } from '@nexus-web/core/test-utils/vueFixture'

async function setup(t: TestContext, options: { props?: Record<string, unknown>; kbInfo?: Record<string, unknown> } = {}) {
  const f = fixture(t)
  const route = vue.reactive({ params: { kbId: 'kb' }, query: {} })
  const kbInfo = vue.reactive({ id: 'kb', type: 'document', ...options.kbInfo })
  const router = { replace: t.mock.fn(), push: t.mock.fn() }
  const hook = {
    cardList: vue.ref([{ id: 'doc', parse_status: 'completed' }]), total: vue.ref(1), moreIndex: vue.ref(-1),
    details: vue.reactive({ id: 'doc' }), getKnowled: t.mock.fn(async () => {}),
    getCardDetails: t.mock.fn(), getfDetails() {}, onVisibleChange() {},
  }
  const listKnowledgeFolders = t.mock.fn(async (_id: string) => ({ data: { folders: [] } }))
  const batchQueryKnowledge = t.mock.fn(async (query: string) => {
    const ids = new URLSearchParams(query).getAll('ids')
    return { success: true, data: hook.cardList.value.filter(card => ids.includes(card.id)).map(card => ({ ...card })) }
  })
  const fetchKnowledgeBaseById = t.mock.fn(async (_id: string, _force: boolean) => ({ ...kbInfo }))
  let settle: () => void = () => {}
  const waitForKnowledgeDeletion = t.mock.fn((_ids: string[]) => new Promise<string>((resolve) => {
    settle = () => resolve('completed')
  }))
  const page = f.component(new URL('./KnowledgeBase.vue', import.meta.url), {
    'vue-router': { useRoute: () => route, useRouter: () => router },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    'tdesign-vue-next': { MessagePlugin: { success() {}, error() {}, info() {}, warning() {} } },
    '@nexus-web/core/hooks/useKnowledgeBase': () => hook,
    '@nexus-web/core/stores/ui': { useUIStore: () => ({ clearSelectedTagIds() {} }) },
    '@nexus-web/core/stores/organization': { useOrganizationStore: () => ({ sharedKnowledgeBases: [], getKBPermission: () => 'owner' }) },
    '@nexus-web/core/stores/auth': { useAuthStore: () => ({ hasRole: () => true }) },
    '@nexus-web/core/stores/chatResources': { useChatResourcesStore: () => ({
      fetchKnowledgeBaseById, rawKnowledgeBases: [], async ensureKnowledgeBases() {},
    }) },
    '@nexus-web/core/stores/editorResources': { useEditorResourcesStore: () => ({ parserEngines: [], async ensureParserEngines() {} }) },
    '@nexus-web/core/stores/uploadConfirm': { useUploadConfirmStore: () => ({}) },
    '@nexus-web/core/stores/uploadTasks': { useUploadTasksStore: () => ({}) },
    '@nexus-web/core/hooks/useMarqueeSelect': { useMarqueeSelect: () => ({}) },

    '@nexus-web/core/utils/kbPermission': {}, '@nexus-web/core/utils/knowledgeDeletion': { waitForKnowledgeDeletion }, '@nexus-web/core/utils/knowledgeTrace': {},
    '@nexus-web/core/components/knowledge/documents/folderTree': folders,
    '@nexus-web/core/components/knowledge/documents/useDocumentViewMode': { useDocumentViewMode },
    '@nexus-web/core/utils/knowledgeProcessingStall': stall, '@nexus-web/core/api/wiki/index': {}, '@nexus-web/core/api/knowledge-base/index': {},
    '@nexus-web/core/api/knowledge-base/index': {
      listKnowledgeFolders, listKnowledgeTags: async () => ({ data: { data: [], total: 0 } }),
      batchReparseKnowledge: async () => ({ success: true }),
      batchQueryKnowledge,
    },
  }, options.props)
  await flush()
  page.vm.isCardDetails = true
  hook.getKnowled.mock.resetCalls()
  listKnowledgeFolders.mock.resetCalls()
  fetchKnowledgeBaseById.mock.resetCalls()
  return {
    ...f, ...page, route, router, kbInfo, hook, listKnowledgeFolders, fetchKnowledgeBaseById, waitForKnowledgeDeletion, batchQueryKnowledge,
    settleDeletion: () => settle(),
  }
}

test('refreshes files and folders for the open KB and ignores unrelated areas and KBs', async t => {
  const f = await setup(t)
  f.emit(change('knowledge.create_manual', { knowledge_base_id: ['other'] }))
  f.emit(change('agent.create'))
  t.mock.timers.tick(300)
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
  f.emit(change('knowledge.create_manual', { knowledge_base_id: ['kb'] }))
  f.emit(change('knowledge.rename_folder', { knowledge_base_id: ['kb'] }))
  t.mock.timers.tick(300)
  await flush()
  assert.equal(f.hook.getKnowled.mock.callCount(), 1)
  assert.equal(f.listKnowledgeFolders.mock.callCount(), 1)
  assert.equal(f.listKnowledgeFolders.mock.calls[0].arguments[0], 'kb')
  assert.equal(f.hook.getCardDetails.mock.callCount(), 0)
})

test('reloads KB metadata with force without adding file requests beyond the existing loader', async t => {
  const f = await setup(t)
  await f.vm.loadKnowledgeBaseInfo('kb', true)
  await flush()
  const fileRequests = f.hook.getKnowled.mock.callCount()
  f.hook.getKnowled.mock.resetCalls()
  f.fetchKnowledgeBaseById.mock.resetCalls()
  f.emit(change('knowledge_base.generate_profile', { knowledge_base_id: ['kb'] }))
  t.mock.timers.tick(300)
  await flush()
  assert.deepEqual(Array.from(f.fetchKnowledgeBaseById.mock.calls[0].arguments), ['kb', true])
  assert.equal(f.fetchKnowledgeBaseById.mock.callCount(), 1)
  assert.equal(f.hook.getKnowled.mock.callCount(), fileRequests)
})

for (const operation of ['knowledge.update', 'knowledge.reparse', 'knowledge.cancel_parse', 'chunk.update', 'chunk.revert']) {
  test(`refreshes the open document on ${operation}`, async t => {
    const f = await setup(t)
    f.emit(change(operation, { knowledge_id: ['doc'] }))
    t.mock.timers.tick(300)
    await flush()
    assert.equal(f.hook.getCardDetails.mock.callCount(), 1)
    assert.deepEqual(structuredClone(f.hook.getCardDetails.mock.calls[0].arguments[0]), { id: 'doc' })
    assert.equal(f.hook.getKnowled.mock.callCount(), 1)
    assert.equal(f.vm.isCardDetails, true)
  })
}

test('ignores chunk changes in another document outside this knowledge base', async t => {
  const f = await setup(t)
  f.emit(change('chunk.update', { knowledge_id: ['other-doc'] }))
  t.mock.timers.tick(300)
  assert.equal(f.hook.getCardDetails.mock.callCount(), 0)
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('closes a deleted drawer even when the same burst includes an update', async t => {
  const f = await setup(t)
  f.emit(change('knowledge.update', { knowledge_id: ['doc'] }))
  f.emit(change('knowledge.batch_delete', { knowledge_base_id: ['kb'], knowledge_id: ['doc'] }))
  t.mock.timers.tick(300)
  assert.equal(f.vm.isCardDetails, false)
  assert.equal(f.hook.getCardDetails.mock.callCount(), 0)
})

test('refreshes ID-only changes outside the loaded page without refreshing an unrelated drawer', async t => {
  const f = await setup(t)
  f.emit(change('knowledge.delete', { knowledge_id: ['unloaded-doc'] }))
  t.mock.timers.tick(300)
  assert.equal(f.hook.getKnowled.mock.callCount(), 1)
  assert.equal(f.hook.getCardDetails.mock.callCount(), 0)
  assert.equal(f.vm.isCardDetails, true)
})

test('reloads the list again once a delete the assistant started has finished', async t => {
  const f = await setup(t)
  f.emit(change('knowledge.delete', { knowledge_id: ['doc'] }))
  t.mock.timers.tick(300)
  await flush()
  assert.equal(f.vm.isCardDetails, false)
  assert.equal(f.hook.getKnowled.mock.callCount(), 1)
  assert.deepEqual(Array.from(f.waitForKnowledgeDeletion.mock.calls[0].arguments[0] as string[]), ['doc'])
  f.settleDeletion()
  await flush()
  assert.equal(f.hook.getKnowled.mock.callCount(), 2)
})

test('uses the current route when a queued change fires', async t => {
  const f = await setup(t)
  f.emit(change('knowledge.create_manual', { knowledge_base_id: ['kb'] }))
  f.route.params.kbId = 'other'
  await flush()
  f.hook.getKnowled.mock.resetCalls()
  f.vm.isCardDetails = false
  t.mock.timers.tick(300)
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('batch reparse preserves loaded pages and updates statuses without reloading the list', async t => {
  const f = await setup(t)
  f.hook.cardList.value = Array.from({ length: 70 }, (_, i) => ({ id: `doc-${i}`, parse_status: 'completed' }))
  await flush()
  const cards = f.hook.cardList.value
  f.vm.selectedIds = new Set(['doc-69'])
  await f.vm.confirmBatchReparse()
  await flush()
  assert.equal(cards[69].parse_status, 'pending')
  t.mock.timers.tick(1500)
  await flush()
  assert.equal(f.vm.pendingReparseAck.has('doc-69'), false)
  assert.equal(f.batchQueryKnowledge.mock.calls[0].arguments[0], 'ids=doc-69&')
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
  assert.equal(f.hook.cardList.value, cards)
  assert.equal(cards.length, 70)
  assert.equal(f.vm.docListLoading, false)
})

test('an older batch acknowledgement timeout does not clear a newer batch', async t => {
  const f = await setup(t)
  f.vm.pendingReparseAck = new Set(['older'])
  const older = f.vm.awaitBatchReparseReflection(['older'])
  for (let i = 0; i < 29; i++) {
    await flush()
    t.mock.timers.tick(400)
  }
  f.vm.pendingReparseAck.add('newer')
  await flush()
  t.mock.timers.tick(400)
  await older
  assert.equal(f.vm.pendingReparseAck.has('older'), false)
  assert.equal(f.vm.pendingReparseAck.has('newer'), true)
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('batch acknowledgement waits stop once their own IDs are acknowledged', async t => {
  const f = await setup(t)
  f.vm.pendingReparseAck = new Set(['older', 'newer'])
  let finished = false
  const older = f.vm.awaitBatchReparseReflection(['older']).then(() => { finished = true })
  await flush()
  f.vm.pendingReparseAck.delete('older')
  t.mock.timers.tick(400)
  await flush()
  assert.equal(finished, true)
  await older
  assert.equal(f.vm.pendingReparseAck.has('newer'), true)
})

test('accepts a rebuild completed between polls after the bounded acknowledgement window', async t => {
  const f = await setup(t)
  f.hook.cardList.value = [{ id: 'doc', parse_status: 'completed' }]
  f.batchQueryKnowledge.mock.mockImplementation(async () => ({
    success: true, data: [{ id: 'doc', parse_status: 'completed' }],
  }))
  f.vm.selectedIds = new Set(['doc'])
  await f.vm.confirmBatchReparse()
  await flush()
  for (let i = 0; i < 29; i++) {
    t.mock.timers.tick(400)
    await flush()
  }
  assert.equal(f.hook.cardList.value[0].parse_status, 'pending')
  t.mock.timers.tick(400)
  await flush()
  assert.equal(f.vm.pendingReparseAck.has('doc'), false)
  t.mock.timers.tick(1500)
  await flush()
  assert.equal(f.hook.cardList.value[0].parse_status, 'completed')
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('a pending rebuild does not reload another folder or KB after navigation or unmount', async t => {
  const f = await setup(t)
  f.hook.cardList.value = [{ id: 'doc', parse_status: 'completed' }]
  f.vm.selectedIds = new Set(['doc'])
  await f.vm.confirmBatchReparse()
  await flush()
  f.vm.selectedFolderPath = '/other-folder'
  await flush()
  f.route.params.kbId = 'other'
  await flush()
  f.hook.getKnowled.mock.resetCalls()
  for (let i = 0; i < 5; i++) {
    t.mock.timers.tick(400)
    await flush()
  }
  f.close()
  for (let i = 0; i < 30; i++) {
    t.mock.timers.tick(400)
    await flush()
  }
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('server KB permissions and enterprise scope control actions and navigation', async t => {
  const f = await setup(t, {
    props: { scope: 'enterprise' },
    kbInfo: { can_edit: false, can_manage: false },
  })
  assert.equal(f.vm.canEdit, false)
  assert.equal(f.vm.canManage, false)

  f.vm.handleNavigateToKbList()
  f.vm.handleNavigateToCurrentKB()
  f.vm.handleKnowledgeDropdownSelect({ value: 'other' })
  assert.deepEqual(f.router.push.mock.calls.map(call => call.arguments[0]), [
    '/knowledge',
    '/knowledge/kb/content',
    '/knowledge/other/content',
  ])

  f.kbInfo.can_edit = true
  f.kbInfo.can_manage = true
  await f.vm.loadKnowledgeBaseInfo('kb', true)
  await flush()
  assert.equal(f.vm.canEdit, true)
  assert.equal(f.vm.canManage, true)
})

test('query-only browsing changes do not reload the knowledge base or its documents', async t => {
  const f = await setup(t)
  f.route.query.tab = 'wiki'
  f.route.query.wiki_view = 'graph'
  await flush()
  assert.equal(f.fetchKnowledgeBaseById.mock.callCount(), 0)
  assert.equal(f.hook.getKnowled.mock.callCount(), 0)
})

test('Wiki uses top-level Wiki and graph tabs, and opens the page graph directly', async t => {
  const f = await setup(t, { kbInfo: { indexing_strategy: { wiki_enabled: true, graph_enabled: false } } })
  assert.deepEqual(JSON.parse(JSON.stringify(f.vm.kbViewTabs)).map((tab: { key: string }) => tab.key),
    ['documents', 'wiki', 'graph', 'gallery'])

  f.route.query.tab = 'graph'
  await flush()
  assert.equal(f.vm.shownKbTab, 'graph')
  assert.equal(f.vm.wikiDisplayView, 'graph')
  assert.equal(f.fetchKnowledgeBaseById.mock.callCount(), 0)
})

test('old Wiki in-page graph links redirect to the Wiki-only top-level graph tab', async t => {
  const f = await setup(t, { kbInfo: { indexing_strategy: { wiki_enabled: true, graph_enabled: false } } })
  f.route.query.tab = 'wiki'
  f.route.query.wiki_view = 'graph'
  await flush()
  assert.deepEqual(JSON.parse(JSON.stringify(f.router.replace.mock.calls.at(-1)?.arguments[0].query)),
    { tab: 'graph' })
})

test('GraphRAG uses top-level entity and graph tabs and maps legacy entity-graph links', async t => {
  const f = await setup(t, { kbInfo: { indexing_strategy: { wiki_enabled: false, graph_enabled: true } } })
  assert.deepEqual(JSON.parse(JSON.stringify(f.vm.kbViewTabs)).map((tab: { key: string }) => tab.key),
    ['documents', 'entities', 'graph', 'gallery'])

  f.route.query.tab = 'entity-graph'
  await flush()
  assert.equal(f.vm.shownKbTab, 'entities')
  assert.deepEqual(JSON.parse(JSON.stringify(f.router.replace.mock.calls.at(-1)?.arguments[0].query)),
    { tab: 'entities' })
})

test('a library with Wiki and graph keeps all three content entries', async t => {
  const f = await setup(t, { kbInfo: { indexing_strategy: { wiki_enabled: true, graph_enabled: true } } })
  assert.deepEqual(JSON.parse(JSON.stringify(f.vm.kbViewTabs)).map((tab: { key: string }) => tab.key),
    ['documents', 'wiki', 'entities', 'graph', 'gallery'])

  f.route.query.tab = 'wiki'
  f.route.query.wiki_view = 'graph'
  await flush()
  assert.equal(f.vm.shownKbTab, 'wiki')
  assert.equal(f.vm.wikiSubview, 'graph')
  assert.equal(f.vm.showWikiViewSwitch, true)
  assert.equal(f.fetchKnowledgeBaseById.mock.callCount(), 0)
})
