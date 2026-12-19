<script setup lang="ts">
import { useAssistantDataChange } from '@nexus-web/core/utils/assistantDataChange'
/** 员工智能体目录：查看智能体能力与 IM 绑定状态、发起对话或绑定本人 IM 渠道；仅本人可维护的个人智能体提供编辑入口。 */
import { computed, ref, watch, onBeforeUnmount, defineAsyncComponent } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { listNexusAgents, type NexusAgent } from '@nexus-web/core/api/nexus-agents'
import { listMyIMConnections } from '@nexus-web/core/api/im-connections'
import type { AgentChannel } from '@nexus-web/core/api/enterprise-connections'
import ResourceDirectoryCard from '@nexus-web/core/components/ResourceDirectoryCard.vue'
import IMChannelPanel from '@nexus-web/core/components/IMChannelPanel.vue'
import ResourceIcon from '@/components/icons/ResourceIcon.vue'

const PersonalEditor = defineAsyncComponent(() => import('@nexus-web/core/components/agent-editor/NexusAgentEditorModal.vue'))
const editor = ref<{ id: string | null } | null>(null)

function editPersonal(agent?: NexusAgent) {
  if (agent && (agent.ownership !== 'personal' || !agent.can_maintain)) return
  selected.value = null
  editor.value = { id: agent?.id ?? null }
}

interface CapabilityChip {
  key: string
  icon: string
  label: string
  count: number
}

interface AgentImSummary {
  channels: AgentChannel[]
  activeCount: number
  attentionCount: number
  label: string
  tooltip: string
}

const CHANNEL_KIND_LABELS: Record<string, string> = {
  wecom_app: '企业微信',
  wecom_bot: '企业微信',
  wechat: '微信',
  qq: 'QQ',
  feishu: '飞书',
  lark: 'Lark',
  dingtalk: '钉钉',
  slack: 'Slack',
  telegram: 'Telegram',
  mattermost: 'Mattermost',
  yunzhijia: '云之家',
}

const CHANNEL_STATUS_LABELS: Record<string, string> = {
  active: '已启用',
  binding: '待绑定',
  expired: '已过期',
  pending_review: '待审核',
  disabled: '已停用',
}

const auth = useAuthStore(), router = useRouter(), { t } = useI18n()
const tenantId = computed(() => String(auth.effectiveTenantId || ''))
const agents = ref<NexusAgent[]>([])
const imChannels = ref<AgentChannel[]>([])
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const selected = ref<NexusAgent | null>(null)
const imTarget = ref<NexusAgent | null>(null)
let generation = 0
let imGeneration = 0

const filtered = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return agents.value
  return agents.value.filter(row => `${row.name} ${row.description || ''}`.toLowerCase().includes(q))
})

const channelsByAgent = computed(() => {
  const map = new Map<string, AgentChannel[]>()
  for (const ch of imChannels.value) {
    if (ch.status === 'rejected') continue
    const list = map.get(ch.agent_id) || []
    list.push(ch)
    map.set(ch.agent_id, list)
  }
  return map
})

function channelKindLabel(kind: string): string {
  return CHANNEL_KIND_LABELS[kind] || kind || 'IM'
}

function channelStatusLabel(status: string): string {
  return CHANNEL_STATUS_LABELS[status] || status
}

function agentCapabilities(agent: NexusAgent): CapabilityChip[] {
  const bindings = agent.resource_bindings || []
  let kb = 0, tools = 0, skills = 0, mcp = 0
  for (const b of bindings) {
    if (b.kind === 'knowledge_base' || b.kind === 'knowledge') kb++
    else if (b.kind === 'tool') tools++
    else if (b.kind === 'skill') skills++
    else if (b.kind === 'mcp' || b.kind === 'mcp_service') mcp++
  }
  tools = agent.public_tool_count ?? tools
  const chips: CapabilityChip[] = []
  if (kb > 0) chips.push({ key: 'kb', icon: 'folder', label: `知识库 ${kb}`, count: kb })
  if (tools > 0) chips.push({ key: 'tool', icon: 'tools', label: `工具 ${tools}`, count: tools })
  if (skills > 0) chips.push({ key: 'skill', icon: 'layers', label: `技能 ${skills}`, count: skills })
  if (mcp > 0) chips.push({ key: 'mcp', icon: 'extension', label: `MCP ${mcp}`, count: mcp })
  return chips
}

