import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive } from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'
import * as mySkillsHelper from '@nexus-web/core/components/agent-editor/mySkills'

function setup(t: Parameters<typeof fixture>[0]) {
  const f = fixture(t)
  const auth = reactive({ effectiveTenantId: 'a', user: { id: 'u' } })
  const context = reactive({ revision: 0, allowed: true, can: () => context.allowed })
  const dialogs: Array<{ onConfirm: () => void; hide: () => void }> = []
  const writes: string[] = []
  const disabled = new Set<string>()
  const builtins = ['alpha', 'beta'].map(name => ({
    name, source: 'builtin', scope: 'builtin', source_tenant_id: 'sys', version: 1, version_id: `v-${name}`,
    tools: [], execution: 'sandbox', model_invocable: true, description: `Builtin ${name}`, disabled: false,
  }))
  const spaceSkill = {
    name: 'team-flow', source: 'upload', scope: 'space', source_tenant_id: 'a', version: 2, version_id: 'v-team',
    tools: [], execution: 'sandbox', model_invocable: true, description: 'Space skill', disabled: false,
  }
  let fail = '', deferred = false, finish: () => void = () => {}
  async function write(name: string, off: boolean) {
    writes.push(name)
    if (deferred) await new Promise<void>(resolve => { finish = resolve })
    if (name === fail) throw new Error('denied')
    if (off) disabled.add(name)
    else disabled.delete(name)
  }
  const s = f.component(new URL('./SkillsPage.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    '../../stores/context': { useEnterpriseContext: () => context },
    '@nexus-web/core/components/agent-editor/mySkills': mySkillsHelper,
    'tdesign-vue-next': {
      MessagePlugin: { success: () => {} },
      DialogPlugin: {
        confirm: (options: Record<string, unknown>) => {
          const dialog = { ...options, hide: () => {} } as (typeof dialogs)[number]
          dialogs.push(dialog)
          return dialog
        },
      },
    },
    '@nexus-web/core/api/nexus-agents': {
      listTenantSkills: async () => [
        ...builtins.map(item => ({ ...item, disabled: disabled.has(item.name) })),
        spaceSkill,
      ],
      listMySkills: async () => ({
        skills: [{
          name: 'my-drafted', agent_id: 'ag1', agent_name: 'Helper', version: 1, description: 'Personal skill',
          verdict: 'safe', model_invocable: true, archived: false, superseded: false, latest_version: 1,
          latest_state: 'ready', latest_error: null, use_count: 2, last_used_at: null, created_at: '2026-12-01',
        }],
        drafts: [],
      }),
      listSkillVersions: async () => [],
      listMySkillVersions: async () => [],
      downloadSkillBundle: async () => new Blob(),
      rescanSkillVersion: async () => {},
      archiveMySkill: async () => {},
      restoreMySkill: async () => {},
      rollbackMySkill: async () => {},
      deleteMySkillDraft: async () => {},
      shareMySkill: async () => {},
      disableBuiltinResource: async (_scope: string, _kind: string, name: string) => write(name, true),
      restoreBuiltinResource: async (_scope: string, _kind: string, name: string) => write(name, false),
    },
    '@nexus-web/core/api/enterprise-skill-submissions': {
      listEnterpriseSkillSubmissions: async () => [{
        id: 'sub1', name: 'proposed-skill', description: 'Needs review', origin: 'private', state: 'pending',
        verdict: 'safe', findings: 0, review_reason: null, created_at: '2026-12-01', updates_existing: false,
      }],
      getEnterpriseSkillSubmission: async () => null,
      approveEnterpriseSkillSubmission: async () => {},
      rejectEnterpriseSkillSubmission: async () => {},
    },
  })
  return { ...s, auth, context, dialogs, writes, fail: (name: string) => { fail = name }, defer: () => { deferred = true }, finish: () => finish() }
}

test('技能按系统技能、我的技能、待审核技能三组分类并支持搜索过滤', async t => {
  const s = setup(t)
  await flush()
  assert.equal(s.vm.systemSkills.length, 2)
  assert.equal(s.vm.spaceSkills.length, 1)
  assert.equal(s.vm.filteredMySkills.length, 1)
  assert.equal(s.vm.mineCount, 2)
  assert.equal(s.vm.filteredSubmissions.length, 1)

  s.vm.query = 'proposed'
  await flush()
  assert.equal(s.vm.systemSkills.length, 0)
  assert.equal(s.vm.mineCount, 0)
  assert.equal(s.vm.filteredSubmissions.length, 1)
})

test('系统技能组总开关停用前确认，批量保存后同步并可全部恢复', async t => {
  const s = setup(t)
  await flush()
  s.vm.toggleSystemSkills(s.vm.systemSkills, false, 'group:system', '系统技能')
  assert.equal(s.writes.length, 0)
  s.dialogs[0].onConfirm()
  await flush()
  assert.deepEqual(s.writes, ['alpha', 'beta'])
  assert.equal(s.vm.systemSelected, 0)

  s.vm.toggleSystemSkills(s.vm.systemSkills, true, 'group:system', '系统技能')
  await flush()
  assert.equal(s.vm.systemSelected, 2)
})

test('系统技能批量停用部分失败后刷新服务端真实状态并显示部分启用', async t => {
  const s = setup(t)
  await flush()
  s.fail('beta')
  s.vm.toggleSystemSkills(s.vm.systemSkills, false, 'group:system', '系统技能')
  s.dialogs[0].onConfirm()
  await flush()
  assert.equal(s.vm.systemSelected, 1)
  assert.equal(s.vm.systemPartial, true)
  assert.equal(s.vm.error, 'skillCatalog.batchFailed')
  assert.equal(s.vm.busy, '')
})

test('撤销权限或切换企业会作废待提交确认并停止后续写入', async t => {
  const s = setup(t)
  await flush()
  s.defer()
  s.vm.toggleSystemSkills(s.vm.systemSkills, false, 'group:system', '系统技能')
  s.dialogs[0].onConfirm()
  assert.equal(s.writes.length, 1)
  s.auth.effectiveTenantId = 'b'
  await flush()
  s.finish()
  await flush()
  assert.equal(s.writes.length, 1)
})
