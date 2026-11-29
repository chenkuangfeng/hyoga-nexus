import assert from 'node:assert/strict'
import test from 'node:test'
import { reactive, ref } from 'vue'
import { fixture, flush } from '../test-utils/vueFixture'

function setup(t: Parameters<typeof fixture>[0], policy = true, ownership: 'personal' | 'enterprise' = 'personal', personalOnly = true) {
  const f = fixture(t), auth = reactive({ user: { id: 'owner' } })
  const row = { id: 'channel', agent_id: 'agent', kind: 'wechat', status: 'binding', owner_user_id: 'owner', name: 'channel' }
  let creates = 0, polls = 0
  let resolvePoll: (value: unknown) => void = () => {}
  const api = {
    listAgentChannels: async () => ({ items: [row], unverified: [] }),
    fetchChannelPolicy: async () => ({ personal_external_channels: policy }),
    fetchConnectionPermissions: async () => [], fetchWecomApps: async () => [],
    createAgentChannel: async () => { creates++ },
    issueChannelClaim: async () => ({ code: 'one-time-code', expires_at: '2026-11-29T12:10:00Z' }),
    beginWechatBinding: async () => 'private-qr-content',
    pollWechatBinding: () => { polls++; return new Promise(resolve => { resolvePoll = resolve }) },
  }
  const mounted = f.component(new URL('./IMChannelPanel.vue', import.meta.url), {
    '../stores/auth': { useAuthStore: () => auth }, '../api/enterprise-connections': api,
    'vue-i18n': { useI18n: () => ({ t: (key: string) => key, locale: ref('zh-CN') }) }, 'tdesign-vue-next': { QRCode: {} },
  }, { tenantId: 'tenant', agentId: 'agent', ownership, personalOnly })
  return { ...mounted, auth, row, creates: () => creates, polls: () => polls, finishPoll: () => resolvePoll({ status: 'wait' }) }
}

test('企业策略关闭时不能创建，平台凭据未填写时不能创建机器人', async t => {
  const s = setup(t, false)
  await flush()
  assert.equal(s.vm.allowed, false)
  await s.vm.create()
  assert.equal(s.creates(), 0)
  s.vm.externalAllowed = true
  assert.equal(s.vm.allowed, true)
  s.vm.kind = 'qq'
  assert.equal(s.vm.allowed, false)
  await s.vm.create()
  assert.equal(s.creates(), 0)
  s.vm.credentials = { app_id: 'app', app_secret: 'secret' }
  assert.equal(s.vm.allowed, true)
})

test('二维码只允许所有者绑定；切换账号清空内容并忽略在途轮询', async t => {
  const s = setup(t)
  await flush()
  await s.vm.bind({ ...s.row, owner_user_id: 'other' })
  assert.equal(s.vm.qrContent, '')
  await s.vm.bind(s.row)
  assert.equal(s.vm.qrContent, 'private-qr-content')
  t.mock.timers.tick(1500)
  assert.equal(s.polls(), 1)
  s.auth.user = { id: 'other' }
  assert.equal(s.vm.qrContent, '')
  s.finishPoll()
  await flush()
  t.mock.timers.tick(5000)
  assert.equal(s.polls(), 1)
})

test('关闭绑定弹窗和卸载面板均停止轮询', async t => {
  const s = setup(t)
  await flush()
  await s.vm.bind(s.row)
  s.vm.stopBinding()
  t.mock.timers.tick(5000)
  assert.equal(s.polls(), 0)
  await s.vm.bind(s.row)
  s.close()
  assert.equal(s.vm.qrContent, '')
  t.mock.timers.tick(5000)
  assert.equal(s.polls(), 0)
})


test('普通用户可给企业共享智能体绑定个人入口，切换账号清除认领码和凭据', async t => {
  const s = setup(t, true, 'enterprise')
  await flush()
  assert.equal(s.vm.shared, false)
  assert.equal(s.vm.allowed, true)
  s.vm.kind = 'dingtalk'
  await flush()
  s.vm.credentials = { app_id: 'app', app_secret: 'secret' }
  assert.equal(s.vm.allowed, true)
  await s.vm.showClaim({ ...s.row, kind: 'dingtalk', personal_binding: true })
  assert.equal(s.vm.claim.code, 'one-time-code')
  s.auth.user = { id: 'other' }
  assert.equal(s.vm.claim, null)
  assert.equal(Object.keys(s.vm.credentials).length, 0)
})


test('普通使用者可加入管理员配置的共享入口而不提交机器人凭据', async t => {
  const s = setup(t, true, 'enterprise')
  await flush()
  await s.vm.showClaim({ ...s.row, kind: 'dingtalk', owner_user_id: 'admin', personal_binding: false, status: 'active' })
  assert.equal(s.vm.claim.code, 'one-time-code')
  assert.equal(Object.keys(s.vm.credentials).length, 0)
})


test('维护者可配置共享钉钉入口，不要求登记企业微信应用', async t => {
  const s = setup(t, true, 'enterprise', false)
  await flush()
  s.vm.shared = true
  await s.vm.reload()
  s.vm.kind = 'dingtalk'
  await flush()
  s.vm.credentials = { app_id: 'shared-app', app_secret: 'secret' }
  assert.equal(s.vm.allowed, true)
  await s.vm.create()
  assert.equal(s.creates(), 1)
})
