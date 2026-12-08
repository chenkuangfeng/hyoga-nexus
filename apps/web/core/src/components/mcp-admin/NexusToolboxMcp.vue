<template>
  <!--
    Toolbox "MCP" tab (openspec 2026-11-08-mcp, decision 5, tasks 4.1–4.2).
    Card layout and group header align with the enterprise tool catalog (`ToolCatalogPage.vue`):
    group header with enabled count and master switch, light semantic tags, and inline per-service switch.
    Authorization is decided by the server; hiding controls only keeps members out of dead ends.
  -->
  <div class="tbm">
    <t-alert v-if="error" theme="error" :message="error" class="tbm-alert" />

    <div class="tbm-head" :class="{ 'tbm-head--compact': props.showIntro === false && !!actionTarget }">
      <p v-if="props.showIntro !== false" class="tbm-hint">{{ $t(isAdmin ? 'toolbox.mcp.hintAdmin' : 'toolbox.mcp.hintMember') }}</p>
      <Teleport v-if="isAdmin" :to="actionTarget || 'body'" :disabled="!actionTarget">
        <t-button theme="primary" variant="outline" size="small" @click="openCreate">
          <template #icon><t-icon name="add" size="16px" /></template>
          {{ $t('toolbox.mcp.add') }}
        </t-button>
      </Teleport>
    </div>

    <Teleport :to="searchTarget || 'body'" :disabled="!searchTarget">
      <t-input v-model="query" class="list-search" clearable :placeholder="$t('menu.search')" :aria-label="$t('menu.search')">
        <template #prefix-icon><t-icon name="search" /></template>
      </t-input>
    </Teleport>

    <t-loading :loading="loading" size="small">
      <section class="tool-group">
        <header class="tool-group-header">
          <h3>
            {{ $t('consoleLayout.mcpRegister') }}
            <span>{{ $t('toolUi.selected', { selected: enabledCount, count: filteredServices.length }) }}</span>
          </h3>
          <t-tag v-if="partialEnabled" size="small" theme="warning">{{ $t('toolUi.partial') }}</t-tag>
          <t-switch v-if="isAdmin" :value="groupEnabled" :disabled="loading || !!batchBusy || !filteredServices.length"
            role="switch" :aria-checked="groupEnabled" :tabindex="loading || !!batchBusy || !filteredServices.length ? -1 : 0"
            :loading="batchBusy" :aria-label="`${$t('consoleLayout.mcpRegister')} · ${$t('toolUi.master')}`"
            @keydown.space.prevent="toggleGroup(!groupEnabled)"
            @keydown.enter.prevent="toggleGroup(!groupEnabled)"
            @change="(value: unknown) => toggleGroup(value === true)" />
        </header>

        <article v-for="service in filteredServices" :key="service.id"
          :class="['tool-row', 'service-card', { disabled: !service.enabled, 'tbm-off': !service.enabled }]">
          <div class="tool-heading">
            <strong>{{ service.name }}</strong>
            <t-tag variant="light" theme="primary">{{ $t(`toolbox.mcp.transports.${service.transport}`) }}</t-tag>
            <t-tag variant="light" :theme="service.enabled ? 'success' : 'danger'">{{ $t(service.enabled ? 'common.on' : 'common.off') }}</t-tag>
            <span class="spacer" />
            <t-switch v-if="isAdmin" :value="service.enabled" :loading="togglingId === service.id" :disabled="batchBusy"
              role="switch" :aria-checked="service.enabled" :tabindex="batchBusy ? -1 : 0"
              :aria-label="$t('toolbox.mcp.toggleEnabled', { name: service.name })"
              @keydown.space.prevent="setEnabled(service, !service.enabled)"
              @keydown.enter.prevent="setEnabled(service, !service.enabled)"
              @change="(value: unknown) => setEnabled(service, value === true)" />
          </div>
          <p class="tbm-desc">{{ service.description || $t('adminSkillReview.noDescription') }}</p>
          <div class="tool-footer">
            <small class="tbm-target">{{ serviceTarget(service) }}</small>
            <span class="spacer" />
            <div class="tbm-actions">
              <t-link v-if="isAdmin" theme="primary" size="small" :disabled="discoveringId === service.id || batchBusy" @click="discover(service)">
                {{ discoveringId === service.id ? $t('toolbox.mcp.discovering') : $t('toolbox.mcp.discover') }}
              </t-link>
              <t-link theme="primary" size="small" @click="toggleTools(service)">
                {{ openTools === service.id ? $t('toolbox.mcp.hideTools') : $t('toolbox.mcp.showTools') }}
              </t-link>
              <template v-if="isAdmin">
                <t-link theme="default" size="small" :disabled="batchBusy" @click="openEdit(service)">{{ $t('common.edit') }}</t-link>
                <t-popconfirm :content="$t('toolbox.mcp.deleteConfirm', { name: service.name })" @confirm="remove(service)">
                  <t-link theme="danger" size="small" :disabled="batchBusy">{{ $t('common.delete') }}</t-link>
                </t-popconfirm>
              </template>
            </div>
          </div>

          <div v-if="openTools === service.id" class="tbm-tools">
            <t-loading :loading="toolsLoading" size="small">
              <p v-if="!toolsLoading && !tools.length" class="tbm-tools-empty">
                {{ $t(isAdmin ? 'toolbox.mcp.toolsEmptyAdmin' : 'toolbox.mcp.toolsEmptyMember') }}
              </p>
              <div v-for="tool in tools" :key="tool.tool_name" :class="['tbm-tool', { 'tbm-tool--off': !tool.enabled }]">
                <div class="tbm-tool-head">
                  <t-checkbox :checked="tool.enabled" :disabled="!isAdmin || savingTools"
                    @change="(value: unknown) => setToolEnabled(service, tool, value === true)">
                    <span class="tbm-tool-name">{{ tool.tool_name }}</span>
                  </t-checkbox>
                  <t-tag variant="light" size="small" theme="warning">{{ $t(`toolbox.mcp.risk.${tool.effective_risk}`) }}</t-tag>
                  <t-tag v-if="tool.require_approval" variant="light" size="small" theme="primary">{{ $t('toolbox.mcp.requiresApproval') }}</t-tag>
                  <t-tag v-if="tool.pending_downgrade" variant="light" size="small" theme="warning">{{ $t('toolbox.mcp.pendingDowngrade') }}</t-tag>
                  <t-tag v-if="tool.catalog_status === 'error'" variant="light" size="small" theme="danger">{{ $t('toolbox.mcp.catalogError') }}</t-tag>
                </div>
                <p v-if="tool.description" class="tbm-tool-desc">{{ tool.description }}</p>
                <div v-if="isAdmin" class="tbm-policy-controls">
                  <label>
                    <span>{{ $t('toolbox.mcp.riskPolicy') }}</span>
                    <t-select :value="tool.explicit_risk || ''" :options="riskOptions" :disabled="!!policyBusyId" size="small"
                      @change="(value: unknown) => setRisk(service, tool, value)" />
                  </label>
                  <label class="tbm-approval-control">
                    <t-switch :value="tool.require_approval" size="small" :disabled="!!policyBusyId"
                      :loading="policyBusyId === `${service.id}:${tool.tool_name}`"
                      @change="(value: unknown) => setApproval(service, tool, value === true)" />
                    <span>{{ $t('toolbox.mcp.approvalPolicy') }}</span>
                  </label>
                </div>
              </div>
            </t-loading>
          </div>
        </article>

        <div v-if="!loading && !filteredServices.length" class="group-empty">{{ $t('toolbox.mcp.empty') }}</div>
      </section>
    </t-loading>

    <NexusMcpServiceDialog v-model:visible="dialogVisible" :tenant-id="tenantId" :service="editing"
      @saved="onSaved" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import {
  deleteMcpService, discoverMcpService, listMcpServiceTools, listMcpServices, setEnabledMcpTools, setMcpToolPolicy,
  updateMcpService, type McpService, type McpServiceTool,
} from '@nexus-web/core/api/nexus-mcp'
import { getMyApiPermissions } from '@nexus-web/core/api/nexus-agents'
import NexusMcpServiceDialog from './NexusMcpServiceDialog.vue'
import { enabledToolNames, serviceTarget } from './toolboxMcp'

