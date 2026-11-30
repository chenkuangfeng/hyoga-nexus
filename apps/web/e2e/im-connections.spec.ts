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
