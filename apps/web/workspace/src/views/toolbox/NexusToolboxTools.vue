<template>
  <!--
    Toolbox "Tools" tab (openspec 2026-11-08-toolbox): the builtin tool catalog by group, with each tool's risk and whether
    this space offers it. Administrators switch builtin tools off and on for the space; nothing here changes how a tool works.
  -->
  <div class="tbt">
    <t-alert v-if="error" theme="error" :message="error" class="tbt-alert" />
    <t-loading :loading="loading" size="small">
      <div v-for="tier in toolCardGroups(catalog, publicEntries)" :key="tier.key" class="tier-grid">
        <h3 v-if="tier.key">{{ t(`publicTool.${tier.key}`) }}</h3>
      <div v-for="entry in tier.items" :key="entry.key" class="tbt-row">
        <div class="tbt-main">
          <span class="tbt-name">{{ entry.label }}</span>
          <span v-if="entry.approval" class="tbt-badge">{{ t('nexusAgent.requiresApproval') }}</span>
          <span v-if="entry.highRisk" class="tbt-badge">{{ t('agentEditor.tools.dangerTag') }}</span>
          <span v-if="entry.partial" class="tbt-badge">{{ t('toolUi.partial') }}</span>
          <span v-if="!entry.enabled" class="tbt-badge">{{ t('nexusAgent.disabledHere') }}</span>
          <span class="tbt-spacer" />
          <template v-if="isAdmin">
            <t-popconfirm v-if="entry.enabled" :content="t('nexusAgent.disableHint')" @confirm="switchPublic(entry.tools, true)">
              <t-link theme="default" size="small" :disabled="saving">{{ t('nexusAgent.disableHere') }}</t-link>
            </t-popconfirm>
            <t-link v-else theme="primary" size="small" :disabled="saving" @click="switchPublic(entry.tools, false)">
              {{ t('nexusAgent.restore') }}
            </t-link>
          </template>
        </div>
        <p class="tbt-desc">{{ entry.usage }}</p>
      </div>
      </div>
      <details v-for="section in sections" :key="section.key" class="tbt-group" :open="!catalog?.public_tools">
        <summary class="tbt-title">{{ groupLabel(section.key) }} <span class="tbt-count">{{ section.tools.length }}</span></summary>
        <div v-for="tool in section.tools" :key="tool.name" :class="['tbt-row', { 'tbt-off': toolState(tool) !== 'available' }]">
          <div class="tbt-main">
            <span class="tbt-name">{{ catalog?.public_tools ? toolDisplayName(tool.name, t, te) : tool.name }}</span>
            <span v-if="tool.builtin" class="tbt-badge tbt-badge--muted">{{ $t('nexusAgent.builtin') }}</span>
            <span class="tbt-badge tbt-badge--muted">{{ riskLabel(tool) }}</span>
            <span v-if="tool.requires_approval" class="tbt-badge">{{ $t('nexusAgent.requiresApproval') }}</span>
            <span v-if="tool.read_only" class="tbt-badge tbt-badge--muted">{{ $t('nexusAgent.readOnly') }}</span>
            <span v-if="toolState(tool) === 'disabled'" class="tbt-badge">{{ $t('nexusAgent.disabledHere') }}</span>
            <span v-else-if="toolState(tool) === 'notEnabled'" class="tbt-badge">{{ $t('nexusAgent.notEnabled') }}</span>
            <span class="tbt-spacer" />
            <template v-if="isAdmin">
              <t-link v-if="toolAction(tool) === 'restore'" theme="primary" size="small" @click="act(() => restoreBuiltinResource(tenantId, 'tool', tool.name))">
                {{ $t('nexusAgent.restore') }}
              </t-link>
              <t-popconfirm v-else-if="toolAction(tool) === 'disable'" :content="$t('nexusAgent.disableHint')"
                @confirm="act(() => disableBuiltinResource(tenantId, 'tool', tool.name))">
                <t-link theme="default" size="small">{{ $t('nexusAgent.disableHere') }}</t-link>
              </t-popconfirm>
              <t-link v-else-if="toolAction(tool) === 'enable'" theme="primary" size="small" @click="act(() => enableTenantTool(tenantId, tool.name))">
                {{ $t('nexusAgent.enable') }}
              </t-link>
            </template>
          </div>
          <p class="tbt-desc">{{ toolDisplayDescription(tool, t, te) }}</p>
        </div>
      </details>
      <p v-if="!loading && !sections.length && !publicEntries.length" class="tbt-empty">{{ $t('toolbox.tools.empty') }}</p>
    </t-loading>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  disableBuiltinResource, enableTenantTool, getAgentToolCatalog, restoreBuiltinResource,
  type AgentToolCatalog, type AgentToolEntry,
} from '@nexus-web/core/api/nexus-agents'
import { toolCards, toolCardGroups, toolDisplayName, toolDisplayDescription } from '@nexus-web/core/utils/toolPresentation'
import { groupTools, toolAction, toolState } from './toolboxTools'