function agentImSummary(agentId: string): AgentImSummary {
  const channels = channelsByAgent.value.get(agentId) || []
  const activeCount = channels.filter(c => c.status === 'active').length
  const attentionCount = channels.filter(c => c.status === 'binding' || c.status === 'expired').length
  if (!channels.length) {
    return { channels, activeCount: 0, attentionCount: 0, label: '', tooltip: '' }
  }
  const uniqueKinds = Array.from(new Set(channels.map(c => channelKindLabel(c.kind))))
  const head = uniqueKinds.slice(0, 2).join(' / ')
  const extra = uniqueKinds.length > 2 ? ` +${uniqueKinds.length - 2}` : ''
  const prefix = activeCount > 0 ? 'IM · ' : 'IM 待处理 · '
  const tooltip = channels
    .map(c => `${c.name || channelKindLabel(c.kind)}（${channelKindLabel(c.kind)} · ${channelStatusLabel(c.status)}）`)
    .join('\n')
  return { channels, activeCount, attentionCount, label: `${prefix}${head}${extra}`, tooltip }
}

async function loadImConnections(targetTenant = tenantId.value) {
  const current = ++imGeneration
  if (!targetTenant) {
    imChannels.value = []
    return
  }
  try {
    const { enterprise, personal } = await listMyIMConnections(targetTenant)
    if (current === imGeneration) imChannels.value = [...personal, ...enterprise]
  } catch {
    if (current === imGeneration) imChannels.value = []
  }
}

async function load() {
  const current = ++generation, tenant = tenantId.value
  agents.value = []; editor.value = null; imChannels.value = []; selected.value = null; imTarget.value = null; error.value = ''; loading.value = false
  if (!tenant) return
  loading.value = true
  const imTask = loadImConnections(tenant)
  try {
    const rows = await listNexusAgents(tenant)
    if (current === generation) agents.value = rows
  } catch {
    if (current === generation) error.value = t('nexusAgent.loadFailed')
  } finally {
    if (current === generation) loading.value = false
  }
  await imTask
}

watch(() => `${auth.effectiveTenantId}:${auth.user?.id}:${auth.currentTenantRole}`, load, { immediate: true })
onBeforeUnmount(() => { generation++; imGeneration++ })
useAssistantDataChange(() => { void load() }, { areas: ['agent'] })

function useAgent(agent: NexusAgent) {
  if (agent.status !== 'active') { MessagePlugin.warning(t('nexusAgent.notPublished')); return }
  void router.push({ path: '/platform/creatChat', query: { agent: agent.id } })
}

function openImBinding(agent: NexusAgent) {
  if (agent.status !== 'active') { MessagePlugin.warning(t('nexusAgent.notPublished')); return }
  selected.value = null
  imTarget.value = agent
}

function closeImBinding() {
  imTarget.value = null
  void loadImConnections()
}
</script>

