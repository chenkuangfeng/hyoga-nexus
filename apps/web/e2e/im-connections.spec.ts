import { test, expect, expectResponsive } from './fixtures'

test('普通员工可选择共享智能体并配置自己的 IM 连接', async ({ page, api }) => {
  await api.signIn()
  api.handle(request => {
    const path = new URL(request.url()).pathname
    const boot: Record<string, unknown> = {
      '/api/v1/tenants/a/knowledge/bases': { items: [] }, '/api/v1/tenants/a/knowledge/shared-bases': { items: [] },
      '/api/v1/tenants/a/agents': [{ id: 'shared', tenant_id: 'a', name: '共享助手', ownership: 'enterprise', status: 'published', published_version_id: 'v1', can_maintain: false }],
      '/api/v1/tenants/a/agents/shared/channels': { items: [], unverified_kinds: [] },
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
  await expect(page.getByRole('heading', { name: '我的 IM 连接' })).toBeVisible()
  await expect(page.getByText('共享助手', { exact: true })).toBeVisible()
  await page.locator('.connection-form .t-select').first().click()
  await expect(page.getByText('钉钉', { exact: true })).toBeVisible()
  await expect(page.getByText('飞书', { exact: true })).toBeVisible()
  await page.getByText('钉钉', { exact: true }).click()
  await expect(page.getByText('App ID / Client ID', { exact: true })).toBeVisible()
  await expect(page.locator('.connection-form input[type="password"]')).toBeVisible()
  await expect(page.locator('.connection-form button[type="submit"]')).toBeDisabled()
  await expectResponsive(page)
})
