import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import * as vue from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'
import * as workspacePath from '../../utils/workspacePath.ts'

const entry = (name: string, extra: Record<string, unknown> = {}) => ({
  name,
  path: `/${name}`,
  kind: 'file',
  directory: false,
  size: 12,
  modified_at: '2026-12-20T08:00:00Z',
  revision: '1:12',
  readonly: false,
  readonly_reason: null,
  ...extra,
})

function setup(t: TestContext, api: Record<string, unknown>, confirm: (options: any) => void = () => {}) {
  const store = vue.reactive({
    collapsed: false, width: 340, resizing: false, displayWidth: 340,
    expand() {}, collapse() {}, resize() {},
  })
  const auth = vue.reactive({ effectiveTenantId: 'tenant-1' })
  const f = fixture(t)
  const page = f.component(new URL('./WorkspaceSidebar.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    'tdesign-vue-next': { MessagePlugin: { success() {}, error() {} } },
    '@nexus-web/core/api/workspace-files': api,
    '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    '@nexus-web/core/utils/files': { formatFileSize: (value: number) => `${value}B`, getFileIcon: () => 'file' },
    '@nexus-web/core/components/settings/useConfirmDelete': { useConfirmDelete: () => confirm },
    '@/stores/workspacePanel': {
      useWorkspacePanelStore: () => store,
      WORKSPACE_PANEL_MIN_WIDTH: 280,
      WORKSPACE_PANEL_MAX_WIDTH: 480,
    },
    '@/utils/workspacePath': workspacePath,
  }, {})
  return { ...page, store, auth }
}

const listing = (entries: any[], extra: Record<string, unknown> = {}) => ({
  path: '/', parent: null, readonly: false, readonly_reason: null, truncated: false, entries, ...extra,
})

test('mounting loads the root and opening a folder replaces the listing', async t => {
  const calls: string[] = []
  const { vm } = setup(t, {
    listWorkspaceFiles: async (path: string) => {
      calls.push(path)
      if (path === '/') return listing([
        entry('project', { kind: 'dir', directory: true, size: 0, revision: '' }),
        entry('AGENTS.md', { readonly: true, readonly_reason: 'protected' }),
      ])
      return listing([entry('plan.md', { path: '/project/plan.md' })], { path: '/project', parent: '/' })
    },
    workspaceErrorCode: () => '',
  })
  await flush()
  assert.deepEqual(calls, ['/'])
  assert.equal(vm.listing.entries[0].kind, 'dir')
  assert.equal(vm.listing.entries[1].readonly, true)

  await vm.openEntry(vm.listing.entries[0])
  assert.deepEqual(calls, ['/', '/project'])
  assert.equal(vm.currentPath, '/project')
  assert.equal(vm.breadcrumbs.length, 1)
})

test('a read-only file cannot be edited or deleted', async t => {
  const { vm } = setup(t, {
    listWorkspaceFiles: async () => listing([entry('report.txt', { readonly: true, readonly_reason: 'managed' })]),
    readWorkspaceFile: async () => ({
      path: '/report.txt', content: 'result', start_line: 1, total_lines: 1, next_line: null,
      size: 6, revision: '1:6', readonly: true, readonly_reason: 'managed', binary: false,
    }),
    workspaceErrorCode: () => '',
  })
  await flush()
  await vm.openEntry(vm.listing.entries[0])
  assert.equal(vm.file.content, 'result')
  assert.equal(vm.canEdit, false)
  vm.startEdit()
  assert.equal(vm.editing, false)
})

test('saving sends the revision and reports a conflict', async t => {
  const sent: any[] = []
  let reject = false
  const { vm } = setup(t, {
    listWorkspaceFiles: async () => listing([entry('notes.txt')]),
    readWorkspaceFile: async () => ({
      path: '/notes.txt', content: 'one', start_line: 1, total_lines: 1, next_line: null,
      size: 3, revision: '1:3', readonly: false, readonly_reason: null, binary: false,
    }),
    saveWorkspaceFile: async (path: string, content: string, revision: string) => {
      sent.push({ path, content, revision })
      if (reject) throw { error: { code: 'workspace_file_conflict' } }
      return { revision: '2:5' }
    },
    workspaceErrorCode: (error: any) => error?.error?.code || '',
  })
  await flush()
  await vm.openEntry(vm.listing.entries[0])
  vm.startEdit()
  vm.draft = 'two'
  await vm.save()
  assert.deepEqual(sent, [{ path: '/notes.txt', content: 'two', revision: '1:3' }])
  assert.equal(vm.file.revision, '2:5')
  assert.equal(vm.editing, false)

  reject = true
  vm.startEdit()
  vm.draft = 'three'
  await vm.save()
  assert.equal(vm.saveError, 'workspace_file_conflict')
  assert.equal(vm.editing, true)
})

test('deleting asks for confirmation first and reloads the parent folder', async t => {
  const deleted: string[] = []
  let options: any
  const calls: string[] = []
  const { vm } = setup(t, {
    listWorkspaceFiles: async (path: string) => {
      calls.push(path)
      return path === '/project'
        ? listing([entry('plan.md', { path: '/project/plan.md' })], { path: '/project', parent: '/' })
        : listing([entry('project', { kind: 'dir', directory: true, size: 0, revision: '' })])
    },
    readWorkspaceFile: async () => ({
      path: '/project/plan.md', content: 'plan', start_line: 1, total_lines: 1, next_line: null,
      size: 4, revision: '1:4', readonly: false, readonly_reason: null, binary: false,
    }),
    deleteWorkspaceFile: async (path: string) => { deleted.push(path) },
    workspaceErrorCode: () => '',
  }, value => { options = value })
  await flush()
  await vm.openEntry(vm.listing.entries[0])
  await vm.openEntry(vm.listing.entries[0])
  vm.remove(vm.selected)
  assert.deepEqual(deleted, [], 'nothing is deleted before confirmation')
  await options.onConfirm()
  assert.deepEqual(deleted, ['/project/plan.md'])
  assert.equal(vm.selected, null)
  assert.ok(calls.includes('/project'))
})

test('a stale directory response never replaces the current folder', async t => {
  const resolvers: Array<(value: any) => void> = []
  const { vm } = setup(t, {
    listWorkspaceFiles: () => new Promise(resolve => resolvers.push(resolve)),
    workspaceErrorCode: () => '',
  })
  await flush()
  resolvers[0](listing([]))
  await flush()
  const first = vm.loadDirectory('/one')
  const second = vm.loadDirectory('/two')
  resolvers[2](listing([], { path: '/two' }))
  await second
  resolvers[1](listing([], { path: '/one' }))
  await first
  assert.equal(vm.currentPath, '/two')
})
