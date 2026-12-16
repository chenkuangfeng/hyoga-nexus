<script setup lang="ts">
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
/** 企业 MCP 只读工具端点管理；令牌仅在签发后的当前页面内存中短暂保存。 */
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin, type FormInstanceFunctions } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { copyWithToast } from '@nexus-web/core/utils/clipboard'
import { getApiBaseUrl } from '@nexus-web/core/utils/api-base'
import {
  createEndpoint, deleteEndpoint, ENDPOINT_TOOLS, listEndpointKnowledge, listEndpoints,
  revokeEndpointToken, rotateEndpointToken, updateEndpoint,
  type Endpoint, type EndpointInput, type KnowledgeChoice,
} from '@nexus-web/core/api/enterprise-connections'
import { useEnterpriseContext } from '../../stores/context'

const { t } = useI18n(), auth = useAuthStore(), context = useEnterpriseContext()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.can('tools:manage'))
const endpoints = ref<Endpoint[]>([]), bases = ref<KnowledgeChoice[]>([])
const loading = ref(false), busy = ref(false), ready = ref(false), error = ref('')
const editorOpen = ref(false), editingId = ref(''), freshToken = ref('')
const connecting = ref(false)
const selected = computed(() => endpoints.value.find(row => row.id === editingId.value))
const endpointForm = ref<FormInstanceFunctions<EndpointInput>>()
const form = reactive<EndpointInput>({ name: '', description: '', tool_allowlist: [], kb_ids: [] })
let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined
// 目录是唯一的可选工具来源，新增工具必须明确所属分组。
const groupByTool: Record<typeof ENDPOINT_TOOLS[number], string> = {
  find_chunks: 'knowledge', document_outline: 'knowledge', query_knowledge_graph: 'knowledge',
  search_knowledge: 'knowledge', read_document: 'knowledge', list_documents: 'knowledge',
  web_search: 'web', web_fetch: 'web', load_skill: 'skills', read_skill_file: 'skills',
  search_skills: 'skills', read_memory: 'memory', search_memory: 'memory',
  search_conversations: 'history', read_conversation: 'history',
}
const groups = [...new Set(Object.values(groupByTool))].map(name => ({
  name, tools: ENDPOINT_TOOLS.filter(tool => groupByTool[tool] === name),
}))
function toggleTools(tools: readonly string[], checked: boolean) {
  if (busy.value) return
  const retained = form.tool_allowlist.filter(name => !tools.includes(name))
  form.tool_allowlist = checked ? [...retained, ...tools] : retained
}
const knowledgeOptions = computed(() => bases.value.map(base => ({ value: base.id, label: base.name })))
const rules = computed(() => ({ name: [
  { required: true, message: t('connectionUi.nameRequired'), type: 'error' as const },
  { pattern: /^[a-z0-9-]{1,64}$/, message: t('connectionUi.endpointNameHint'), type: 'error' as const },
] }))
const publicApiBase = computed(() => {
  const base = getApiBaseUrl().trim().replace(/\/+$/, '')
  const path = `${base}/api/v1`, origin = typeof window === 'undefined' ? '' : window.location.origin
  return origin && origin !== 'null' ? new URL(path, origin).href : path
})
function endpointUrl(row: Endpoint) {
  const base = publicApiBase.value.replace(/\/+$/, '').replace(/\/api\/v1$/, '')
  return `${base}/mcp/${encodeURIComponent(row.id)}`
}
const client = ref('HTTP JSON')
const tokenSnippet = computed(() => {
  if (!selected.value) return ''
  const slug = selected.value.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
  const key = slug ? `nexus-${slug}` : `nexus-${selected.value.id.replace(/[^a-z0-9]/gi, '').slice(0, 8).toLowerCase()}`
  const url = endpointUrl(selected.value)
  // 终端历史和桥接进程参数可能长期保留，仅 HTTP 配置直接填入本次令牌。
  if (client.value === 'Claude Code') {
    return `claude mcp add --transport http ${key} '${url.replaceAll("'", "'\\''")}' --header "Authorization: Bearer <TOKEN>"`
  }
  const config = client.value === 'stdio'
    ? { command: 'npx', args: ['-y', 'mcp-remote', url, '--header', 'Authorization: Bearer <TOKEN>'] }
    : { url, headers: { Authorization: `Bearer ${freshToken.value || '<TOKEN>'}` } }
  return JSON.stringify({ mcpServers: { [key]: config } }, null, 2)
})
function current(currentEpoch: number, scope: string, user: string, revision: number) {
  return currentEpoch === epoch && scope === tenant.value && user === String(auth.user?.id || '') && revision === context.revision && canManage.value
}
const connectionFields = computed(() => selected.value ? [
  ...(freshToken.value ? [{ label: t('adminConnections.token'), value: freshToken.value }] : []),
  { label: 'URL', value: endpointUrl(selected.value) },
  { label: client.value, value: tokenSnippet.value },
] : [])

