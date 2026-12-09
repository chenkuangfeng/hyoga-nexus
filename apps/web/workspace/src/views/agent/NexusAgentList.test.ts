import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive } from 'vue'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'

function createDeps(
  auth: Record<string, unknown>,
  paths: unknown[],
  warnings: string[],
  listAgents: () => Promise<unknown[]>,
  listIm: () => Promise<{ enterprise: unknown[]; personal: unknown[] }> = async () => ({ enterprise: [], personal: [] }),
) {
  return {
    'vue-router': { useRouter: () => ({ push: (path: unknown) => paths.push(path) }) },
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key }) },
    '@nexus-web/core/stores/auth': { useAuthStore: () => auth },
    'tdesign-vue-next': { MessagePlugin: { warning: (message: string) => warnings.push(message) } },
    '@nexus-web/core/api/nexus-agents': { listNexusAgents: listAgents },
    '@nexus-web/core/api/im-connections': { listMyIMConnections: listIm },
    '@nexus-web/core/components/IMChannelPanel.vue': {},
    '@/components/icons/ResourceIcon.vue': {},
  }
}

test('员工智能体只查看和使用启用状态，并丢弃切换企业前的响应', async t => {
  const f = fixture(t), auth = reactive({ effectiveTenantId: 'a', user: { id: 'u' }, currentTenantRole: 'owner' })
  const paths: unknown[] = [], warnings: string[] = []
  const pending: Array<(rows: unknown[]) => void> = []
  const mounted = f.component(
    new URL('./NexusAgentList.vue', import.meta.url),
    createDeps(auth, paths, warnings, () => new Promise(resolve => pending.push(resolve))),
  )
  auth.effectiveTenantId = 'b'; await flush()
  pending[1]!([{ id: 'b', name: 'B', status: 'active' }]); await flush()
  pending[0]!([{ id: 'a', name: 'A' }]); await flush()
  assert.equal(mounted.vm.agents[0].id, 'b')
  mounted.vm.useAgent(mounted.vm.agents[0])
  assert.equal(JSON.stringify(paths), JSON.stringify([{ path: '/platform/creatChat', query: { agent: 'b' } }]))
  mounted.vm.useAgent({ id: 'archived', status: 'archived' })
  assert.equal(paths.length, 1); assert.equal(warnings.length, 1)
  for (const action of ['openCreate', 'openEdit', 'handleCopy', 'handleDelete', 'openChannels']) assert.equal(mounted.vm[action], undefined)
})

test('智能体卡片汇总能力与 IM 状态，并支持打开绑定 IM 抽屉后刷新', async t => {
  const f = fixture(t), auth = reactive({ effectiveTenantId: 'tenant-1', user: { id: 'u' }, currentTenantRole: 'member' })
  const paths: unknown[] = [], warnings: string[] = []
  let imCalls = 0
  const agent = {
    id: 'agent-1',
    name: '投研助手',
    description: '追踪公告与财报',
    status: 'active',
    ownership: 'enterprise',
    can_maintain: false,
    resource_bindings: [
      { kind: 'knowledge_base', resource_id: 'kb-1' },
      { kind: 'tool', resource_id: 'web_search' },
      { kind: 'tool', resource_id: 'read_file' },
      { kind: 'skill', resource_id: 'earnings' },
    ],
  }
  const mounted = f.component(
    new URL('./NexusAgentList.vue', import.meta.url),
    createDeps(
      auth,
      paths,
      warnings,
      async () => [agent],
      async () => {
        imCalls++
        if (imCalls === 1) {
          return {
            enterprise: [],
            personal: [{ id: 'wx-1', agent_id: 'agent-1', kind: 'wechat', status: 'binding', name: '我的微信', personal_binding: true }],
          }
        }
        return {
          enterprise: [{ id: 'fs-1', agent_id: 'agent-1', kind: 'feishu', status: 'active', name: '飞书群助手', personal_binding: false }],
          personal: [{ id: 'wx-1', agent_id: 'agent-1', kind: 'wechat', status: 'active', name: '我的微信', personal_binding: true }],
        }
      },
    ),
  )
  await flush()

  const caps = mounted.vm.agentCapabilities(agent)
  assert.deepEqual(Array.from(caps, (c: any) => c.label), ['知识库 1', '工具 2', '技能 1'])

  const summaryBefore = mounted.vm.agentImSummary('agent-1')
  assert.equal(summaryBefore.activeCount, 0)
  assert.equal(summaryBefore.attentionCount, 1)
  assert.equal(summaryBefore.label, 'IM 待处理 · 微信')

  // 打开绑定 IM 抽屉，关闭后刷新 IM 绑定状态
  mounted.vm.openImBinding(agent)
  assert.equal(mounted.vm.imTarget.id, 'agent-1')
  mounted.vm.closeImBinding()
  await flush()
  assert.equal(mounted.vm.imTarget, null)
  assert.equal(imCalls, 2)

  const summaryAfter = mounted.vm.agentImSummary('agent-1')
  assert.equal(summaryAfter.activeCount, 2)
  assert.equal(summaryAfter.label, 'IM · 微信 / 飞书')
})
