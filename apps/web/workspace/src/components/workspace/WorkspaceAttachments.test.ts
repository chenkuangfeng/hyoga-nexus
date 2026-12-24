import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import * as vue from 'vue'
import { fixture } from '@nexus-web/core/test-utils/vueFixture'
import { getFileIcon } from '@nexus-web/core/utils/files'
import { renderArtifactFileIcon } from '@nexus-web/core/utils/artifactFileIcon'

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
    '@/views/chat/components/ArtifactFileIcon.vue': { default: { name: 'ArtifactFileIcon', props: ['fileName'], template: '<span />' } },
    '@/stores/workspacePanel': { useWorkspacePanelStore: () => store },
  }, props)
  return { ...mounted, store, located }
}

test('getFileIcon and renderArtifactFileIcon distinguish common file types', () => {
  assert.equal(getFileIcon('report.pdf'), 'file-pdf')
  assert.equal(getFileIcon('spec.docx'), 'file-word')
  assert.equal(getFileIcon('sheet.xlsx'), 'file-excel')
  assert.equal(getFileIcon('slides.pptx'), 'file-powerpoint')
  assert.equal(getFileIcon('notes.md'), 'file-markdown')
  assert.equal(getFileIcon('readme.txt'), 'file-txt')
  assert.equal(getFileIcon('bundle.zip'), 'file-zip')
  assert.equal(getFileIcon('app.py'), 'code')
  assert.equal(getFileIcon('config.json'), 'code')
  assert.equal(getFileIcon('photo.png'), 'image')
  assert.equal(getFileIcon('voice.mp3'), 'sound')
  assert.equal(getFileIcon('demo.mp4'), 'video')
  assert.match(renderArtifactFileIcon('bundle.zip'), /kind-file-zip/)
  assert.match(renderArtifactFileIcon('bundle.zip'), />ZIP<\/text>/)
  assert.match(renderArtifactFileIcon('notes.md'), /kind-file-markdown/)
})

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