const props = withDefaults(defineProps<{ tenantId: string; canManage?: boolean; actionTarget?: string; searchTarget?: string; showIntro?: boolean }>(), {
  canManage: undefined,
  showIntro: true,
})
const emit = defineEmits<{ (event: 'count', value: number): void }>()
const { t, te } = useI18n()

const services = ref<McpService[]>([])
const query = ref('')
const filteredServices = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return services.value.filter(service => !keyword || `${service.name} ${service.description || ''}`.toLowerCase().includes(keyword))
})
const enabledCount = computed(() => filteredServices.value.filter(service => service.enabled).length)
const groupEnabled = computed(() => enabledCount.value > 0)
const partialEnabled = computed(() => enabledCount.value > 0 && enabledCount.value < filteredServices.value.length)

const loading = ref(false)
const error = ref('')
const isAdmin = ref(props.canManage === true)

const dialogVisible = ref(false)
const editing = ref<McpService | null>(null)
const discoveringId = ref('')
const togglingId = ref('')
const batchBusy = ref(false)

const openTools = ref('')
const tools = ref<McpServiceTool[]>([])
const toolsLoading = ref(false)
const savingTools = ref(false)
const policyBusyId = ref('')
let generation = 0
let confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

const riskOptions = computed(() => [
  { value: '', label: t('toolbox.mcp.riskAutomatic') },
  ...(['read', 'write', 'destructive'] as const).map(value => ({ value, label: t(`toolbox.mcp.risk.${value}`) })),
])

