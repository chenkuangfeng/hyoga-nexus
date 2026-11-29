<script setup lang="ts">
/** 智能体维护者的渠道面板；权限、归属、企业策略和平台核验均以服务端为准。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { QRCode } from 'tdesign-vue-next'
import { useAuthStore } from '../stores/auth'
import { beginWechatBinding, createAgentChannel, deleteAgentChannel, disableAgentChannel, fetchChannelPolicy, fetchConnectionPermissions, fetchWecomApps, listAgentChannels, pollWechatBinding, issueChannelClaim, unbindChannelMember, type AgentChannel, type ChannelKind, type WecomAgentApp } from '../api/enterprise-connections'

const props = defineProps<{ tenantId: string; agentId: string; ownership: 'personal' | 'enterprise'; personalOnly?: boolean }>()
const { t, locale } = useI18n()
const zh = computed(() => locale.value.startsWith('zh'))
const label = (cn: string, en: string) => zh.value ? cn : en
const credentials = ref<Record<string, string>>({})
const claim = ref<{code: string; expires_at: string} | null>(null)
const claimChannel = ref('')
const shared = ref(false)
const qqGateway = ref(false)
const fields = computed(() => kind.value === 'wecom_bot' ? ['bot_id', 'secret'] : ['qq', 'dingtalk', 'feishu'].includes(kind.value) ? ['app_id', 'app_secret', ...(kind.value === 'feishu' ? ['verification_token', 'encrypt_key'] : [])] : [])
const fieldLabel = (field: string) => ({bot_id: 'Bot ID', secret: 'Secret', app_id: 'App ID / Client ID', app_secret: 'App Secret / Client Secret', verification_token: 'Verification Token', encrypt_key: 'Encrypt Key'}[field] || field)
const kindLabel = (value: string) => value === 'dingtalk' ? label('钉钉', 'DingTalk') : value === 'feishu' ? label('飞书', 'Feishu') : t(`connectionUi.kinds.${value}`)
const auth = useAuthStore()
const channels = ref<AgentChannel[]>([])
const unverified = ref<string[]>([])
const apps = ref<WecomAgentApp[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const ready = ref(false)
const externalAllowed = ref(false)
const name = ref('')
const appId = ref('')
const kind = ref<ChannelKind>('wechat')
const bindingId = ref('')
const qrContent = ref('')
const qrStatus = ref('wait')
let epoch = 0
let qrAttempt = 0
let timer: ReturnType<typeof setTimeout> | undefined
const availableKinds = computed<ChannelKind[]>(() => shared.value ? ['wecom_app', 'wecom_bot', 'dingtalk', 'feishu', 'qq'] : ['wechat', 'wecom_bot', 'dingtalk', 'feishu', 'qq'])
const appOptions = computed(() => apps.value.filter(app => app.purpose === 'agent' && app.nexus_agent_id === props.agentId && app.status === 'active').map(app => ({ label: app.name, value: app.id })))
const allowed = computed(() => ready.value && !unverified.value.includes(kind.value) && (kind.value === 'wecom_app' ? shared.value && !!appId.value : (shared.value || externalAllowed.value) && fields.value.every(field => !!credentials.value[field]?.trim())))
function message(reason: unknown): string { return reason instanceof Error && reason.message !== 'connection_response_invalid' ? reason.message : t('connectionUi.failed') }
function stopBinding() { qrAttempt++; if (timer) clearTimeout(timer); timer = undefined; bindingId.value = ''; qrContent.value = ''; qrStatus.value = 'wait' }
async function reload() {
  const current = ++epoch
  stopBinding(); channels.value = []; apps.value = []; ready.value = false; busy.value = false; error.value = ''; loading.value = true; name.value = ''; appId.value = ''
  if (props.personalOnly || props.ownership !== 'enterprise') shared.value = false
  kind.value = shared.value ? 'wecom_app' : 'wechat'
  credentials.value = {}; qqGateway.value = false; claim.value = null; claimChannel.value = ''
  const tenantId = props.tenantId, agentId = props.agentId
  try {
    const list = await listAgentChannels(tenantId, agentId)
    if (current !== epoch) return
    channels.value = list.items; unverified.value = list.unverified
    const [policy, permissions] = await Promise.all([fetchChannelPolicy(tenantId), fetchConnectionPermissions(tenantId)])
    if (current !== epoch) return
    const configured = props.ownership === 'enterprise' && permissions.includes('org:manage') ? await fetchWecomApps(tenantId) : []
    if (current !== epoch) return
    externalAllowed.value = policy.personal_external_channels; apps.value = configured; ready.value = true
  } catch (reason) { if (current === epoch) error.value = message(reason) }
  finally { if (current === epoch) loading.value = false }
}
async function create() {
  if (!allowed.value || busy.value) return
  const current = epoch, tenantId = props.tenantId, agentId = props.agentId
  busy.value = true; error.value = ''
  try {
    await createAgentChannel(tenantId, agentId, { kind: kind.value, personal_binding: !shared.value, config: fields.value.length ? { ...credentials.value, ...(kind.value === 'qq' ? { transport: qqGateway.value ? 'websocket' : 'webhook' } : {}) } : undefined, name: name.value.trim(), ...(kind.value === 'wecom_app' ? { wecom_app_id: appId.value } : {}) })
    if (current === epoch) await reload()
  } catch (reason) { if (current === epoch) error.value = message(reason) }
  finally { if (current === epoch) busy.value = false }
}
async function change(row: AgentChannel, remove: boolean) {
  if (busy.value || !channels.value.some(item => item.id === row.id)) return
  const current = epoch, tenantId = props.tenantId
  busy.value = true; error.value = ''
  try { await (remove ? deleteAgentChannel(tenantId, row.id) : disableAgentChannel(tenantId, row.id)); if (current === epoch) await reload() }
  catch (reason) { if (current === epoch) error.value = message(reason) }
  finally { if (current === epoch) busy.value = false }
}
async function bind(row: AgentChannel) {
  if (busy.value || row.kind !== 'wechat' || !channels.value.some(item => item.id === row.id) || row.owner_user_id !== auth.user?.id || !['binding', 'expired'].includes(row.status)) return
  stopBinding()
  const current = epoch, attempt = qrAttempt, tenantId = props.tenantId
  const live = () => current === epoch && attempt === qrAttempt && bindingId.value === row.id
  bindingId.value = row.id; busy.value = true; error.value = ''
  try {
    const content = await beginWechatBinding(tenantId, row.id)
    if (!live()) return
    qrContent.value = content
    const poll = async () => {
      if (!live()) return
      try {
        const result = await pollWechatBinding(tenantId, row.id)
        if (!live()) return
        qrStatus.value = result.status
        if (result.status === 'confirmed') { await reload(); return }
        if (result.status !== 'expired') timer = setTimeout(() => { void poll() }, 1500)
      } catch (reason) { if (live()) { error.value = message(reason); stopBinding() } }
    }
    timer = setTimeout(() => { void poll() }, 1500)
  } catch (reason) { if (live()) { error.value = message(reason); stopBinding() } }
  finally { if (current === epoch) busy.value = false }
}
function canManage(row: AgentChannel) { return row.owner_user_id === auth.user?.id || row.can_manage === true }
async function leave(row: AgentChannel) {
  if (busy.value) return
  const current = epoch
  busy.value = true; error.value = ''
  try { await unbindChannelMember(props.tenantId, row.id); if (current === epoch) await reload() }
  catch (reason) { if (current === epoch) error.value = message(reason) }
  finally { if (current === epoch) busy.value = false }
}
function callbackUrl(id: string, platform = 'feishu') { return `${typeof window === 'undefined' ? '' : window.location.origin}/api/v1/tenants/${encodeURIComponent(props.tenantId)}/channels/${encodeURIComponent(id)}/${platform}/callback` }
async function showClaim(row: AgentChannel) {
  if (busy.value || (row.personal_binding && row.owner_user_id !== auth.user?.id)) return
  const current = epoch
  busy.value = true; error.value = ''
  try { const value = await issueChannelClaim(props.tenantId, row.id); if (current === epoch) { claim.value = value; claimChannel.value = row.id } }
  catch (reason) { if (current === epoch) error.value = message(reason) }
  finally { if (current === epoch) busy.value = false }
}
watch(kind, () => { credentials.value = {} })
watch([() => props.tenantId, () => props.agentId, () => props.ownership, () => auth.user?.id], () => { void reload() }, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { epoch++; stopBinding(); credentials.value = {}; claim.value = null })
</script>

<template>
  <section class="connection-panel">
    <t-alert v-if="error" theme="error" :message="error" />
    <div class="connection-toolbar"><h2>{{ t('connectionUi.channels') }}</h2><t-button variant="outline" :loading="loading" @click="reload">{{ t('connectionUi.refresh') }}</t-button></div>
    <t-loading :loading="loading">
      <p v-if="!loading && !channels.length">{{ t('connectionUi.noChannels') }}</p>
      <article v-for="row in channels" :key="row.id" class="connection-card">
        <div><strong>{{ row.name }}</strong><p>{{ kindLabel(row.kind) }} · {{ t(`connectionUi.status.${row.status}`) }}</p><p>{{ row.personal_binding ? label('个人连接', 'Personal connection') : label('企业共享入口', 'Shared enterprise bot') }}<span v-if="row.member_bound"> · {{ label('本人已绑定', 'My account is bound') }}</span></p><p v-if="row.review_note">{{ row.review_note }}</p></div>
        <div class="connection-actions">
          <t-button v-if="row.kind !== 'wechat' && ((row.personal_binding && row.status === 'binding' && row.owner_user_id === auth.user?.id) || (!row.personal_binding && row.kind !== 'wecom_app' && row.status === 'active'))" :disabled="busy" @click="showClaim(row)">{{ row.member_bound ? label('重新绑定本人账号', 'Rebind my account') : label('获取绑定码', 'Get binding code') }}</t-button>
          <t-popconfirm v-if="!row.personal_binding && row.member_bound" :content="label('解除本人的账号绑定？聊天记录将保留。', 'Unbind your account? Conversation history will remain.')" @confirm="leave(row)"><t-button :disabled="busy" variant="outline">{{ label('解绑本人账号', 'Unbind my account') }}</t-button></t-popconfirm>
          <div v-if="['feishu', 'qq'].includes(row.kind)" class="callback-info">{{ label('事件回调地址', 'Event callback URL') }}: <code>{{ callbackUrl(row.id, row.kind) }}</code></div>
          <t-button v-if="row.kind === 'wechat' && ['binding', 'expired'].includes(row.status) && row.owner_user_id === auth.user?.id" :disabled="busy" @click="bind(row)">{{ t('connectionUi.bind') }}</t-button>
          <t-popconfirm v-if="canManage(row) && row.status !== 'disabled'" :content="t('connectionUi.disableConfirm')" @confirm="change(row, false)"><t-button :disabled="busy" variant="outline">{{ t('connectionUi.disable') }}</t-button></t-popconfirm>
          <t-popconfirm v-if="canManage(row)" :content="row.personal_binding ? t('connectionUi.deleteConfirm') : label('删除共享入口会断开所有成员的连接，聊天记录保留。继续？', 'Deleting this shared bot disconnects all members. Conversation history remains. Continue?')" @confirm="change(row, true)"><t-button :disabled="busy" variant="outline" theme="danger">{{ t('common.delete') }}</t-button></t-popconfirm>
        </div>
      </article>
    </t-loading>
    <t-checkbox v-if="props.ownership === 'enterprise' && !props.personalOnly" v-model="shared" @change="reload">{{ label('配置企业共享机器人入口', 'Configure a shared enterprise bot') }}</t-checkbox>
    <t-form class="connection-form" layout="vertical" :disabled="busy || loading" @submit="({ validateResult }: { validateResult: unknown }) => { if (validateResult === true) create() }">
      <t-form-item :label="t('connectionUi.kind')"><t-select v-model="kind" :options="availableKinds.map(value => ({ value, label: kindLabel(value), disabled: unverified.includes(value) }))" /></t-form-item>
      <t-alert v-if="!shared && ready && !externalAllowed" theme="warning" :message="t('connectionUi.policyBlocked')" />
      <t-alert v-if="shared && kind === 'wecom_app' && !appOptions.length" theme="info" :message="t('connectionUi.appRequired')" />
      <t-form-item v-if="kind === 'wecom_app'" :label="t('connectionUi.wecomApp')"><t-select v-model="appId" :options="appOptions" /></t-form-item>
      <t-form-item :label="t('connectionUi.name')"><t-input v-model="name" :maxlength="80" /></t-form-item>
      <t-form-item v-for="field in fields" :key="field" :label="fieldLabel(field)" :required-mark="true"><t-input v-model="credentials[field]" :type="field.includes('secret') || field === 'secret' || field === 'encrypt_key' || field === 'verification_token' ? 'password' : 'text'" autocomplete="off" :maxlength="2048" /></t-form-item>
      <t-form-item v-if="kind === 'qq'"><t-checkbox v-model="qqGateway">{{ label('使用兼容网关模式（需账号仍具备网关资格；默认使用 HTTPS 回调）', 'Use the compatibility gateway (requires platform eligibility; HTTPS callbacks are the default)') }}</t-checkbox></t-form-item>
      <t-alert theme="info" :message="(kind === 'feishu' || (kind === 'qq' && !qqGateway)) ? label('此平台需配置验签事件回调和可访问的 HTTPS 地址。仅支持文字私聊。', 'This platform requires signed event callbacks and a reachable HTTPS URL. Text direct messages only.') : label('仅支持文字私聊。微信扫码，其余平台创建后获取绑定码并私聊发送给机器人。', 'Text direct messages only. Scan for WeChat; send a binding code to other bots after creation.')" />
      <t-button type="submit" theme="primary" :disabled="!allowed" :loading="busy">{{ t('connectionUi.create') }}</t-button>
    </t-form>
    <t-dialog :visible="!!claim" :header="label('绑定本人账号', 'Bind your account')" :footer="false" @close="claim = null; claimChannel = ''">
      <p>{{ label('请在有效期内，将以下绑定码私聊发送给对应机器人。不要分享给他人。', 'Send this code in a direct message to the bot before it expires. Keep it private.') }}</p>
      <code>{{ claim?.code }}</code><p>{{ claim?.expires_at }}</p>
    </t-dialog>
    <t-dialog :visible="!!bindingId" :header="t('connectionUi.bind')" :footer="false" @close="stopBinding">
      <p>{{ t('connectionUi.bindHint') }}</p>
      <QRCode v-if="qrContent" :value="qrContent" :size="220" />
      <t-loading v-else :loading="true" />
      <p>{{ qrStatus === 'expired' ? t('connectionUi.qrExpired') : t('connectionUi.qrWaiting') }}</p>
    </t-dialog>
  </section>
</template>

<style scoped>
.connection-panel { display: grid; gap: 16px; }
.connection-toolbar,.connection-card,.connection-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.connection-toolbar,.connection-card { justify-content: space-between; }
.connection-card { padding: 16px; border: 1px solid var(--td-component-border); border-radius: var(--td-radius-default); }
.connection-form { max-width: 560px; }
.callback-info { overflow-wrap: anywhere; max-width: 100%; font-size: 12px; }
h2,p { margin: 8px 0; }
</style>