function closeEditor() {
  freshToken.value = ''; connecting.value = false
  editorOpen.value = false; editingId.value = ''
  Object.assign(form, { name: '', description: '', tool_allowlist: [], kb_ids: [] })
}
function invalidate() {
  epoch++; confirmation?.hide(); confirmation = undefined
  endpoints.value = []; bases.value = []; ready.value = false; loading.value = false; busy.value = false; error.value = ''
  closeEditor()
}
async function load() {
  invalidate()
  if (!canManage.value || !tenant.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  loading.value = true
  try {
    const [rows, knowledge] = await Promise.all([listEndpoints(scope, true), listEndpointKnowledge(scope, true)])
    if (!current(request, scope, user, revision)) return
    endpoints.value = rows; bases.value = knowledge; ready.value = true
  } catch { if (current(request, scope, user, revision)) error.value = t('connectionUi.failed') }
  finally { if (current(request, scope, user, revision)) loading.value = false }
}
function openEditor(row?: Endpoint) {
  if (!canManage.value || !ready.value || busy.value || (row && !endpoints.value.some(item => item.id === row.id))) return
  showDrawer(row)
}
/** 签发成功时仍处于提交中，直接用服务端返回的端点切换步骤。 */
function showDrawer(row?: Endpoint, connect = false, token = '') {
  client.value = 'HTTP JSON'
  connecting.value = connect
  freshToken.value = token
  editingId.value = row?.id || ''
  Object.assign(form, { name: row?.name || '', description: row?.description || '', tool_allowlist: [...(row?.tool_allowlist || [])], kb_ids: [...(row?.kb_ids || [])] })
  editorOpen.value = true; error.value = ''
}
async function save({ validateResult }: { validateResult: unknown }) {
  if (validateResult !== true || !ready.value || !canManage.value || busy.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision, id = editingId.value
  const input = { name: form.name.trim(), description: form.description, tool_allowlist: [...form.tool_allowlist], kb_ids: [...form.kb_ids] }
  busy.value = true; error.value = ''
  try {
    if (id) {
      const updated = await updateEndpoint(scope, id, input, true)
      if (!current(request, scope, user, revision)) return
      endpoints.value = endpoints.value.map(row => row.id === id ? updated : row); closeEditor()
      void MessagePlugin.success(t('adminConnections.saved'))
    } else {
      const result = await createEndpoint(scope, input, true)
      if (!current(request, scope, user, revision)) return
      endpoints.value = [result.endpoint, ...endpoints.value]
      showDrawer(result.endpoint, true, result.token)
    }
  } catch { if (current(request, scope, user, revision)) error.value = t('connectionUi.failed') }
  finally { if (current(request, scope, user, revision)) busy.value = false }
}
function menuOptions(row: Endpoint) {
  return [
    { content: t('adminConnections.connect'), value: 'connect' },
    { content: t('common.edit'), value: 'edit' },
    { content: t(row.enabled ? 'common.off' : 'common.on'), value: 'toggle' },
    ...['rotate', 'revoke', 'delete'].map(value => ({ content: t(`connectionUi.endpointActions.${value}`), value })),
  ]
}
function handleMenu({ value }: { value?: string | number }, row: Endpoint) {
  if (busy.value || !canManage.value || !endpoints.value.includes(row)) return
  if (value === 'connect') showDrawer(row, true)
  else if (value === 'edit') openEditor(row)
  else if (value === 'toggle' || value === 'rotate' || value === 'revoke' || value === 'delete') confirmAction(row, value)
}
function confirmAction(row: Endpoint, operation: 'rotate' | 'revoke' | 'delete' | 'toggle') {
  if (!ready.value || !canManage.value || busy.value || confirmation || !endpoints.value.some(item => item.id === row.id)) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  const dialog = DialogPlugin.confirm({
    header: `${t(`connectionUi.endpointActions.${operation}`)} · ${row.name}`, body: t(`connectionUi.endpointConfirm.${operation}`),
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (!current(request, scope, user, revision) || busy.value) return
      busy.value = true; error.value = ''
      try {
        if (operation === 'rotate') {
          const result = await rotateEndpointToken(scope, row.id, true)
          if (!current(request, scope, user, revision)) return
          endpoints.value = endpoints.value.map(item => item.id === row.id ? result.endpoint : item)
          showDrawer(result.endpoint, true, result.token)
        } else if (operation === 'revoke') {
          await revokeEndpointToken(scope, row.id, true)
          if (!current(request, scope, user, revision)) return
          void MessagePlugin.success(t('adminConnections.tokenRevoked'))
        } else if (operation === 'delete') {
          await deleteEndpoint(scope, row.id, true)
          if (!current(request, scope, user, revision)) return
          endpoints.value = endpoints.value.filter(item => item.id !== row.id)
          void MessagePlugin.success(t('adminConnections.deleted'))
        } else {
          const updated = await updateEndpoint(scope, row.id, { enabled: !row.enabled }, true)
          if (!current(request, scope, user, revision)) return
          endpoints.value = endpoints.value.map(item => item.id === row.id ? updated : item)
        }
      } catch { if (current(request, scope, user, revision)) error.value = t('connectionUi.failed') }
      finally { if (current(request, scope, user, revision)) busy.value = false }
    },
    onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
watch([tenant, () => auth.user?.id, () => context.revision, canManage], () => { void load() }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { invalidate() })
</script>

<template>
  <section class="endpoints-page">
    <header class="section-header"><div><h2>{{ t('consoleLayout.mcpPublish') }}</h2><p>{{ t('adminConnections.description') }}</p></div><div class="actions"><t-button variant="outline" :loading="loading" :disabled="busy" @click="load">{{ t('connectionUi.refresh') }}</t-button></div></header>
    <t-alert v-if="!canManage" theme="info" :message="t('adminConsole.denied')" />
    <template v-else>
      <t-alert v-if="error && !editorOpen" theme="error" :message="error" />
      <div v-if="ready" class="channels-header">
        <span class="channels-title">{{ t('connectionUi.endpoints') }}</span>
        <span class="channels-count">{{ endpoints.length }}</span>
      </div>
      <t-loading :loading="loading" size="small" class="channels-loading-wrap">
        <div v-if="ready" class="channel-grid">
          <article v-for="row in endpoints" :key="row.id" class="channel-card channel-card--clickable" role="button" tabindex="0" @click="!busy && openEditor(row)" @keydown.enter.self.prevent="!busy && openEditor(row)" @keydown.space.self.prevent="!busy && openEditor(row)">
            <div class="channel-card__badge"><t-icon name="tools" size="22px" /></div><div class="channel-card__body"><div class="channel-card__header"><h3 class="channel-card__title">{{ row.name }}</h3><t-tag v-if="!row.enabled" theme="warning">{{ t('connectionUi.status.disabled') }}</t-tag></div><span class="channel-card__agent-name">{{ t('adminConnections.allowedTools', { count: row.tool_allowlist.length }) }} · {{ row.kb_ids.length ? t('adminConnections.selectedKnowledge', { count: row.kb_ids.length }) : t('adminConnections.allKnowledge') }}</span></div>
            <div class="channel-card__actions" @click.stop @keydown.stop>
              <t-dropdown trigger="click" placement="bottom-right" :options="menuOptions(row)" :disabled="busy" @click="handleMenu($event, row)">
                <t-button variant="text" shape="square" :aria-label="t('common.expand')"><t-icon name="ellipsis" /></t-button>
              </t-dropdown>
              <t-button variant="text" shape="square" :aria-label="t('common.copy') + ' URL'" @click="copyWithToast(endpointUrl(row), 'common.copied')">
                <t-icon name="copy" />
              </t-button>
            </div>
          </article>
          <button type="button" class="channel-card channel-card--add" :disabled="busy" @click="openEditor()"><span class="channel-card__badge"><t-icon name="add" /></span><span class="channel-card__title">{{ t('connectionUi.create') }}</span></button>
        </div>
      </t-loading>
    </template>
    <SettingDrawer :visible="editorOpen" :title="connecting && selected ? selected.name : t(editingId ? 'adminConnections.editTitle' : 'adminConnections.createTitle')" icon="tools" width="600px"
      :confirm-loading="busy" :cancel-disabled="busy" :close-btn="!busy" :close-on-overlay-click="!busy && !freshToken"
      :close-on-esc-keydown="!busy" @confirm="endpointForm?.submit()"
      @update:visible="(value: boolean) => { if (!value && !busy) closeEditor() }">
      <template v-if="error" #footer-extra><t-alert theme="error" :message="error" /></template>
      <template v-if="connecting" #footer-right>
        <t-button variant="outline" @click="connecting = false">{{ t('adminConnections.settings') }}</t-button>
        <t-button theme="primary" @click="closeEditor">{{ t('common.close') }}</t-button>
      </template>
      <div class="im-steps">
        <button v-for="(label, index) in [t('adminConnections.settings'), t('adminConnections.connect')]" :key="index"
          type="button" class="im-step" :class="{ active: index === Number(connecting), done: connecting && !index }"
          :aria-current="index === Number(connecting) ? 'step' : undefined"
          :disabled="busy || (index === 1 && !selected)" @click="connecting = index === 1">
          <span class="im-step-num">{{ index + 1 }}</span><span class="im-step-title">{{ label }}</span>
        </button>
      </div>
      <section v-if="connecting && selected" class="setting-drawer__section">
        <t-alert v-if="freshToken" theme="warning" :message="t('connectionUi.tokenOnce')" />
        <p v-else class="field-hint">{{ t('adminConnections.placeholderHint') }}</p>
        <div v-for="field in connectionFields" :key="field.label">
          <template v-if="field.label === client">
            <t-tabs v-model="client" size="medium">
              <t-tab-panel v-for="kind in ['HTTP JSON', 'Claude Code', 'stdio']" :key="kind" :value="kind" :label="kind" />
            </t-tabs>
            <p v-if="freshToken && client !== 'HTTP JSON'" class="field-hint">{{ t('adminConnections.placeholderHint') }}</p>
          </template>
          <h4 v-else class="setting-drawer__section-title">{{ field.label }}</h4>
          <div class="code-toolbar">
            <pre class="token-snippet">{{ field.value }}</pre>
            <t-button variant="text" shape="square" :aria-label="t('common.copy') + ' ' + field.label"
              @click="copyWithToast(field.value, 'common.copied')"><t-icon name="copy" /></t-button>
          </div>
        </div>
      </section>
      <t-form v-else-if="editorOpen" ref="endpointForm" :data="form" :rules="rules" :disabled="busy" layout="vertical" @submit="save">
        <section class="setting-drawer__section">
        <t-form-item name="name" :help="t('connectionUi.endpointNameHint')" :label="t('connectionUi.name')"><t-input v-model="form.name" :maxlength="64" /></t-form-item>
        <t-form-item :label="t('connectionUi.description')"><t-textarea v-model="form.description" :maxlength="4000" /></t-form-item>
        </section>
        <section class="setting-drawer__section">
        <t-form-item :label="t('connectionUi.knowledge')"><t-select v-model="form.kb_ids" :options="knowledgeOptions" multiple filterable /></t-form-item>
        <p class="field-hint">{{ t('connectionUi.knowledgeScope') }}</p>
        </section>
        <section class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('connectionUi.tools') }} · {{ form.tool_allowlist.length }}</h4>
          <div v-for="group in groups" :key="group.name" class="tool-group">
            <t-checkbox :checked="group.tools.every(name => form.tool_allowlist.includes(name))"
              :indeterminate="group.tools.some(name => form.tool_allowlist.includes(name)) && !group.tools.every(name => form.tool_allowlist.includes(name))"
              @change="toggleTools(group.tools, $event)">
              <strong>{{ group.name === 'history' ? t('adminConnections.history') : t('nexusAgent.toolGroups.' + group.name) }}</strong>
            </t-checkbox>
            <div v-for="name in group.tools" :key="name" class="tool-item">
              <t-checkbox :checked="form.tool_allowlist.includes(name)" @change="toggleTools([name], $event)">
                {{ t('toolUi.tools.' + name + '.label') }} <code>{{ name }}</code>
              </t-checkbox>
              <p class="field-hint">{{ t('toolUi.tools.' + name + '.desc') }}</p>
            </div>
          </div>
        </section>
      </t-form>
    </SettingDrawer>
  </section>
</template>

<style scoped lang="less">
@import '@nexus-web/core/styles/channel-panel-list.less';
@import '../agents/ChannelWizard.reference.less';
.im-step { background: transparent; border: none; cursor: pointer; padding: 6px 0; }
.im-step:disabled { cursor: default; }
@media (pointer: coarse) {
  .channel-card--clickable .channel-card__actions:not(.channel-card__actions--spacer) { opacity: 1; pointer-events: auto; }
}
.tool-group { margin-top: 12px; padding: 10px 12px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); }
.tool-item { margin-top: 8px; }
.tool-item .field-hint { margin: 2px 0 0 24px; font-size: var(--app-text-sm); }
.tool-item code { margin-left: 6px; font-size: var(--app-text-xs); overflow-wrap: anywhere; color: var(--td-text-color-secondary); }
.code-toolbar { display: flex; align-items: flex-start; background: var(--td-bg-color-container-hover); border-radius: var(--app-radius-md); }
.endpoints-page { min-width: 0; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
h3 { margin: 0; overflow-wrap: anywhere; font-size: var(--app-text-lg); }
.token-snippet { flex: 1; min-width: 0; margin: 0; max-height: min(60vh, 600px); overflow: auto; padding: 14px; border-radius: var(--app-radius-md); background: var(--td-bg-color-container-hover); white-space: pre-wrap; overflow-wrap: anywhere; }
.field-hint { color: var(--td-text-color-secondary); line-height: 1.5; }
</style>
