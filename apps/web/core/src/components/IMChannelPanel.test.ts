import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive, ref } from 'vue'
import { fixture, flush } from '../test-utils/vueFixture'
function setup(t: Parameters<typeof fixture>[0], scope = 'personal', policy = true) {
  const f = fixture(t), auth = reactive({user: {id: 'owner'}}), calls: Array<Record<string, unknown>> = []
  const row = {id: 'channel', agent_id: 'agent', kind: 'wechat', status: 'binding', personal_binding: true, owner_user_id: 'owner', name: 'channel', bound: false, config: {}}
  let polls = 0, resolvePoll: (value: unknown) => void = () => {}
  const api = {listEnterpriseChannels: async () => [], listChannelAgentNames: async () => [{id: 'agent', name: 'Shared agent', ownership: 'enterprise', canMaintainPublished: true}], listEndpointKnowledge: async () => [], fetchChannelPolicy: async () => ({personal_external_channels: policy}), fetchConnectionPermissions: async () => ['enterprise_agents:manage'], createAgentChannel: async (_tenant: string, _agent: string, input: Record<string, unknown>) => { calls.push(input); return row }, beginWechatBinding: async () => 'private-qr-content', pollWechatBinding: () => { polls++; return new Promise(resolve => { resolvePoll = resolve }) }, issueChannelClaim: async () => ({code: 'private-code', expires_at: 'expiry'})}
  const deps: Record<string, unknown> = {'../stores/auth': {useAuthStore: () => auth}, '../api/enterprise-connections': api, '../api/im-connections': {PERSONAL_IM_KINDS: ['wechat', 'qq', 'telegram'], ENTERPRISE_IM_KINDS: ['wecom_app', 'wecom_bot', 'dingtalk', 'feishu', 'lark', 'slack', 'mattermost', 'yunzhijia'], listMyIMConnections: async () => ({enterprise: [], personal: [row]})}, '../api/nexus-agents': {listNexusAgents: async () => [{id: 'agent', name: 'Shared agent', ownership: 'enterprise', status: 'active'}]}, './settings/SettingDrawer.vue': {}, './IntegrationsAgentFilter.vue': {}, 'vue-i18n': {useI18n: () => ({t: (key: string) => key, locale: ref('zh-CN')})}, 'tdesign-vue-next': {MessagePlugin: {success() {}}, QRCode: {}}}
  for (const [name, ext] of Object.entries({wecom: 'svg', feishu: 'svg', lark: 'svg', slack: 'svg', telegram: 'svg', dingtalk: 'svg', mattermost: 'svg', wechat: 'svg', qqbot: 'png', yunzhijia: 'svg'})) deps[`../assets/img/im/${name}.${ext}`] = `${name}.${ext}`
  return {...f.component(new URL('./IMConnectionManager.vue', import.meta.url), deps, {tenantId: 'tenant', scope}), auth, row, calls, api, polls: () => polls, finishPoll: () => resolvePoll({status: 'wait'})}
}
test('个人端只提供个人渠道；策略关闭禁止个人创建', async t => { const s = setup(t, 'personal', false); await flush(); assert.deepEqual(Array.from(s.vm.platformOptions, (option: {value: string}) => option.value), ['telegram', 'wechat', 'qqbot']); assert.equal(s.vm.editable, false); s.vm.openCreate(); assert.equal(s.vm.showCreateDialog, false) })
test('个人与企业入口只展示各自渠道且要求选择智能体', async t => {
  const platforms: Record<string, string[]> = {}
  for (const scope of ['personal', 'enterprise']) await t.test(scope, async sub => {
    const s = setup(sub, scope); await flush()
    platforms[scope] = Array.from(s.vm.platformOptions, (option: {value: string}) => option.value)
    s.vm.openCreate()
    assert.equal(s.vm.formData.target_agent_id, '')
    await s.vm.handleDrawerConfirm()
    assert.equal(s.vm.wizardStep, 0)
    assert.equal(s.vm.error, 'integrations.selectAgentPlaceholder')
    s.vm.formData.target_agent_id = 'agent'
    if (scope === 'enterprise') {
      s.vm.formData.platform = 'dingtalk'; s.vm.onPlatformChange('dingtalk')
      s.vm.formData.credentials.client_id = 'app'; s.vm.formData.credentials.client_secret = 'secret'
    } else {
      s.vm.formData.platform = 'telegram'; s.vm.onPlatformChange('telegram')
      s.vm.formData.credentials.bot_token = 'private-token'
    }
    s.vm.wizardStep = 3; await s.vm.handleDrawerConfirm()
    assert.equal(s.calls.length, 1)
    assert.equal(s.calls[0].personal_binding, scope === 'personal')
    assert.equal(s.calls[0].kind, scope === 'personal' ? 'telegram' : 'dingtalk')
    assert.equal(s.vm.saving, false)
  })
  assert.deepEqual(platforms.enterprise, ['wecom', 'feishu', 'lark', 'slack', 'dingtalk', 'mattermost', 'yunzhijia'])
  assert.deepEqual(platforms.personal.filter(value => platforms.enterprise.includes(value)), [])
})
test('企业机器人只读区允许自行绑定，不允许创建', async t => { const s = setup(t, 'available'); await flush(); assert.equal(s.vm.editable, false); await s.vm.showClaim(s.row); assert.equal(s.vm.claim.code, 'private-code'); s.vm.openCreate(); assert.equal(s.vm.showCreateDialog, false) })
test('切换账号清空秘密和绑定码并停止旧二维码轮询', async t => { const s = setup(t); await flush(); s.vm.openDrawer({...s.row, platform: 'wechat', enabled: true}); await s.vm.startWeChatBinding(); t.mock.timers.tick(1500); assert.equal(s.polls(), 1); await s.vm.showClaim(s.row); s.vm.formData.credentials.app_secret = 'secret'; s.auth.user = {id: 'other'}; s.finishPoll(); await flush(); assert.equal(s.vm.claim, null); assert.equal(s.vm.wechatQRContent, ''); assert.equal(s.vm.formData.credentials.app_secret, ''); t.mock.timers.tick(5000); assert.equal(s.polls(), 1) })