/** Translate a stable backend error code when the bundle knows it; otherwise show the raw message. */
function failure(cause: unknown, fallbackKey: string): string {
  const record = (cause && typeof cause === 'object' ? cause : {}) as Record<string, unknown>
  const message = typeof record.message === 'string' ? record.message : ''
  if (message) {
    const key = `toolbox.mcp.errors.${message}`
    if (te(key)) return t(key)
    return message
  }
  return t(fallbackKey)
}

async function load() {
  const current = generation
  loading.value = true
  error.value = ''
  try {
    const rows = await listMcpServices(props.tenantId)
    if (current !== generation) return
    services.value = rows
    emit('count', services.value.length)
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.loadFailed')
  } finally {
    if (current === generation) loading.value = false
  }
}

async function loadPermissions(current: number) {
  try {
    const permissions = await getMyApiPermissions(props.tenantId)
    if (current === generation) isAdmin.value = permissions.includes('tools:manage')
  } catch {
    // A refused permission lookup just means no editing affordances; server calls stay authoritative.
    if (current === generation) isAdmin.value = false
  }
}

async function loadTools(serviceId: string) {
  const current = generation
  toolsLoading.value = true
  error.value = ''
  try {
    // A stale response for a service the user already collapsed must not replace the current list.
    const rows = await listMcpServiceTools(props.tenantId, serviceId)
    if (current === generation && openTools.value === serviceId) tools.value = rows
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.loadFailed')
  } finally {
    if (current === generation) toolsLoading.value = false
  }
}

function toggleTools(service: McpService) {
  if (openTools.value === service.id) {
    openTools.value = ''
    tools.value = []
    return
  }
  openTools.value = service.id
  tools.value = []
  void loadTools(service.id)
}

function openCreate() {
  editing.value = null
  dialogVisible.value = true
}

function openEdit(service: McpService) {
  editing.value = service
  dialogVisible.value = true
}

async function onSaved(saved: McpService) {
  const current = generation
  MessagePlugin.success(t(editing.value ? 'toolbox.mcp.saved' : 'toolbox.mcp.created'))
  await load()
  if (current !== generation) return
  // A connection-parameter change invalidates the cached catalog; close the now-stale tool panel.
  if (openTools.value === saved.id) {
    openTools.value = ''
    tools.value = []
  }
}

async function discover(service: McpService) {
  if (discoveringId.value || batchBusy.value) return
  const current = generation
  discoveringId.value = service.id
  error.value = ''
  try {
    const result = await discoverMcpService(props.tenantId, service.id)
    if (current !== generation) return
    MessagePlugin.success(t('toolbox.mcp.discovered', { count: result.tools.length }))
    if (openTools.value === service.id) await loadTools(service.id)
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.discoverFailed')
  } finally {
    if (current === generation) discoveringId.value = ''
  }
}

