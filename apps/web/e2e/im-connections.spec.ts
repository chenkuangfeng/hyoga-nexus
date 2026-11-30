import { test, expect, expectResponsive } from './fixtures'

test('普通员工可选择共享智能体并配置自己的 IM 连接', async ({ page, api }) => {
  await api.signIn()
  api.handle(request => {
    const path = new URL(request.url()).pathname
    const boot: Record<string, unknown> = {
      '/api/v1/tenants/a/knowledge/bases': { items: [] }, '/api/v1/tenants/a/knowledge/shared-bases': { items: [] },
      '/api/v1/tenants/a/agents': [{ id: 'shared', tenant_id: 'a', name: '共享助手', ownership: 'enterprise', status: 'published', published_version_id: 'v1', can_maintain: false }],
      '/api/v1/tenants/a/me/channels': {enterprise: [], personal: []},
      '/api/v1/tenants/a/admin/policy': { personal_external_channels: true },
      '/api/v1/tenants/a/me/permissions': { apis: [] },
      '/api/v1/agents': { data: [] }, '/api/v1/shared-agents': { success: true, data: [] },
      '/api/v1/tenants/a/model-settings': { providers: [], defaults: {}, can_manage_tenant: false },
      '/api/v1/web-search-providers': { data: [] }, '/api/v1/tenants/a/sessions': [],
      '/api/v1/shared-spaces': [], '/api/v1/me/invitations/pending-count': { count: 0 },
    }
    if (request.method() === 'GET' && path in boot) return { body: boot[path] }
    if (path === '/api/v1/system/capabilities') return { body: { data: { capabilities: {}, edition: 'community' } } }
  })
  await page.goto('/platform/settings?section=im-connections')
  await expect(page.getByText('企业机器人', {exact: true})).toBeVisible()
  await expect(page.getByText('我的机器人', {exact: true})).toBeVisible()
  await expect(page.locator('.channels-description')).toHaveCount(2)
  await expect(page.getByText('integrations.boundAgent', {exact: true})).toHaveCount(0)
  await page.locator('.channel-card--add').click()
  const drawer = page.locator('.setting-drawer:visible')
  await expect(drawer.getByText('绑定智能体', {exact: true})).toBeVisible()
  await expect(drawer.getByPlaceholder('请选择一个智能体', {exact: true})).toBeVisible()
  await drawer.locator('.agent-field-row .t-select').click()
  await page.locator('.t-select-option:visible').filter({hasText: '共享助手'}).click()
  await expect(drawer.locator('.im-step')).toHaveText(['1基本信息', '2连接设置', '3文件存储', '4平台凭证'])
  await drawer.locator('.im-platform-select').click()
  await expect(page.locator('.t-select-option:visible')).toHaveCount(3)
  await page.locator('.t-select-option:visible').filter({hasText: 'Telegram'}).click()
  const next = drawer.getByRole('button', {name: '下一步', exact: true})
  for (let step = 0; step < 3; step++) await next.click()
  await expect(drawer.getByText('Bot Token', {exact: true})).toBeVisible()
  await expect(drawer.locator('input[type="password"]')).toBeVisible()
  await expectResponsive(page)
})

test('个人 IM 绑定弹窗展示机器人、可读有效期和复制步骤，并适配窄屏', async ({ page, api }) => {
  await api.signIn()
  let copied = ''
  await page.exposeFunction('captureBindingCode', (value: string) => { copied = value })
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
      writeText: (value: string) => Reflect.get(window, 'captureBindingCode')(value),
    } })
  })
  api.handle(request => {
    const path = new URL(request.url()).pathname
    const boot: Record<string, unknown> = {
      '/api/v1/tenants/a/knowledge/bases': {items: []}, '/api/v1/tenants/a/knowledge/shared-bases': {items: []},
      '/api/v1/tenants/a/agents': [{id: 'shared', tenant_id: 'a', name: '共享助手', ownership: 'enterprise', status: 'published', published_version_id: 'v1', can_maintain: false}],
      '/api/v1/tenants/a/me/channels': {enterprise: [{id: 'bot', agent_id: 'shared', name: '企业服务助手', kind: 'wecom_bot', status: 'active', owner_user_id: 'admin', bound: false, member_bound: false}], personal: []},
      '/api/v1/tenants/a/admin/policy': {personal_external_channels: true},
      '/api/v1/tenants/a/me/permissions': {apis: []},
      '/api/v1/agents': {data: []}, '/api/v1/shared-agents': {success: true, data: []},
      '/api/v1/tenants/a/model-settings': {providers: [], defaults: {}, can_manage_tenant: false},
      '/api/v1/web-search-providers': {data: []}, '/api/v1/tenants/a/sessions': [],
      '/api/v1/shared-spaces': [], '/api/v1/me/invitations/pending-count': {count: 0},
    }
    if (request.method() === 'GET' && path in boot) return {body: boot[path]}
    if (path === '/api/v1/system/capabilities') return {body: {data: {capabilities: {}, edition: 'community'}}}
    if (path === '/api/v1/tenants/a/channels/bot/claim-code' && request.method() === 'POST')
      return {body: {code: 'NEXUS-8F3A92', expires_at: '2026-12-01T12:30:00Z'}}
  })
  await page.goto('/platform/settings?section=im-connections')
  const card = page.locator('.channel-card--binding')
  await expect(card.getByRole('heading', {name: '企业服务助手'})).toBeVisible()
  await expect(card).not.toHaveAttribute('role', 'button')
  await card.getByRole('button', {name: '绑定我的账号', exact: true}).click()
  const dialog = page.locator('.account-binding')
  await expect(dialog.getByRole('heading', {name: '企业服务助手'})).toBeVisible()
  await expect(dialog.getByText('NEXUS-8F3A92', {exact: true})).toBeVisible()
  await expect(dialog.locator('time')).toHaveAttribute('datetime', '2026-12-01T12:30:00Z')
  await expect(dialog.locator('time')).not.toContainText('T12:30:00Z')
  await expect(dialog.locator('ol li')).toHaveCount(2)
  await dialog.getByRole('button', {name: '复制绑定码', exact: true}).click()
  await expect(dialog.getByRole('status')).toContainText('绑定码已复制')
  expect(copied).toBe('NEXUS-8F3A92')
  await page.screenshot({path: test.info().outputPath('binding-desktop.png')})
  await expectResponsive(page)
  for (const mode of ['light', 'dark']) {
    await page.evaluate(theme => document.documentElement.setAttribute('theme-mode', theme), mode)
    await expect(dialog).toBeInViewport()
    const bounds = await dialog.boundingBox()
    expect(bounds).not.toBeNull()
    expect(bounds!.width).toBeLessThanOrEqual(375 - 32)
    await page.screenshot({path: test.info().outputPath(`binding-mobile-${mode}.png`)})
  }
  // 复制被浏览器拒绝时显示可读反馈，不改变原始绑定码。
  await page.evaluate(() => {
    navigator.clipboard.writeText = async () => { throw new Error('denied') }
    document.execCommand = () => false
  })
  await dialog.getByRole('button', {name: '已复制', exact: true}).click()
  await expect(dialog.getByRole('status')).toContainText('复制失败')
  await expect(dialog.getByText('NEXUS-8F3A92', {exact: true})).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page.getByText('NEXUS-8F3A92', {exact: true})).toHaveCount(0)
})
