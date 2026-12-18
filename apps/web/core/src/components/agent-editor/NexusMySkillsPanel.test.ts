import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '../../test-utils/vueFixture'
import * as mySkills from './mySkills'

test('个人技能按所选智能体启用，确认保存始终指向已预览的来源草稿', async t => {
  const calls: unknown[][] = []
  const draft = { agent_id: 'source', name: 'summary', files: [] }
  const skill = { ...draft, id: 'id', enabled_agent_ids: ['source'] }
  const { vm } = fixture(t).component(new URL('./NexusMySkillsPanel.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    'tdesign-vue-next': { MessagePlugin: {} },
    './mySkills': mySkills,
    './skillInstall': { parseInstallFailure: () => ({}) },
    '@nexus-web/core/api/nexus-agents': {
      listMySkills: async () => ({ skills: [skill], drafts: [draft] }),
      listNexusAgents: async () => [{ id: 'target', name: 'Reviewer', status: 'active' }],
      listMySubmissions: async () => [],
      getMyApiPermissions: async () => [],
      activateMySkill: async (...args: unknown[]) => calls.push(args),
      previewMyDraft: async () => ({ digest: 'hash', skill_md: 'draft', files: {} }),
      confirmMyDraft: async (...args: unknown[]) => calls.push(args),
    },
  }, { tenantId: 'tenant' })
  await flush()
  vm.target = vm.targets[0].value
  vm.toggleActivation(skill, true)
  await flush()
  vm.saveDraft(draft)
  assert.equal(calls.length, 1)
  await vm.showDraft(draft)
  vm.saveDraft(draft)
  await flush()
  assert.deepEqual(calls, [['tenant', 'id', 'target', true], ['tenant', 'summary', 'source', 'hash']])
})