async function setEnabled(service: McpService, enabled: boolean) {
  if (togglingId.value || batchBusy.value || enabled === service.enabled) return
  const current = generation
  togglingId.value = service.id
  error.value = ''
  try {
    const saved = await updateMcpService(props.tenantId, service.id, { enabled })
    if (current !== generation) return
    services.value = services.value.map((row) => row.id === saved.id ? saved : row)
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.actionFailed')
  } finally {
    if (current === generation) togglingId.value = ''
  }
}

/** Batch switch visible MCP services; reload authoritative server state on partial failure. */
async function changeGroupEnabled(targets: McpService[], enabled: boolean, current: number) {
  if (current !== generation || batchBusy.value) return
  batchBusy.value = true
  error.value = ''
  let failed = false
  try {
    for (const service of targets) {
      if (current !== generation) return
      const saved = await updateMcpService(props.tenantId, service.id, { enabled })
      if (current !== generation) return
      services.value = services.value.map((row) => row.id === saved.id ? saved : row)
    }
    if (current === generation) MessagePlugin.success(t('skillCatalog.mcpGroupUpdated'))
  } catch {
    failed = true
  } finally {
    if (current === generation) {
      batchBusy.value = false
      if (failed) {
        await load()
        if (current === generation) error.value = t('skillCatalog.mcpBatchFailed')
      }
    }
  }
}

function toggleGroup(enabled: boolean) {
  if (!isAdmin.value || loading.value || batchBusy.value || togglingId.value) return
  const targets = filteredServices.value.filter(service => service.enabled !== enabled)
  if (!targets.length) return
  const current = generation
  if (enabled) {
    void changeGroupEnabled(targets, true, current)
    return
  }
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('consoleLayout.mcpRegister'),
    body: t('skillCatalog.mcpGroupDisableConfirm', { name: t('consoleLayout.mcpRegister') }),
    theme: 'warning',
    onConfirm: () => {
      if (confirmation !== dialog) return
      dialog.hide()
      confirmation = undefined
      void changeGroupEnabled(targets, false, current)
    },
    onClose: () => {
      dialog.hide()
      if (confirmation === dialog) confirmation = undefined
    },
  })
  confirmation = dialog
}

/** Replace the whitelist with the checkbox state; the server re-checks every name against the catalog. */
async function setToolEnabled(service: McpService, tool: McpServiceTool, enabled: boolean) {
  if (savingTools.value || enabled === tool.enabled) return
  const current = generation, previous = tools.value
  tools.value = tools.value.map((row) => row.tool_name === tool.tool_name ? { ...row, enabled } : row)
  savingTools.value = true
  error.value = ''
  try {
    await setEnabledMcpTools(props.tenantId, service.id, enabledToolNames(tools.value))
    if (current !== generation) return
  } catch (cause) {
    if (current !== generation) return
    tools.value = previous
    error.value = failure(cause, 'toolbox.mcp.actionFailed')
  } finally {
    if (current === generation) savingTools.value = false
  }
}

function setRisk(service: McpService, tool: McpServiceTool, value: unknown) {
  if (value !== '' && value !== 'read' && value !== 'write' && value !== 'destructive') return
  const next = value === '' ? null : value
  if (next === tool.explicit_risk) return
  const declaredRisk = tool.observed_risk || (tool.read_only_hint ? 'read' : 'write')
  const rank = { read: 0, write: 1, destructive: 2 } as const
  const downgrade = rank[next || declaredRisk] < rank[tool.effective_risk]
  if (!downgrade) { void savePolicy(service, tool, next, tool.require_approval); return }
  const dialog = DialogPlugin.confirm({
    header: t('toolbox.mcp.riskPolicy'), body: t('toolbox.mcp.riskDowngradeConfirm'),
    onConfirm: () => { dialog.hide(); void savePolicy(service, tool, next, tool.require_approval, true) },
    onClose: () => dialog.hide(),
  })
}

function setApproval(service: McpService, tool: McpServiceTool, enabled: boolean) {
  if (enabled !== tool.require_approval) void savePolicy(service, tool, tool.explicit_risk, enabled)
}

