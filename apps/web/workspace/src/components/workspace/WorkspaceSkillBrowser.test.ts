import assert from 'node:assert/strict'
import test, { type TestContext } from 'node:test'
import * as vue from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'

function setup(t: TestContext, agentsApi: Record<string, unknown>) {
  const prefilled: string[] = []
  const store = vue.reactive({
    collapsed: false,
    agentId: 'agent-1',
    chat: true,
    requestPrefill(text: string) {
      prefilled.push(text)
    },
  })
  const auth = vue.reactive({ effectiveTenantId: 'tenant-1' })
  const f = fixture(t)
  const page = f.component(new URL('./WorkspaceSkillBrowser.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params ? `${key}:${JSON.stringify(params)}` : key }) },
    '@nexus-web/core/api/nexus-agents': agentsApi,
    '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    '@nexus-web/core/utils/files': { formatFileSize: (value: number) => `${value}B` },
    '@/stores/workspacePanel': { useWorkspacePanelStore: () => store },
  }, { query: '', refreshKey: 0, focusSkill: null })
  return { ...page, store, prefilled }
}

test('lists drafts and saved skills with build status and browses skill files read-only', async t => {
  const { vm, prefilled } = setup(t, {
    listMySkills: async () => ({
      drafts: [
        {
          draft_id: 'd1',
          name: 'earnings-digest',
          agent_id: 'agent-1',
          agent_name: 'StockBot',
          files: ['scripts/parse.py'],
          updated_at: '2026-12-23T12:00:00Z',
          editing: false,
        },
      ],
      skills: [
        {
          id: 'skill-1',
          name: 'broken-parser',
          agent_id: 'agent-1',
          agent_name: 'StockBot',
          version: null,
          description: 'Parse filings',
          verdict: 'clean',
          model_invocable: true,
          archived: false,
          superseded: false,
          latest_version: 1,
          latest_state: 'failed',
          latest_error: 'missing package foo',
          use_count: 0,
          last_used_at: null,
          created_at: '2026-12-23T11:00:00Z',
        },
      ],
    }),
    getMySkillFiles: async () => ({
      id: 'skill-1',
      name: 'broken-parser',
      agent_id: 'agent-1',
      agent_name: 'StockBot',
      version: 1,
      current_version: null,
      build_state: 'failed',
      build_error: 'missing package foo',
      description: 'Parse filings',
      verdict: 'clean',
      created_at: '2026-12-23T11:00:00Z',
      skill_md: '---\nname: broken-parser\n---\n# Broken',
      files: {
        'scripts/fetch.py': 'print("hi")\n',
        'references/spec.md': 'spec body',
      },
    }),
    previewMyDraft: async () => ({
      digest: 'abc',
      skill_md: '# Draft',
      files: { 'scripts/parse.py': 'print(1)' },
    }),
  })
  await flush()

  assert.equal(vm.filteredDrafts.length, 1)
  assert.equal(vm.filteredSkills.length, 1)
  assert.equal(vm.skillBadgeTheme(vm.filteredSkills[0]), 'danger')

  // Open the failed saved skill and inspect its virtual folder tree + error summary.
  await vm.openSavedSkill(vm.filteredSkills[0])
  assert.equal(vm.opened.name, 'broken-parser')
  assert.equal(vm.opened.buildError, 'missing package foo')
  assert.deepEqual(
    Array.from(vm.visibleTreeEntries, (row: any) => row.path),
    ['references', 'scripts', 'SKILL.md'],
  )

  // Navigate into scripts/ and inspect scripts/fetch.py.
  vm.subDir = 'scripts'
  assert.deepEqual(Array.from(vm.visibleTreeEntries, (row: any) => row.path), ['scripts/fetch.py'])
  vm.selectedFile = 'scripts/fetch.py'
  assert.equal(vm.selectedFileContent, 'print("hi")\n')

  // Clicking "Ask AI to refine skill" prefills the chat composer with the skill name.
  vm.askAiToRefine()
  assert.equal(prefilled.length, 1)
  assert.ok(prefilled[0].includes('broken-parser'))

  // Step back returns file -> folder -> skill list.
  vm.stepBack()
  assert.equal(vm.selectedFile, '')
  vm.stepBack()
  assert.equal(vm.subDir, '')
  vm.stepBack()
  assert.equal(vm.opened, null)
})