test('旧跨分类连接仅在编辑时保留平台，秘密字段仍为空', async t => {
  const s = setup(t, 'personal')
  await flush()
  s.vm.openDrawer({...s.row, kind: 'feishu', platform: 'feishu', mode: 'websocket', enabled: true, config: {app_id: 'legacy-app'}})
  assert.equal(s.vm.formData.credentials.app_id, 'legacy-app')
  assert.equal(s.vm.formData.credentials.app_secret, '')
  assert.equal(s.vm.platformOptions.some((option: {value: string}) => option.value === 'feishu'), true)
  s.vm.resetForm()
  s.vm.openCreate()
  assert.equal(s.vm.platformOptions.some((option: {value: string}) => option.value === 'feishu'), false)
})

test('领取绑定码期间阻止重复请求，重置后不展示迟到的绑定码', async t => {
  const s = setup(t, 'available'); await flush()
  let resolve: (value: {code: string; expires_at: string}) => void = () => {}
  let calls = 0
  s.api.issueChannelClaim = () => { calls++; return new Promise(done => { resolve = done }) }
  const pending = s.vm.showClaim(s.row)
  assert.equal(s.vm.claimLoading, s.row.id)
  await s.vm.showClaim(s.row)
  assert.equal(calls, 1)
  s.vm.resetForm()
  resolve({code: 'expired-context-code', expires_at: 'expiry'})
  await pending
  assert.equal(s.vm.claim, null)
  assert.equal(s.vm.claimLoading, null)
})

test('已绑定或已过期微信渠道点击重新绑定切换展示二维码，确认后恢复已绑定并更新列表', async t => {
  const s = setup(t, 'personal'); await flush()
  const activeRow = {...s.row, status: 'active', bound: true, platform: 'wechat', enabled: true}
  const expiredRow = {...s.row, status: 'expired', bound: true, platform: 'wechat', enabled: true}

  // 过期渠道即使保留了 bound_external_id 也不应误报为已绑定
  s.vm.openDrawer(expiredRow)
  assert.equal(s.vm.wechatBound, false)

  // 已激活微信渠道初始显示已绑定，点击重新绑定后必须切到二维码视图
  s.vm.openDrawer(activeRow)
  assert.equal(s.vm.wechatBound, true)
  let resolvePoll: (value: unknown) => void = () => {}
  s.api.pollWechatBinding = () => new Promise(done => { resolvePoll = done })
  await s.vm.startWeChatBinding()
  assert.equal(s.vm.wechatQRContent, 'private-qr-content')
  assert.equal(s.vm.wechatBound, false, 'QR code must replace the bound-status banner during rebind')

  // 扫码确认后清空二维码、恢复已绑定状态并刷新列表行
  t.mock.timers.tick(1500)
  resolvePoll({status: 'confirmed', channel: {...s.row, status: 'active', bound: true}})
  await flush()
  assert.equal(s.vm.wechatQRContent, '')
  assert.equal(s.vm.wechatBound, true)
  assert.equal(s.vm.rows[0].status, 'active')
})