async function savePolicy(service: McpService, tool: McpServiceTool, risk: McpServiceTool['explicit_risk'], approval: boolean, confirmDowngrade = false) {
  if (policyBusyId.value) return
  const current = generation, key = `${service.id}:${tool.tool_name}`
  policyBusyId.value = key; error.value = ''
  try {
    const result = await setMcpToolPolicy(props.tenantId, service.id, tool.tool_name, {
      explicit_risk: risk, require_approval: approval, confirm_downgrade: confirmDowngrade,
    })
    if (current !== generation) return
    tools.value = tools.value.map(row => row.tool_name === tool.tool_name ? {
      ...row, explicit_risk: risk, effective_risk: result.effective_risk,
      require_approval: result.require_approval, pending_downgrade: result.pending_downgrade,
    } : row)
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.actionFailed')
  } finally { if (current === generation) policyBusyId.value = '' }
}

async function remove(service: McpService) {
  const current = generation
  error.value = ''
  try {
    await deleteMcpService(props.tenantId, service.id)
    if (current !== generation) return
    MessagePlugin.success(t('toolbox.mcp.deleted'))
    if (openTools.value === service.id) {
      openTools.value = ''
      tools.value = []
    }
    await load()
  } catch (cause) {
    if (current === generation) error.value = failure(cause, 'toolbox.mcp.actionFailed')
  }
}

watch([() => props.tenantId, () => props.canManage], async () => {
  const current = ++generation
  confirmation?.hide()
  confirmation = undefined
  services.value = []; tools.value = []; openTools.value = ''; error.value = ''; loading.value = false; batchBusy.value = false
  editing.value = null
  dialogVisible.value = false
  if (props.canManage === undefined) await loadPermissions(current)
  else isAdmin.value = props.canManage
  if (current === generation) void load()
}, { immediate: true })
onBeforeUnmount(() => { generation++; confirmation?.hide(); confirmation = undefined; dialogVisible.value = false })
</script>

<style scoped lang="less">
@import (reference) '@nexus-web/core/styles/provider-card.less';
.tbm { min-width: 0; }
.tbm-alert { margin-bottom: 8px; }
.tbm-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 8px; }
.tbm-head--compact { display: contents; }
.tbm-hint { margin: 0; font-size: var(--app-text-xs); color: var(--td-text-color-secondary); line-height: 1.5; }
.tool-group { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 12px; margin-top: 20px; }
.tool-group-header { grid-column: 1 / -1; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.tool-group-header > .t-switch { margin-left: auto; }
.tool-group h3 { display: flex; align-items: baseline; gap: 8px; margin: 0 0 8px; font-size: var(--app-text-md); }
.tool-group h3 span, .tool-row p, .tool-row small { color: var(--td-text-color-secondary); }
.tool-group h3 span, .tool-row small { font-size: var(--app-text-xs); font-weight: normal; }
.tool-row { .provider-card(); display: flex; flex-direction: column; padding: 14px 16px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); background: var(--td-bg-color-container); margin-bottom: 8px; }
.tool-row.disabled { opacity: .72; }
.tool-heading { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.tool-heading strong { overflow-wrap: anywhere; font-family: inherit; }
.spacer { flex: 1; }
.tool-row p { margin: 8px 0 4px; line-height: 1.5; overflow-wrap: anywhere; }
.tool-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; margin-top: auto; padding-top: 4px; }
.tbm-target { font-family: var(--app-font-family-mono); word-break: break-all; }
.tbm-actions { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.group-empty { grid-column: 1 / -1; padding: 14px 16px; border: 1px dashed var(--td-component-stroke); border-radius: var(--app-radius-md); color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.tbm-tools { margin-top: 10px; padding: 10px 0 0 12px; border-top: 1px solid var(--td-component-stroke); border-left: 2px solid var(--td-component-stroke); }
.tbm-tools-empty { margin: 0; font-size: var(--app-text-xs); color: var(--td-text-color-secondary); }
.tbm-tool { padding: 6px 0; }
.tbm-tool--off .tbm-tool-name { color: var(--td-text-color-secondary); }
.tbm-tool-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.tbm-tool-name { font-family: var(--app-font-family-mono); }
.tbm-tool-desc { margin: 2px 0 0 24px; font-size: var(--app-text-xs); color: var(--td-text-color-secondary); line-height: 1.5; }
.tbm-policy-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin: 6px 0 2px 24px; }
.tbm-policy-controls label { display: inline-flex; align-items: center; gap: 8px; color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }
.tbm-policy-controls label:first-child :deep(.t-select) { width: 132px; }
.tbm-approval-control { min-height: 32px; }
@media (max-width: 768px) {
  .tbm-head { flex-direction: column; align-items: stretch; }
}
</style>