<template>
  <section class="resource-directory">
    <header class="directory-header">
      <div class="directory-heading">
        <div class="directory-title-row">
          <ResourceIcon type="agent" :size="24" class="directory-title-icon" />
          <h2>{{ t('menu.agents') }}</h2>
          <span v-if="!loading && agents.length" class="directory-count">{{ agents.length }}</span>
        </div>
        <p>{{ t('agent.subtitle') }}</p>
      </div>
      <t-input v-model="keyword" clearable :placeholder="t('nexusAgent.searchPlaceholder')" :aria-label="t('nexusAgent.searchPlaceholder')">
        <template #prefix-icon><t-icon name="search" /></template>
      </t-input>
      <t-button theme="primary" @click="editPersonal()">新建个人智能体</t-button>
    </header>
    <PersonalEditor v-if="editor" visible :tenant-id="tenantId" :agent-id="editor.id"
      @close="editor = null" @saved="load" />

    <t-alert v-if="error" theme="error" :message="error" class="directory-alert">
      <template #operation><t-button variant="text" @click="load">{{ t('common.retry') }}</t-button></template>
    </t-alert>

    <t-loading :loading="loading">
      <div class="resource-grid">
        <ResourceDirectoryCard
          v-for="agent in filtered"
          :key="agent.id"
          :title="agent.name"
          :description="agent.description"
          :empty-description="t('agent.noDescription')"
          interactive
          class="agent-directory-card"
          @open="selected = agent"
        >
          <template #avatar>
            <span class="agent-card-avatar" :class="{ 'is-personal': agent.ownership === 'personal' }" aria-hidden="true">
              <ResourceIcon type="agent" :size="18" />
            </span>
          </template>

          <template #actions>
            <div class="agent-card-badges">
              <t-tag v-if="agent.status !== 'active'" size="small" theme="warning" variant="light">未发布</t-tag>
              <t-tag v-else-if="agent.ownership === 'personal'" size="small" variant="light">个人</t-tag>
              <t-tag v-else size="small" variant="light">企业</t-tag>
            </div>
          </template>

          <div class="agent-card-foot">
            <div v-if="agentCapabilities(agent).length || agentImSummary(agent.id).channels.length" class="agent-card-meta">
              <span v-for="chip in agentCapabilities(agent)" :key="chip.key" class="agent-meta-chip">
                <t-icon :name="chip.icon" size="13px" aria-hidden="true" />
                <span>{{ chip.label }}</span>
              </span>
              <t-tooltip v-if="agentImSummary(agent.id).channels.length" :content="agentImSummary(agent.id).tooltip" placement="top">
                <span
                  class="agent-meta-chip agent-meta-chip--im"
                  :class="agentImSummary(agent.id).activeCount > 0 ? 'is-active' : 'is-attention'"
                >
                  <t-icon name="chat-message" size="13px" aria-hidden="true" />
                  <span>{{ agentImSummary(agent.id).label }}</span>
                </span>
              </t-tooltip>
            </div>

            <div class="agent-card-actions">
              <div class="agent-card-actions__secondary">
                <t-button
                  size="small"
                  variant="outline"
                  theme="default"
                  :disabled="agent.status !== 'active'"
                  :aria-label="`${agent.name} · 绑定 IM`"
                  @click="openImBinding(agent)"
                >
                  <template #icon><t-icon name="link" size="14px" /></template>
                  <span>绑定 IM</span>
                </t-button>
                <t-button
                  size="small"
                  variant="text"
                  theme="default"
                  :aria-label="`${agent.name} · ${t('consoleLayout.viewAgent')}`"
                  @click="selected = agent"
                >
                  {{ t('consoleLayout.viewAgent') }}
                </t-button>
              </div>
              <t-button
                size="small"
                theme="primary"
                variant="base"
                :disabled="agent.status !== 'active'"
                :aria-label="`${agent.name} · ${t('consoleLayout.useAgent')}`"
                @click="useAgent(agent)"
              >
                <template #icon><t-icon name="chat" size="14px" /></template>
                <span>{{ t('consoleLayout.useAgent') }}</span>
              </t-button>
            </div>
          </div>
        </ResourceDirectoryCard>
      </div>
      <t-empty v-if="!loading && !error && !filtered.length" :description="t('nexusAgent.empty')" />
    </t-loading>

    <t-dialog
      :visible="!!selected"
      :header="selected?.name"
      width="540px"
      :footer="false"
      @close="selected = null"
    >
      <div v-if="selected" class="agent-detail-body">
        <div class="agent-detail-tags">
          <t-tag size="small" variant="light">{{ selected.ownership === 'personal' ? '个人智能体' : '企业智能体' }}</t-tag>
          <t-tag size="small" :theme="selected.status === 'active' ? 'success' : 'warning'" variant="light">
            {{ selected.status === 'active' ? '可用' : '未发布' }}
          </t-tag>
        </div>

        <t-button v-if="selected.ownership === 'personal' && selected.can_maintain"
          variant="outline" @click="editPersonal(selected)">编辑个人智能体</t-button>
        <p class="agent-description">{{ selected.description || t('agent.noDescription') }}</p>

        <div v-if="agentCapabilities(selected).length" class="agent-detail-section">
          <h4 class="agent-detail-label">已装配能力</h4>
          <div class="agent-card-meta">
            <span v-for="chip in agentCapabilities(selected)" :key="chip.key" class="agent-meta-chip">
              <t-icon :name="chip.icon" size="13px" aria-hidden="true" />
              <span>{{ chip.label }}</span>
            </span>
          </div>
        </div>

        <div class="agent-detail-section">
          <h4 class="agent-detail-label">已绑定 IM 渠道</h4>
          <ul v-if="agentImSummary(selected.id).channels.length" class="agent-detail-im-list">
            <li v-for="ch in agentImSummary(selected.id).channels" :key="ch.id" class="agent-detail-im-item">
              <span class="agent-detail-im-name">{{ ch.name || channelKindLabel(ch.kind) }}</span>
              <div class="agent-detail-im-tags">
                <t-tag size="small" variant="light">{{ channelKindLabel(ch.kind) }}</t-tag>
                <t-tag size="small" variant="outline">{{ ch.personal_binding ? '个人' : '企业' }}</t-tag>
                <t-tag size="small" :theme="ch.status === 'active' ? 'success' : 'warning'" variant="light">
                  {{ channelStatusLabel(ch.status) }}
                </t-tag>
              </div>
            </li>
          </ul>
          <p v-else class="agent-detail-empty">尚未绑定 IM 渠道，点击下方「绑定 IM」即可关联微信、企微、飞书、钉钉或 QQ。</p>
        </div>

        <div class="agent-detail-footer">
          <t-button variant="outline" :disabled="selected.status !== 'active'" @click="openImBinding(selected)">
            <template #icon><t-icon name="link" size="14px" /></template>
            <span>绑定 IM</span>
          </t-button>
          <t-button theme="primary" :disabled="selected.status !== 'active'" @click="useAgent(selected)">
            <template #icon><t-icon name="chat" size="14px" /></template>
            <span>{{ t('consoleLayout.useAgent') }}</span>
          </t-button>
        </div>
      </div>
    </t-dialog>

    <t-drawer
      :visible="!!imTarget"
      :header="imTarget ? `绑定 IM · ${imTarget.name}` : '绑定 IM'"
      size="min(820px, 95vw)"
      :footer="false"
      destroy-on-close
      @close="closeImBinding"
    >
      <IMChannelPanel
        v-if="imTarget && tenantId"
        :tenant-id="tenantId"
        :agent-id="imTarget.id"
        :ownership="imTarget.ownership === 'personal' ? 'personal' : 'enterprise'"
        :personal-only="imTarget.can_maintain !== true"
      />
    </t-drawer>
  </section>