const props = defineProps<{ tenantId: string }>()
const emit = defineEmits<{ (event: 'count', value: number): void }>()
const { t, te } = useI18n()

const loading = ref(false)
const error = ref('')
const catalog = ref<AgentToolCatalog | null>(null)
const isAdmin = computed(() => !!catalog.value?.can_enable_tools)
const saving = ref(false)
const publicEntries = computed(() => {
  const value = catalog.value
  if (!value?.public_tools) return []
  return toolCards(value, t, te).map(entry => {
    const tools = value.tools.filter(tool => entry.operations.includes(tool.name))
    const active = tools.filter(tool => toolState(tool) === 'available').length
    return {
      ...entry, tools, enabled: active > 0, partial: active > 0 && active < tools.length,
      approval: tools.some(tool => tool.requires_approval), highRisk: tools.some(tool => tool.risk_level === 'high'),
    }
  }).filter(entry => entry.tools.length)
})
const sections = computed(() => {
  const value = catalog.value
  if (!value?.public_tools) return groupTools(value?.tools ?? [], value?.groups ?? [])
  return []
})

/** 按工具统一启停。中途切换空间或请求失败时停止，再读取实际状态。 */
async function switchPublic(tools: AgentToolEntry[], disable: boolean) {
  if (saving.value || !isAdmin.value) return
  const scope = props.tenantId
  saving.value = true
  try {
    await act(async () => {
      for (const tool of tools) {
        if (scope !== props.tenantId || !isAdmin.value) return
        const action = toolAction(tool)
        if (disable && action === 'disable') await disableBuiltinResource(scope, 'tool', tool.name)
        if (!disable && action === 'restore') await restoreBuiltinResource(scope, 'tool', tool.name)
        if (!disable && action === 'enable') await enableTenantTool(scope, tool.name)
      }
    })
  } finally {
    saving.value = false
  }
}

const groupLabel = (key: string) => te(`nexusAgent.toolGroups.${key}`) ? t(`nexusAgent.toolGroups.${key}`) : key
const riskLabel = (tool: AgentToolEntry) => t(`nexusAgent.risk.${tool.risk ?? tool.risk_level}`)

async function load() {
  loading.value = true
  error.value = ''
  try {
    catalog.value = await getAgentToolCatalog(props.tenantId)
    emit('count', catalog.value.public_tools ? publicEntries.value.length : catalog.value.tools.length)
  } catch (cause) {
    const record = (cause && typeof cause === 'object' ? cause : {}) as Record<string, unknown>
    error.value = typeof record.message === 'string' && record.message ? record.message : t('nexusAgent.loadFailed')
  } finally {
    loading.value = false
  }
}

async function act(change: () => Promise<void>) {
  error.value = ''
  let failure = ''
  try {
    await change()
  } catch (cause) {
    const record = (cause && typeof cause === 'object' ? cause : {}) as Record<string, unknown>
    failure = typeof record.message === 'string' && record.message ? record.message : t('nexusAgent.switchFailed')
  }
  await load()
  if (failure && !error.value) error.value = failure
}

watch(() => props.tenantId, () => { void load() }, { immediate: true })
</script>

<style scoped>
.tier-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.tier-grid h3 { grid-column: 1 / -1; font-size: var(--app-text-md); margin: 16px 0 0; }
.tier-grid .tbt-row { padding: 14px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); }
@media (max-width: 720px) { .tier-grid { grid-template-columns: 1fr; } }
.tbt-alert { margin-bottom: 8px; }
.tbt-group { margin-bottom: 16px; }
.tbt-title {
  flex-wrap: wrap;
  cursor: pointer; margin: 0 0 6px; font-size: var(--app-text-md); display: flex; align-items: center; gap: 8px; }
.tbt-count { font-size: var(--app-text-xs); color: var(--td-text-color-secondary); font-weight: normal; }
.tbt-row { padding: 8px 0; border-bottom: 1px solid var(--td-component-stroke); }
.tbt-off .tbt-name { color: var(--td-text-color-secondary); }
.tbt-main { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.tbt-name { font-weight: 600; font-family: var(--app-font-family-mono); }
.tbt-spacer { flex: 1; }
.tbt-badge { padding: 0 6px; font-size: var(--app-text-xs); border: 1px solid var(--td-warning-color); color: var(--td-warning-color); border-radius: var(--td-radius-small); }
.tbt-badge--muted { border-color: var(--td-component-border); color: var(--td-text-color-secondary); }
.tbt-desc { margin: 4px 0 0; font-size: var(--app-text-xs); color: var(--td-text-color-secondary); line-height: 1.5; }
.tbt-empty { margin: 0; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
</style>
