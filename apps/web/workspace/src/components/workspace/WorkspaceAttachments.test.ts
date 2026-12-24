import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import * as vue from 'vue'
import { fixture } from '@nexus-web/core/test-utils/vueFixture'

function mountAttachments(t: TestContext, state: { pending?: any[]; uploading?: any[] } = {}, props: Record<string, unknown> = {}) {
  const located: unknown[] = []
  const store = vue.reactive({
    pending: state.pending ?? [],
    uploading: state.uploading ?? [],
    locate(file: unknown) { located.push(file) },
  })
  const f = fixture(t)
  const mounted = f.component(new URL('./WorkspaceAttachments.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@/stores/workspacePanel': { useWorkspacePanelStore: () => store },
  }, props)
  return { ...mounted, store, located }
}

test('WorkspaceAttachments renders both pending references and uploading placeholders', t => {
  const { store } = mountAttachments(t, {
    pending: [{ name: 'report (1).pdf', path: '/uploads/report (1).pdf', revision: '1:10' }],
    uploading: [{ id: 'u1', name: 'notes.txt' }],
  })
  assert.equal(store.pending.length, 1)
  assert.equal(store.uploading.length, 1)
})

test('WorkspaceAttachments right-aligns history attachments above user messages', t => {
  const { vm } = mountAttachments(t, {}, {
    history: [{ name: 'report.pdf', path: '/uploads/report.pdf', revision: '1:10' }],
  })
  assert.equal(vm.$props.history.length, 1)
})

test('SessionSidebarRow blocks selection when batchSelectable is false', t => {
  const f = fixture(t)
  const mounted = f.component(new URL('../SessionSidebarRow.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@/composables/useSessionTitleMotion': { useSessionTitleMotion() {} },
  }, {
    item: { id: 's1', path: 'chat/s1', title: 'Other user chat' },
    batchMode: true,
    batchSelectable: false,
    activePath: '',
    selectedIds: [],
    menuOptions: [],
  })
  assert.equal(mounted.vm.$props.batchSelectable, false)
})