</template>

<style scoped>
.resource-directory { padding: 24px; overflow: auto; min-width: 0; }
.directory-header { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 16px; margin-bottom: 24px; }
.directory-heading { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.directory-title-row { display: flex; align-items: center; gap: 8px; }
.directory-title-icon { color: var(--td-brand-color); }
.directory-count {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 22px; height: 22px; padding: 0 7px;
  border-radius: var(--app-radius-pill);
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-xs); font-weight: 500;
  font-variant-numeric: tabular-nums;
}
.directory-header :deep(.t-input__wrap) { width: min(100%, 280px); }
h2 { margin: 0; font-size: var(--app-text-4xl); line-height: 1.3; }
.directory-heading p { margin: 0; color: var(--td-text-color-secondary); font-size: var(--app-text-md); }
.directory-alert { margin-bottom: 16px; }

.resource-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 16px; }

.agent-directory-card { min-height: 176px; padding: 16px; }
.agent-directory-card :deep(.card-header) { padding-right: 0; margin-bottom: 10px; }
.agent-directory-card :deep(.card-content) { margin-bottom: 12px; }
.agent-directory-card :deep(.card-bottom) { padding-top: 0; }

.agent-card-avatar {
  display: inline-flex; align-items: center; justify-content: center;
  width: 34px; height: 34px; flex-shrink: 0;
  border-radius: var(--app-radius-md);
  background: color-mix(in srgb, var(--td-brand-color) 12%, transparent);
  color: var(--td-brand-color);
}
.agent-card-avatar.is-personal {
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-primary);
}
.agent-card-badges { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }

.agent-card-foot { width: 100%; display: flex; flex-direction: column; gap: 12px; min-width: 0; }

.agent-card-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.agent-meta-chip {
  display: inline-flex; align-items: center; gap: 4px;
  height: 22px; padding: 0 8px;
  border-radius: var(--app-radius-sm);
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-xs); line-height: 1;
  white-space: nowrap;
}
.agent-meta-chip--im.is-active {
  background: color-mix(in srgb, var(--td-success-color) 12%, transparent);
  color: var(--td-success-color);
}
.agent-meta-chip--im.is-attention {
  background: color-mix(in srgb, var(--td-warning-color) 14%, transparent);
  color: var(--td-warning-color);
}

.agent-card-actions {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;
  padding-top: 10px;
  border-top: 1px solid color-mix(in srgb, var(--td-component-stroke) 70%, transparent);
}
.agent-card-actions__secondary { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

.agent-detail-body { display: flex; flex-direction: column; gap: 16px; }
.agent-detail-tags { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.agent-description { margin: 0; color: var(--td-text-color-primary); font-size: var(--app-text-md); line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.agent-detail-section { display: flex; flex-direction: column; gap: 8px; }
.agent-detail-label { margin: 0; font-size: var(--app-text-sm); font-weight: 600; color: var(--td-text-color-secondary); }
.agent-detail-im-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.agent-detail-im-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 8px 10px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-sm);
  background: var(--td-bg-color-secondarycontainer);
}
.agent-detail-im-name { font-size: var(--app-text-sm); font-weight: 500; color: var(--td-text-color-primary); }
.agent-detail-im-tags { display: flex; align-items: center; gap: 6px; }
.agent-detail-empty { margin: 0; font-size: var(--app-text-sm); color: var(--td-text-color-secondary); }
.agent-detail-footer {
  display: flex; align-items: center; justify-content: flex-end; gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--td-component-stroke);
}
</style>
