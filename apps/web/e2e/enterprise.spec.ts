import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { test, expect, expectResponsive } from './fixtures'

test('管理应用登录入口独立且可在手机宽度使用', async ({ page }) => {
  await page.goto('login')
  await expect(page.locator('input[type="password"]')).toBeVisible()
  await expect(page).toHaveURL(/\/enterprise\/login$/)
  await expectResponsive(page)
})

test('解析配置按草稿测试连接，确认后保留既有密钥与关闭状态', async ({ page, api }) => {
  await api.signIn()
  let config: Record<string, unknown> = { mineru_api_key: '******', mineru_endpoint: 'https://mineru.example.test', mineru_enable_table: false }
  const writes: Record<string, unknown>[] = [], checks: Record<string, unknown>[] = []
  const catalog = {
    data: [
      { Name: 'builtin', Description: 'builtin', FileTypes: ['pdf'], Available: true, UnavailableReason: '' },
      { Name: 'simple', Description: 'simple', FileTypes: ['txt'], Available: true, UnavailableReason: '' },
      { Name: 'anydoc', Description: 'anydoc', FileTypes: ['doc'], Available: true, UnavailableReason: '' },
      { Name: 'mineru', Description: 'MinerU', FileTypes: ['pdf'], Available: true, UnavailableReason: '' },
      { Name: 'mineru_cloud', Description: 'MinerU Cloud', FileTypes: ['pdf'], Available: false, UnavailableReason: '未配置：mineru_api_key' },
    ],
    docreader_addr: 'in-process', docreader_transport: 'process', connected: true,
  }
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (['GET', 'PUT'].includes(request.method()) && path === '/api/v1/tenants/a/admin/knowledge/parser-engine-config') {
      if (request.method() === 'PUT') {
        const input = request.postDataJSON() as Record<string, unknown>
        writes.push(input); config = { ...input, mineru_api_key: '******' }
      }
      return { body: { data: config } }
    }
    if (request.method() === 'GET' && path === '/api/v1/tenants/a/admin/knowledge/parser-engines') return { body: catalog }
    if (request.method() === 'POST' && path === '/api/v1/tenants/a/admin/knowledge/parser-engines/check') {
      checks.push(request.postDataJSON() as Record<string, unknown>)
      return { body: catalog }
    }
  })
  await page.goto('parsers')
  await expect(page.locator('.engine-card')).toHaveCount(5)
  const cardHeights = await page.locator('.engine-card').evaluateAll(cards => cards.map(card => Math.round(card.getBoundingClientRect().height)))
  expect(new Set(cardHeights).size).toBe(1)
  await expect(page.locator('#enterprise-navigation').getByRole('link', { name: '解析引擎' })).toHaveClass(/\bactive\b/)
  await page.locator('.engine-card--mineru').click()
  await expect(page.locator('.setting-drawer')).toBeVisible()
  await expect(page.locator('.setting-drawer__header-icon')).toHaveText('M')
  await expect(page.locator('.file-type-chip')).toHaveText(['pdf'])
  for (const input of await page.locator('input[type="password"]').all()) await expect(input).toHaveValue('')
  const endpoint = page.locator('.setting-drawer .form-item input').first()
  await endpoint.fill('https://updated.example.test'); await endpoint.blur()
  await page.locator('.setting-drawer__footer-left button').first().click()
  await expect(page.locator('.footer-test-message.success')).toContainText('测试连接成功')
  expect(checks).toHaveLength(1)
  expect(checks[0]).toMatchObject({ mineru_api_key: '******', mineru_endpoint: 'https://updated.example.test', mineru_enable_table: false })
  await page.locator('.setting-drawer__footer-right button').last().click()
  await expect(page.locator('.t-dialog:visible').last()).toBeVisible(); expect(writes).toHaveLength(0)
  await page.locator('.t-dialog__footer button').last().click()
  await expect(page.locator('.page-alert')).toContainText('解析配置已保存')
  expect(writes).toHaveLength(1)
  expect(writes[0]).toMatchObject({ mineru_api_key: '******', mineru_endpoint: 'https://updated.example.test', mineru_enable_table: false })
  await expectResponsive(page)
})

test('WeKnora 分组下的链接直接可用，图标侧栏保留键盘访问', async ({ page, api }, testInfo) => {
  await api.signIn()
  api.handle(request => new URL(request.url()).pathname === '/api/v1/tenants/a/me/permissions'
    ? { body: { apis: ['org:manage', 'members:manage', 'roles:manage', 'models:manage', 'tools:manage', 'enterprise_kbs:manage', 'enterprise_agents:manage', 'audit:read', 'policy:manage'] } } : undefined)
  await page.goto('')
  const navigation = page.locator('#enterprise-navigation')
  await expect(navigation.locator('.nav-group-title')).toHaveText(['配置', '空间', '发布集成', '数据与扩展', '权限', '系统'])
  const expected = [
    ['模型', '知识库', '工具', '智能体'], ['企业空间', '企业策略'], ['MCP服务', 'IM 集成'],
    ['向量引擎', '解析引擎', '存储引擎', '沙箱引擎', '知识图谱'],
    ['企业组织', '用户', '角色'], ['系统设置', '运行状况', '审计日志'],
  ]
  for (const [index, links] of expected.entries()) {
    await expect(navigation.locator('.nav-group').nth(index).getByRole('link')).toHaveText(links)
  }
  const settings = navigation.getByRole('link', { name: '系统设置', exact: true })
  await expect(settings).toHaveClass(/\bactive\b/)
  await page.screenshot({ path: testInfo.outputPath('grouped-navigation.png') })
  await page.getByRole('button', { name: '收起侧边栏' }).click()
  const parser = navigation.getByRole('link', { name: '解析引擎' })
  await expect(parser).toHaveAttribute('title', '解析引擎')
  await parser.focus()
  await expect(parser).toBeFocused()
  await expectResponsive(page)
  await expect(parser).toBeVisible()
  await page.reload()
  await expect(parser).toBeVisible()
})

test('切换管理菜单时保留侧栏，只在右侧切换路由', async ({ page, api }) => {
  await api.signIn()
  const permissionsPath = '/api/v1/tenants/a/me/permissions'
  let releasePermissions = () => {}
  const pendingPermissions = new Promise<void>(resolve => { releasePermissions = resolve })
  let delayPermissions = false
  api.handle(async request => {
    const path = new URL(request.url()).pathname
    if (path === permissionsPath) {
      if (delayPermissions) await pendingPermissions
      return { body: { apis: ['enterprise_kbs:manage'] } }
    }
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backends') return { body: { items: [] } }
  })
  await page.goto('settings')
  const navigation = page.locator('#enterprise-navigation')
  const storageLink = navigation.locator('a[href$="/storage"]')
  await storageLink.evaluate(element => element.setAttribute('data-e2e-original', 'true'))
  delayPermissions = true
  const permissionRequest = page.waitForRequest(request => new URL(request.url()).pathname === permissionsPath)
  try {
    await storageLink.focus()
    await page.keyboard.press('Enter')
    await permissionRequest
    await expect(storageLink).toBeFocused()
    await expect(page).toHaveURL(/\/enterprise\/settings$/)
  } finally {
    releasePermissions()
  }
  await expect(page).toHaveURL(/\/enterprise\/storage$/)
  await expect(page.locator('.backend-card--add')).toBeVisible()
  await expect(storageLink).toHaveAttribute('data-e2e-original', 'true')
  await expect(storageLink).toHaveClass(/\bactive\b/)
  await page.goBack()
  await expect(page).toHaveURL(/\/enterprise\/settings$/)
  await expect(storageLink).toHaveAttribute('data-e2e-original', 'true')
  await expect(storageLink).toBeVisible()
})

test('存储与向量库使用原版卡片和抽屉，保留创建及键盘编辑流程', async ({ page, api }) => {
  await api.signIn()
  const storage: Record<string, unknown>[] = [{ id: 'builtin', name: '本地目录', provider: 'local', builtin: true, config: {} }]
  const storageWrites: Record<string, unknown>[] = []
  const vectors = [{ id: 'v1', name: 'Qdrant', engine: 'qdrant', builtin: false, connection_config: {}, index_config: {} }]
  const vectorTypes = [
    { type: 'postgres', display_name: 'PostgreSQL', status: 'available', stage: null, verified: false, connection_fields: [
      { name: 'host', type: 'string', required: true, sensitive: false, description: '数据库主机' },
      { name: 'port', type: 'number', required: true, sensitive: false, description: '数据库端口', default: 5432 },
      { name: 'database', type: 'string', required: true, sensitive: false, description: '数据库名' },
      { name: 'username', type: 'string', required: true, sensitive: false, description: '用户名' },
      { name: 'password', type: 'string', required: true, sensitive: true, description: '密码' },
    ], index_fields: [] },
    { type: 'qdrant', display_name: 'Qdrant', status: 'available', stage: null, verified: false, connection_fields: [], index_fields: [] },
    { type: 'milvus', display_name: 'Milvus', status: 'planned', stage: 'K2', verified: false, connection_fields: [], index_fields: [] },
  ]
  const writes: Record<string, unknown>[] = []
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backend-types') return { body: { items: [
      { type: 'local', display_name: '本地目录', status: 'available', stage: 'K1', verified: true, fields: [
        { name: 'path_prefix', type: 'string', required: false, sensitive: false, description: 'Path Prefix', group: 'advanced', visible_when: [], required_when: [] },
      ] },
    ] } }
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backends') {
      if (request.method() === 'POST') {
        const row = { id: 's1', builtin: false, ...request.postDataJSON() as Record<string, unknown> }; storage.push(row); return { body: row }
      }
      return { body: { items: storage } }
    }
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backends/test' && request.method() === 'POST') return { body: { ok: true, details: {} } }
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backends/s1/test' && request.method() === 'POST') return { body: { ok: true, details: {} } }
    if (path === '/api/v1/tenants/a/admin/knowledge/storage-backends/s1' && request.method() === 'PUT') {
      const value = request.postDataJSON() as Record<string, unknown>; storageWrites.push(value); Object.assign(storage[1], value); return { body: storage[1] }
    }
    if (path === '/api/v1/tenants/a/admin/knowledge/vector-store-types') return { body: { items: vectorTypes } }
    if (path === '/api/v1/tenants/a/admin/knowledge/vector-stores') return { body: { items: vectors } }
    if (path === '/api/v1/tenants/a/admin/knowledge/vector-stores/v1' && request.method() === 'PUT') {
      const value = request.postDataJSON() as Record<string, unknown>; writes.push(value); return { body: { ...vectors[0], ...value } }
    }
  })
  await page.goto('storage')
  await expect(page.locator('.backend-card--add')).toBeVisible()
  await expect(page.locator('.backend-card')).toHaveCount(2)
  await expect(page.locator('.backend-card--clickable')).toHaveCount(0)
  await expect(page.locator('.setting-drawer:visible')).toHaveCount(0)
  await page.locator('.backend-card--add').click()
  const drawer = page.locator('.setting-drawer')
  const nameInput = drawer.locator('.form-item').filter({ hasText: '名称' }).locator('input')
  const prefixInput = drawer.locator('.form-item').filter({ hasText: 'Path Prefix' }).locator('input')
  await nameInput.fill('Local documents')
  await prefixInput.fill('documents/')
  await drawer.locator('.setting-drawer__footer-left button').click()
  await expect(drawer.locator('.status-icon.available')).toBeVisible()
  await expectResponsive(page)
  await drawer.locator('.setting-drawer__footer-right button').last().click()
  await expect(page.locator('.backend-card__title').filter({ hasText: 'Local documents' })).toBeVisible()
  await expect(page.locator('.backend-grid')).not.toContainText('/srv/')
  await expectResponsive(page)
  await page.locator('.backend-card--clickable').click()
  await expect(drawer).toBeVisible()
  await expect(prefixInput).toBeDisabled()
  await nameInput.fill('Renamed storage')
  await drawer.locator('.setting-drawer__footer-right button').last().click()
  await expect(page.locator('.backend-card__title').filter({ hasText: 'Renamed storage' })).toBeVisible()
  expect(storageWrites).toEqual([{ name: 'Renamed storage' }])
  await page.goto('vector-stores')
  await expect(page.locator('.vector-page')).not.toContainText('待实现的引擎')
  await expect(page.locator('.vector-page')).not.toContainText('只可操作能力目录中已实现的引擎')
  const card = page.locator('.store-card--clickable')
  await expect(card).toContainText('Qdrant')
  await card.focus(); await page.keyboard.press('Enter')
  await expect(drawer).toBeVisible()
  await drawer.locator('input').first().fill('Renamed Qdrant')
  await drawer.locator('.setting-drawer__footer-right button').last().click()
  await expect(page.locator('.store-card__title')).toHaveText('Renamed Qdrant')
  expect(writes).toEqual([{ name: 'Renamed Qdrant' }])
  await page.locator('.store-card--add').click()
  await expect(drawer.locator('.form-label').filter({ hasText: '用户名' })).toBeVisible()
  await expect(drawer.locator('.form-label').filter({ hasText: '密码' })).toBeVisible()
  await expect(drawer.locator('input[type="password"]')).toHaveCount(1)
  await expectResponsive(page)
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await expectResponsive(page)
})


test('系统设置保存编辑展示偏好，抽屉与替换路由保持同一表单，返回关闭编辑', async ({ page, api }, testInfo) => {
  await api.signIn()
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/me/permissions') return { body: { apis: ['models:manage'] } }
    if (path === '/api/v1/tenants/a/admin/model-settings') return { body: { providers: [], defaults: {}, can_manage_tenant: true } }
  })
  await page.goto('settings')
  const navigation = page.locator('#enterprise-navigation')
  const selectMode = async (label: string) => {
    await page.locator('.setting-row').filter({ hasText: '二级编辑界面' }).locator('.t-select').click()
    await page.locator('.t-select-option:visible').filter({ hasText: label }).click()
  }
  await selectMode('抽屉')
  await navigation.getByRole('link', { name: '模型', exact: true }).click()
  await page.locator('.model-header-actions').getByRole('button', { name: '添加模型', exact: true }).click()
  await expect(page.locator('.t-drawer--open')).toBeVisible()
  await page.locator('.t-drawer--open .t-drawer__close-btn').click()
  await navigation.getByRole('link', { name: '系统设置', exact: true }).click()
  await selectMode('替换路由')
  await navigation.getByRole('link', { name: '模型', exact: true }).click()
  await page.locator('.model-header-actions').getByRole('button', { name: '添加模型', exact: true }).click()
  await expect(page).toHaveURL(/models\?editor=edit-[^&]+$/)
  await expect(page.locator('.editor-dialog-route:visible')).toBeVisible()
  await expect.poll(async () => await page.locator('.editor-dialog-route:visible .t-dialog').evaluate(element => { const rect = element.getBoundingClientRect(); return Math.abs(rect.top) <= 1 && rect.bottom <= innerHeight + 1 && rect.height >= innerHeight - 2 })).toBe(true)
  await expect(page.locator('.editor-dialog-route:visible .setting-drawer__footer')).toBeInViewport()
  await page.screenshot({ path: testInfo.outputPath('route-editor.png') })
  await page.goBack()
  await expect(page).toHaveURL(/models$/)
  await expect(page.locator('.editor-dialog-route:visible')).toHaveCount(0)
  await expectResponsive(page)
})


test('知识库、智能体与技能使用参考资源卡片，MCP注册独立于发布', async ({ page, api }, testInfo) => {
  await api.signIn()
  const knowledge = { id: 'kb1', tenant_id: 'a', ownership: 'enterprise', shared: false, name: 'Knowledge reference', description: 'Knowledge content', type: 'document', visibility: 'tenant', knowledge_count: 3, can_manage: true }
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/me/permissions') return { body: { apis: ['enterprise_kbs:manage', 'enterprise_agents:manage', 'tools:manage'] } }
    if (path === '/api/v1/tenants/a/admin/knowledge/bases') return { body: { items: [knowledge, { ...knowledge, id: 'kb2', name: 'Archive reference', description: '', type: 'faq', knowledge_count: 0 }] } }
    if (path === '/api/v1/tenants/a/admin/knowledge/bases/kb1/folders') return { body: { folders: [], root_document_count: 0, total_document_count: 0 } }
    if (path === '/api/v1/tenants/a/admin/knowledge/bases/kb1/documents') return { body: { items: [], total: 0 } }
    if (path === '/api/v1/tenants/a/admin/knowledge/bases/kb2/faq/entries') return { body: { items: [], total: 0 } }
    if (path === '/api/v1/tenants/a/admin/agents') return { body: [{ id: 'agent1', tenant_id: 'a', ownership: 'enterprise', can_maintain: true, name: 'Agent reference', description: 'Agent content', status: 'active', runtime_type: 'native', instructions: '', model_profile_id: null, budgets: {}, resource_bindings: [], created_at: '2026-11-18', updated_at: '2026-11-18' }] }
    if (path === '/api/v1/tenants/a/admin/agent-tools') return { body: { tools: [], groups: [], default_tools: [], can_enable_tools: true } }
    if (path === '/api/v1/tenants/a/skills') return { body: [{ name: 'Skill reference', source: 'builtin', scope: 'builtin', source_tenant_id: 'a', version: 1, version_id: 'v1', tools: [], execution: 'sandbox', model_invocable: true, description: 'Skill content', disabled: false }] }
    if (path === '/api/v1/tenants/a/my-skills') return { body: { skills: [], drafts: [] } }
    if (path === '/api/v1/tenants/a/admin/skill-submissions') return { body: [] }
    if (path === '/api/v1/tenants/a/mcp-services') return { body: [{ id: 'm1', tenant_id: 'a', name: 'MCP reference', description: 'MCP content', transport: 'streamable_http', config: { url: 'https://mcp.example.test' }, enabled: true, config_epoch: 'e1', created_by: 'u', created_at: '2026-11-18', updated_at: '2026-11-18' }] }
  })
  await page.goto('knowledge')
  const navigation = page.locator('#enterprise-navigation')
  const cards = page.locator('.resource-directory-card')
  await expect(cards.locator('.card-title')).toHaveText(['Knowledge reference', 'Archive reference'])
  await expect(page.locator('.resource-grid')).toHaveCSS('gap', '10px')
  await page.screenshot({ path: testInfo.outputPath('knowledge-reference-directory.png') })
  await page.getByRole('button', { name: /^排序/ }).click()
  await page.getByText('A–Z', { exact: true }).click()
  await expect(cards.locator('.card-title')).toHaveText(['Archive reference', 'Knowledge reference'])
  const search = page.getByRole('textbox', { name: '搜索知识库名称或描述' })
  await search.fill('does not exist')
  await expect(cards).toHaveCount(0)
  await page.getByRole('button', { name: '清空', exact: true }).click()
  const documentCard = cards.filter({ hasText: 'Knowledge reference' })
  await documentCard.hover()
  await documentCard.locator('.card-more-button').click()
  await expect(page.getByText('编辑设置', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(/\/enterprise\/knowledge$/)
  await page.locator('.header h2').click()
  await documentCard.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/knowledge\/kb1\/content$/)
  const breadcrumb = page.locator('.document-breadcrumb')
  await breadcrumb.getByRole('button', { name: 'Knowledge reference' }).click()
  await page.getByText('Archive reference', { exact: true }).click()
  await expect(page).toHaveURL(/\/knowledge\/kb2\/content$/)
  await expect(breadcrumb).toContainText('Archive reference')
  await expectResponsive(page)
  await page.setViewportSize({ width: 1280, height: 900 })
  if (await page.getByRole('button', { name: '展开侧边栏' }).isVisible()) {
    await page.getByRole('button', { name: '展开侧边栏' }).click()
  }
  await breadcrumb.getByRole('link', { name: '知识库管理' }).click()
  await navigation.getByRole('link', { name: '智能体', exact: true }).click()
  await expect(page).toHaveURL(/\/enterprise\/agents$/)
  const agentCard = cards.filter({ hasText: 'Agent reference' })
  await expect(agentCard).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('agent-reference-directory.png') })
  await agentCard.hover()
  await agentCard.locator('.card-more-button').click()
  await expect(page.getByText('编辑并发布', { exact: true })).toBeVisible()
  const archive = page.getByText('归档', { exact: true })
  await expect(archive).toBeVisible()
  await page.locator('.header h2').click()
  await navigation.getByRole('link', { name: '工具', exact: true }).click()
  await page.locator('.toolbox-tabs').getByRole('link', { name: '技能管理' }).click()
  await expect(page.locator('[data-skill-group="system"] .skill-card')).toContainText('Skill reference')
  await expect(page.locator('[data-skill-group="mine"]')).toContainText('我的技能')
  await expect(page.locator('[data-skill-group="pending"]')).toContainText('待审核技能')
  await page.locator('.toolbox-tabs').getByRole('link', { name: 'MCP服务注册' }).click()
  await expect(page.locator('.tool-row.service-card')).toContainText('MCP reference')
  await expect(navigation.getByRole('link', { name: 'MCP服务', exact: true })).toHaveAttribute('href', /mcp-endpoints$/)
  await page.screenshot({ path: testInfo.outputPath('mcp-reference-cards.png') })
  await expectResponsive(page)
})

test('企业组织维护节点，用户管理按组织筛选并在抽屉编辑', async ({ page, api }) => {
  await api.signIn()
  const base = '/api/v1/tenants/a/admin'
  const root = { id: 'root', parent_id: null, name: 'Acme', status: 'active', source: 'manual', sync_managed: false, member_count: 0 }
  const department = { ...root, id: 'research', parent_id: 'root', name: 'Research', member_count: 1 }
  const nodes = [root, department]
  const members = ['Alice', 'Bob'].map(name => ({ tenant_id: 'a', user_id: name, role: 'contributor', status: 'active', joined_at: '2026-11-18', display_name: name }))
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === base + '/org-units/tree') return { body: nodes }
    if (path === base + '/org-units' && request.method() === 'POST') {
      const row = { ...department, ...request.postDataJSON(), member_count: 0, id: 'created' }
      nodes.push(row)
      return { body: { ...row, tenant_id: 'a', root_id: 'root' } }
    }
    if (path === base + '/org-units/created' && request.method() === 'PATCH') {
      const row = nodes.find(value => value.id === 'created')!
      Object.assign(row, request.postDataJSON())
      return { body: { ...row, tenant_id: 'a', root_id: 'root' } }
    }
    if (path === base + '/members') return { body: members }
    if (path === base + '/invitations') return { body: [] }
    if (path === base + '/org-units/research/members') return { body: [{ user_id: 'Alice', display_name: 'Alice', source: 'manual', is_primary: true }] }
  })
  await page.goto('organization')
  await expect(page.getByRole('heading', { name: '企业组织', exact: true })).toBeVisible()
  const organizationRows = page.locator('.organization-content tbody')
  await expect(organizationRows).toContainText('Research')
  await page.getByRole('button', { name: '新增组织' }).click()
  const dialog = page.locator('.t-dialog:visible')
  await dialog.locator('input').first().fill('Finance')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  const finance = organizationRows.locator('tr').filter({ hasText: 'Finance' })
  await expect(finance).toBeVisible()
  await finance.getByRole('button', { name: '编辑', exact: true }).click()
  await dialog.locator('input').first().fill('Finance operations')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(organizationRows).toContainText('Finance operations')
  expect(api.requests.some(path => path.endsWith('/members'))).toBe(false)
  await page.goto('settings')
  await page.locator('.setting-row').filter({ hasText: '二级编辑界面' }).locator('.t-select').click()
  await page.locator('.t-select-option:visible').filter({ hasText: '抽屉' }).click()
  await page.goto('members')
  const userRows = page.locator('.user-management-content tbody')
  await expect(userRows).toContainText('Bob')
  await page.locator('.organization-tree').getByRole('button', { name: /Research/ }).click()
  await expect(userRows).toContainText('Alice')
  await expect(userRows).not.toContainText('Bob')
  await userRows.getByRole('button', { name: '编辑', exact: true }).click()
  const drawer = page.locator('.t-drawer--open')
  await expect(drawer).toContainText('编辑用户')
  await expect(drawer).toContainText('组织归属')
  await expect(drawer.locator('input[readonly]').first()).toHaveValue('Alice')
  await expectResponsive(page)
})

test('系统设置主题色即时应用，刷新后保留', async ({ page, api }) => {
  await api.signIn()
  await page.goto('settings')
  const swatches = page.getByRole('radiogroup', { name: '主题色' })
  await expect(swatches.getByRole('radio')).toHaveCount(12)
  const blue = swatches.getByRole('radio', { name: '蓝色', exact: true })
  await blue.click()
  await expect(blue).toHaveAttribute('aria-checked', 'true')
  await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--td-brand-color'))).not.toBe('')
  await page.reload()
  await expect(blue).toHaveAttribute('aria-checked', 'true')
  await expectResponsive(page)
})

test('企业模型目录按 WeKnora 布局筛选、编辑、复制、删除和调试', async ({ page, api }) => {
  await api.signIn()
  await page.setViewportSize({ width: 1440, height: 900 })
  const root = '/api/v1/tenants/a/admin/model-settings'
  const chat = { id: 'chat', name: 'Example Chat', model_type: 'chat', options: {} }
  const embedding = { id: 'embedding', name: 'Example Embed', model_type: 'embedding', options: {} }
  const vision = { id: 'vision', name: 'Example Vision', model_type: 'vision', options: {} }
  const providers = [
    { id: 'north', name: 'North API', scope: 'tenant', base_url: 'https://north.example.test', key_configured: true, key_mask: '****', models: [chat, vision] },
    { id: 'south', name: 'South API', scope: 'tenant', base_url: 'https://south.example.test', key_configured: true, key_mask: '****', models: [embedding] },
  ]
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/me/permissions') return { body: { apis: ['models:manage'] } }
    if (path === root) return { body: { providers, defaults: { tenant: { chat: 'chat' } }, can_manage_tenant: true } }
    if (path === root + '/providers/north/models/chat/debug') {
      expect(request.postDataJSON()).toMatchObject({ text: 'Reply OK', max_output_tokens: 512 })
      return { body: { ok: true, result: { type: 'chat', text: 'Debug response' } } }
    }
    if (path === root + '/providers/north/models/vision/debug-media') {
      expect(request.headers()['content-type']).toContain('multipart/form-data')
      return { body: { ok: true, result: { type: 'vision', text: 'Image description' } } }
    }
    if (path === root + '/providers/north/models/chat/copy') {
      const { suffix } = request.postDataJSON()
      const row = { ...chat, id: 'copied-chat', display_name: `Example Chat ${suffix}` }
      providers[0].models.push(row)
      return { body: { id: row.id } }
    }
    if (path === root + '/providers/north/models/chat/configuration' && request.method() === 'DELETE') {
      return { status: 409, body: { error: { code: 'model_in_use', details: { agents: 1, knowledge_bases: 0, memory: 0 } } } }
    }
    if (path === root + '/providers/south/models/embedding/configuration' && request.method() === 'DELETE') {
      providers[1].models = []
      return { body: { status: 'disabled' } }
    }
  })
  await page.goto('models')
  const cards = page.locator('.model-grid article')
  const typeTabs = page.locator('.model-type-tabs')
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()
  await expect(cards).toHaveCount(3)
  await expect(typeTabs.locator('.model-tab-count')).toHaveText(['3', '1', '1', '0', '1', '0'])
  await expect(page.locator('.model-grid > :last-child')).toHaveText('添加模型')
  await expect(page.getByRole('button', { name: '服务商', exact: true })).toHaveCount(0)

  const search = page.locator('.model-search input')
  expect((await search.boundingBox())!.x).toBeGreaterThan((await typeTabs.boundingBox())!.x)
  expect((await cards.nth(0).boundingBox())!.y).toBe((await cards.nth(1).boundingBox())!.y)
  await search.fill('  north api  ')
  await expect(cards).toHaveCount(2)
  await expect(cards.first()).toContainText('Example Chat')
  await search.fill('没有这个模型')
  await expect(page.getByText('无结果', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '清空', exact: true }).click()

  const chatCard = cards.filter({ has: page.getByRole('button', { name: 'Example Chat', exact: true }) })
  const drawer = page.locator('.setting-drawer:visible')
  await chatCard.getByRole('button', { name: 'Example Chat' }).press('Enter')
  await expect(drawer).toContainText('编辑模型')
  await expect(drawer).toContainText('模型来源')
  await expect(drawer.getByLabel('Base URL')).toHaveValue('https://north.example.test')
  await expect(drawer.getByLabel('API Key')).toHaveValue('')
  await expect(drawer.getByText('接口协议', { exact: true })).toHaveCount(0)
  await drawer.getByRole('button', { name: '高级选项' }).click()
  await expect(drawer.getByText('接口协议', { exact: true })).toBeVisible()
  await drawer.getByRole('button', { name: '取消', exact: true }).click()

  await page.getByRole('button', { name: '模型测试', exact: true }).click()
  await drawer.locator('.t-select').first().click()
  await page.locator('.t-select-option:visible').getByText('Example Chat', { exact: true }).click()
  await drawer.getByLabel('输入内容').fill('Reply OK')
  await drawer.getByRole('button', { name: '运行测试' }).click()
  await expect(drawer.getByText('Debug response', { exact: true })).toBeVisible()
  await drawer.getByRole('button', { name: '视觉', exact: true }).click()
  await drawer.locator('.t-select').first().click()
  await page.locator('.t-select-option:visible').getByText('Example Vision', { exact: true }).click()
  await drawer.getByLabel('图片文件').setInputFiles({ name: 'sample.png', mimeType: 'image/png', buffer: Buffer.from('sample') })
  await drawer.getByRole('button', { name: '运行测试' }).click()
  await expect(drawer.getByText('Image description', { exact: true })).toBeVisible()
  await drawer.getByRole('button', { name: '关闭', exact: true }).click()

  const confirmDelete = async (card: typeof chatCard) => {
    await card.getByRole('button', { name: '删除', exact: true }).click()
    await page.locator('.t-popconfirm:visible').getByRole('button', { name: '删除', exact: true }).click()
  }
  await confirmDelete(chatCard)
  const conflict = page.locator('.t-dialog:visible')
  await expect(conflict).toContainText('模型无法删除')
  await expect(conflict).toContainText('智能体（1）')
  await page.keyboard.press('Escape')

  await typeTabs.getByText('Embedding', { exact: true }).click()
  await expect(cards).toHaveCount(1)
  await confirmDelete(cards.first())
  await expect(cards).toHaveCount(0)
  await typeTabs.getByText('全部', { exact: true }).click()
  await expectResponsive(page)
  expect((await search.boundingBox())!.y).toBeGreaterThan((await typeTabs.boundingBox())!.y)

  const menu = chatCard.getByRole('button', { name: '展开' })
  await menu.press('Enter')
  const edit = page.getByRole('button', { name: '编辑', exact: true })
  const copy = page.getByRole('button', { name: '复制', exact: true })
  await expect(copy).toBeInViewport({ ratio: 1 })
  const lineCounts = await page.locator('.model-actions-panel:visible').getByRole('button').evaluateAll(buttons =>
    buttons.map(button => {
      const range = document.createRange()
      range.selectNodeContents(button.querySelector('.t-button__text') ?? button)
      return new Set(Array.from(range.getClientRects(), rect => rect.y)).size
    }),
  )
  expect(lineCounts).toEqual([1, 1])
  await page.keyboard.press('Tab')
  await expect(edit).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
  await menu.click()
  await copy.click()
  const copied = cards.getByRole('button', { name: 'Example Chat 副本' })
  await expect(copied).toBeVisible()
  await copied.click()
  await expect(drawer.getByLabel('模型名称', { exact: true })).toHaveValue('Example Chat')
  await expect(drawer.getByLabel('显示名称（可选）')).toHaveValue('Example Chat 副本')
  await drawer.getByRole('button', { name: '取消', exact: true }).click()

  await page.goto('models/defaults')
  await expect(page.locator('.defaults-panel .t-select input').first()).toHaveValue('North API · Example Chat')
})

test('企业模型用同一抽屉新增与修改接入，测试当前草稿并可重试保存', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a/admin/model-settings'
  const writes: unknown[] = [], draftTests: unknown[] = []
  let provider: { id: string; name: string; base_url: string; scope: string; key_configured: boolean; key_mask: string; models: unknown[] } | undefined
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/me/permissions') return { body: { apis: ['models:manage'] } }
    if (path === root) return { body: { providers: provider ? [provider] : [], defaults: {}, can_manage_tenant: true } }
    if (path === root + '/test') {
      draftTests.push(request.postDataJSON())
      return { body: { ok: true, message: 'Draft connection verified' } }
    }
    if (path === root + '/models' && request.method() === 'POST') {
      const input = request.postDataJSON()
      writes.push(input)
      if (writes.length === 1) return { status: 422, body: { error: 'Model rejected' } }
      const { provider: connection, ...model } = input
      const row = { ...model, id: 'model' }
      provider = { id: 'new', name: connection.name, base_url: connection.base_url, scope: 'tenant', key_configured: true, key_mask: '****', models: [row] }
      return { body: { id: row.id } }
    }
    if (path === root + '/providers/new/models/model/configuration' && request.method() === 'PUT' && provider) {
      const input = request.postDataJSON()
      writes.push(input)
      const { provider: connection, ...model } = input
      provider = { ...provider, base_url: connection.base_url, models: [{ ...model, id: 'model' }] }
      return { body: { id: 'model' } }
    }
  })

  await page.setViewportSize({ width: 375, height: 900 })
  await page.goto('models')
  await page.locator('.model-card--add').click()
  const editor = page.locator('.setting-drawer:visible')
  const save = editor.getByRole('button', { name: '保存并关闭', exact: true })
  const service = editor.locator('.t-select').first()
  const address = editor.getByLabel('Base URL')
  const key = editor.getByLabel('API Key')
  await expect(save).toBeInViewport()
  await save.click()
  await expect(editor.getByRole('alert')).toBeVisible()

  const choose = async (label: string) => {
    await service.click()
    await page.locator('.t-select-option:visible').getByText(label, { exact: true }).click()
  }
  await choose('OpenAI')
  await expect(address).toHaveValue('https://api.openai.com/v1')
  await key.fill('example-key-for-openai')
  await choose('DeepSeek')
  await expect(address).toHaveValue('https://api.deepseek.com')
  await expect(key).toHaveValue('')
  await editor.locator('.t-select').nth(1).click()
  await page.locator('.t-select-option:visible').getByText('deepseek-flash', { exact: true }).click()
  await address.fill('https://gateway.example.test/v1')
  await key.fill('example-gateway-key')
  await editor.getByRole('button', { name: '测试连接', exact: true }).click()
  await expect(editor.getByRole('status')).toHaveText('Draft connection verified')
  expect(draftTests).toEqual([{
    scope: 'tenant', base_url: 'https://gateway.example.test/v1', api_key: 'example-gateway-key',
    model_name: 'deepseek-flash', model_type: 'chat', options: { protocol: 'openai_chat_completions', reasoning_effort: '' },
  }])
  await save.click()
  await expect(editor.getByRole('alert')).toContainText('模型配置保存失败')
  await expect(key).toHaveValue('example-gateway-key')
  await save.click()
  await expect(editor).toHaveCount(0)
  const card = page.locator('.model-grid article').getByRole('button', { name: 'deepseek-flash' })
  await card.click()
  await expect(editor).toContainText('编辑模型')
  await expect(address).toHaveValue('https://gateway.example.test/v1')
  await expect(key).toHaveValue('')
  await address.fill('https://another.example.test/v1')
  await save.click()
  await expect(editor.getByRole('alert')).toContainText('修改 API 地址需要重新填写 API Key。')
  expect(writes).toHaveLength(2)
  await key.fill('example-new-key')
  await save.click()
  await expect(editor).toHaveCount(0)
  expect(writes[2]).toMatchObject({
    name: 'deepseek-flash', model_type: 'chat',
    provider: { name: 'DeepSeek', base_url: 'https://another.example.test/v1', api_key: 'example-new-key', scope: 'tenant' },
  })
})

test('IM 集成沿用 WeKnora 四步配置并由管理员绑定成员账号', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a'
  const row = {id: 'channel', name: '企业客服', agent_id: 'agent', kind: 'wecom_bot', mode: 'websocket', status: 'active', owner_user_id: 'u', bound: false, personal_binding: false, review_note: null}
  const writes: Record<string, unknown>[] = [], mappings: unknown[] = []
  api.handle(request => {
    const url = new URL(request.url()), path = url.pathname
    if (path === root + '/me/permissions') return {body: {apis: ['enterprise_agents:manage']}}
    if (path === root + '/admin/agents') return {body: [{id: 'agent', tenant_id: 'a', name: '客服智能体', ownership: 'enterprise', can_maintain: true, status: 'published'}]}
    if (path === root + '/admin/channels') return {body: {items: url.searchParams.has('status_filter') ? [] : writes.length ? [row] : []}}
    if (path === root + '/admin/policy') return {body: {personal_external_channels: false}}
    if (path === root + '/admin/knowledge/bases') return {body: {items: []}}
    if (path === root + '/agents/agent/channels' && request.method() === 'POST') { writes.push(request.postDataJSON()); return {body: row} }
    if (path === root + '/admin/channel-members') return {body: {items: [{user_id: 'member', display_name: '张三', wecom_userid: 'zhangsan'}]}}
    if (path === root + '/admin/channels/channel/accounts') {
      if (request.method() === 'PUT') { mappings.push(request.postDataJSON()); return {body: {updated: true}} }
      return {body: {items: mappings.length ? [{user_id: 'member', display_name: '张三', external_user_id: 'zhangsan'}] : []}}
    }
  })
  await page.goto('channels')
  await expect(page.getByRole('heading', {name: 'IM 集成', exact: true})).toBeVisible()
  await page.locator('.channel-card--add').click()
  const drawer = page.locator('.setting-drawer:visible')
  await drawer.locator('.agent-field-row .t-select').click()
  await page.locator('.t-select-option:visible').filter({hasText: '客服智能体'}).click()
  await drawer.getByRole('textbox', {name: '渠道名称'}).fill('企业客服')
  await expect(drawer.locator('.im-step')).toHaveText(['1基本信息', '2连接设置', '3文件存储', '4平台凭证'])
  const next = drawer.getByRole('button', {name: '下一步', exact: true})
  for (let step = 0; step < 3; step++) await next.click()
  await drawer.getByRole('textbox', {name: 'Bot ID', exact: true}).fill('bot')
  await drawer.locator('input[type="password"]').first().fill('example-secret')
  await drawer.getByRole('button', {name: '保存', exact: true}).click()
  await expect(page.locator('.channel-card__title').filter({hasText: '企业客服'})).toBeVisible()
  expect(writes[0]).toMatchObject({kind: 'wecom_bot', personal_binding: false, config: {bot_id: 'bot', secret: 'example-secret'}})
  await page.locator('.channel-card--clickable').hover()
  await page.locator('.channel-card__more').click()
  await page.locator('.t-dropdown__item-text:visible').filter({hasText: '绑定成员账号'}).click()
  const accounts = page.locator('.setting-drawer:visible')
  await accounts.locator('.t-select').click()
  await page.locator('.t-select-option:visible').filter({hasText: '张三'}).click()
  await expect(accounts.locator('input').last()).toHaveValue('zhangsan')
  await accounts.getByRole('button', {name: '保存', exact: true}).click()
  expect(mappings).toEqual([{user_id: 'member', external_user_id: 'zhangsan'}])
  await expectResponsive(page)
})

test('MCP 发布从新增卡片保存端点并展示一次性配置', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a/admin'
  const writes: unknown[] = []
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/me/permissions') return { body: { apis: ['tools:manage'] } }
    if (path === root + '/knowledge/bases') return { body: { items: [] } }
    if (path === root + '/mcp-endpoints/endpoint/rotate-token') {
      writes.push(request.method())
      return { body: { id: 'endpoint', tenant_id: 'a', enabled: true, created_by: 'u', name: 'new-endpoint',
        description: '', tool_allowlist: [], kb_ids: [], token: 'rotated-mock-token' } }
    }
    if (path === root + '/mcp-endpoints') {
      if (request.method() === 'GET') return { body: [] }
      const input = request.postDataJSON()
      writes.push(input)
      return { body: { ...input, id: 'endpoint', tenant_id: 'a', enabled: true, created_by: 'u', token: 'one-time-mock-token' } }
    }
  })
  await page.goto('mcp-endpoints')
  await expect(page.locator('.channels-count')).toHaveText('0')
  await page.locator('.channel-card--add').click()
  const editor = page.locator('.setting-drawer:visible')
  await editor.locator('input').first().fill('new-endpoint')
  await expect(editor.locator('.endpoint-tool')).toHaveCount(6)
  await editor.getByRole('switch', { name: 'knowledge' }).click()
  await editor.getByRole('switch', { name: 'web_search' }).press('Space')
  await expect(editor.getByRole('switch', { name: 'web_fetch' })).toHaveAttribute('aria-checked', 'false')
  await editor.getByRole('button', { name: '保存', exact: true }).click()
  const snippet = editor.locator('.token-snippet').last()
  await expect(snippet).toContainText('Bearer one-time-mock-token')
  await expect(snippet).toContainText(new URL(page.url()).origin + '/mcp/endpoint')
  await editor.getByText('Claude Code', { exact: true }).click()
  await expect(snippet).toContainText('claude mcp add')
  await expect(snippet).toContainText('Bearer <TOKEN>')
  await editor.getByText('stdio', { exact: true }).click()
  await expect(snippet).toContainText('mcp-remote')
  await expect(snippet).not.toContainText('one-time-mock-token')
  const close = editor.locator('.setting-drawer__footer-right').getByRole('button', { name: '关闭' })
  await close.click()
  await expect(page.getByText(/one-time-mock-token/)).toHaveCount(0)
  const menu = page.locator('.channel-card__actions button').first()
  await page.locator('.channel-card--clickable').hover()
  await menu.click()
  await page.getByText('接入指南', { exact: true }).click()
  await expect(snippet).toContainText('Bearer <TOKEN>')
  await close.click()
  await expect(page.locator('.channel-card__title').filter({ hasText: 'new-endpoint' })).toBeVisible()
  expect(writes).toEqual([{ name: 'new-endpoint', description: '', tool_allowlist: ['knowledge', 'web_search'], kb_ids: [] }])
  await menu.focus()
  await menu.click()
  await page.getByText('轮换令牌', { exact: true }).click()
  await page.locator('.t-dialog:visible').getByRole('button', { name: /^(确认|确定)$/ }).click()
  await expect(snippet).toContainText('Bearer rotated-mock-token')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(snippet).toBeInViewport()
  await expect.poll(() => snippet.evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual(390)
  expect(writes.slice(1)).toEqual(['POST'])
})

test('企业渠道只提供七类企业机器人并说明成员绑定流程', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a'
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === root + '/me/permissions') return {body: {apis: ['enterprise_agents:manage']}}
    if (path === root + '/admin/agents') return {body: [{id: 'agent', tenant_id: 'a', name: '企业助手', ownership: 'enterprise', can_maintain: true, status: 'published'}]}
    if (path === root + '/admin/channels') return {body: {items: []}}
    if (path === root + '/admin/policy') return {body: {personal_external_channels: true}}
    if (path === root + '/admin/knowledge/bases') return {body: {items: []}}
  })
  await page.goto('channels')
  await expect(page.locator('.section-header p')).toContainText('成员可在个人 IM 接入中绑定自己的账号')
  await page.locator('.channel-card--add').click()
  const drawer = page.locator('.setting-drawer:visible')
  await expect(drawer.getByText('绑定智能体', {exact: true})).toBeVisible()
  await drawer.locator('.im-platform-select').click()
  await expect(page.locator('.t-select-option:visible')).toHaveCount(7)
  for (const name of ['微信', 'QQ', 'Telegram'])
    await expect(page.locator('.t-select-option:visible').filter({hasText: new RegExp(`^${name}$`)})).toHaveCount(0)
  await page.locator('.t-select-option:visible').filter({hasText: /^飞书$/}).click()
  await expectResponsive(page)
})

test('沙箱引擎读取部署档位并按引擎和名称筛选', async ({ page, api }) => {
  await api.signIn()
  const policy = { paused: false, exec_timeout_max_seconds: 120, skill_timeout_seconds: 120, skill_timeout_max_seconds: 600 }
  const managed = { name: 'remote', type: 'managed', default: false, available: true, reason: '' }
  const detail = { ...managed, editable: true, policy, network: 'none', image: null, remote_profile: 'node',
    workspace_quota_mb: 512, limits: { cpus: 1, pids: 128 }, background: false, build: false,
    acceptance: { checked_at: '2026-11-23T00:00:00Z', passed: true, items: [{ name: 'cpu_limit', ok: true }] } }
  let updated: typeof policy | undefined
  let providerWrite: Record<string, unknown> | undefined
  let pending = true
  const gatewayConnection = { policy_digest: 'f'.repeat(64), provider: 'e2b', file_transfer: 'snapshot',
    output_capture: 'bounded', cleanup: 'persistent', connected_at: '2026-11-23', template_revision: 'v1' }
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/admin/sandboxes') return { body: { can_manage: false,
      enabled: true, revision: 0, defaults: {}, items: [
        { name: 'isolated', type: 'docker', default: true, available: true, reason: '' },
        { name: 'pending', type: 'bwrap', default: false, available: false, reason: 'sandbox_not_accepted' }, managed,
      ] } }
    if (path === '/api/v1/tenants/a/admin/sandboxes/remote') return { body: detail }
    if (path === '/api/v1/tenants/a/admin/sandboxes/remote/connect') {
      return { body: { ...detail, connection: gatewayConnection } }
    }
    if (path === '/api/v1/tenants/a/admin/sandboxes/remote/provider') {
      if (request.method() === 'PUT') providerWrite = request.postDataJSON()
      return { body: { type: 'e2b', template: 'base', domain: 'e2b.app', revision: 'v1', has_api_key: true } }
    }
    if (path === '/api/v1/tenants/a/admin/sandboxes/remote/executions') {
      return { body: { items: pending ? [{ id: 'a'.repeat(32), state: 'cleanup_pending',
        created_at: 1, updated_at: 2 }] : [] } }
    }
    if (path.endsWith('/executions/' + 'a'.repeat(32) + '/cleanup')) {
      pending = false
      return { body: { id: 'a'.repeat(32), state: 'finished' } }
    }
    if (path === '/api/v1/tenants/a/admin/sandboxes/remote/policy' && request.method() === 'PUT') {
      updated = request.postDataJSON()
      return { body: { ...detail, policy: updated } }
    }
    if (path !== '/api/v1/tenants/a/agent-tools') return
    return { body: { tools: [], groups: [], default_tools: [], can_enable_tools: true, sandbox_profiles: [
      { name: 'isolated', type: 'docker', default: true, available: true, reason: '' },
      { name: 'pending', type: 'bwrap', default: false, available: false, reason: 'sandbox_not_accepted' },
      managed,
    ] } }
  })
  await page.goto('settings')
  await page.locator('#enterprise-navigation').getByRole('link', { name: '沙箱引擎' }).click()
  await expect(page.locator('.sandbox-card')).toHaveCount(3)
  await expect(page.locator('.sandbox-card').filter({ hasText: 'pending' })).toContainText('尚未通过隔离验收')
  await page.locator('.sandbox-type-tabs').getByText('托管网关 1', { exact: true }).click()
  await page.locator('.sandbox-card').getByRole('button', { name: '配置详情' }).click()
  const drawer = page.locator('.t-drawer')
  await expect(drawer.getByText('CPU 配额', { exact: true })).toBeVisible()
  await drawer.getByRole('button', { name: '验证连接', exact: true }).click()
  await expect(drawer.getByText('会话文件同步', { exact: true })).toBeVisible()
  await drawer.getByRole('button', { name: '供应商与实例管理', exact: true }).click()
  await expect(drawer.getByRole('button', { name: '保存供应商配置', exact: true })).toBeDisabled()
  await drawer.getByRole('button', { name: '重试回收', exact: true }).click()
  await expect(drawer.getByText('没有运行中或待回收的实例。', { exact: true })).toBeVisible()
  await drawer.locator('input[type="password"]').fill('test-gateway-key')
  await drawer.getByRole('button', { name: '保存供应商配置', exact: true }).click()
  await expect(drawer.getByText('供应商配置已保存，请重新验证连接并运行隔离验收。')).toBeVisible()
  expect(providerWrite).toMatchObject({ type: 'e2b', api_key: 'test-gateway-key' })
  await expect(drawer.locator('input[type="password"]')).toHaveValue('')
  await drawer.getByRole('button', { name: '供应商与实例管理', exact: true }).click()

  await drawer.getByRole('switch', { name: '暂停档位' }).click()
  await drawer.getByRole('button', { name: '保存策略' }).click()
  await expect(drawer.getByText('沙箱策略已保存。')).toBeVisible()
  expect(updated).toEqual({ ...policy, paused: true })
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await page.locator('.sandbox-type-tabs').getByText('Docker 1', { exact: true }).click()
  await expect(page.locator('.sandbox-card')).toContainText('isolated')
  await page.getByRole('textbox', { name: '搜索' }).fill('not-matching')
  await expect(page.locator('.sandbox-card')).toHaveCount(0)
  await expectResponsive(page)
})

test('企业知识库确认上传、切换目标目录并保留本地文件夹层级', async ({ page, api }, testInfo) => {
  page.setDefaultTimeout(15000)
  await api.signIn()
  const root = '/api/v1/tenants/a/admin/knowledge/bases', kb = root + '/kb'
  const base = { id: 'kb', tenant_id: 'a', ownership: 'enterprise', shared: false, name: '目录测试',
    description: '', type: 'document', visibility: 'tenant', knowledge_count: 0, can_manage: true }
  const documents: Array<{ filename: string; folder_path: string } & Record<string, unknown>> = []
  let created = ''
  const node = (path: string, children: unknown[] = []) => ({
    path, name: path.split('/').at(-1), document_count: documents.filter(doc => doc.folder_path === path).length,
    total_count: documents.filter(doc => doc.folder_path === path || doc.folder_path.startsWith(path + '/')).length, children,
  })
  api.handle(request => {
    const url = new URL(request.url())
    if (url.pathname === root) return { body: { items: [base] } }
    if (url.pathname === kb + '/folders') {
      if (request.method() === 'POST') {
        created = request.postDataJSON().path
        return { status: 201, body: { path: created } }
      }
      const nested = created + '/local/nested'
      return { body: { root_document_count: 0, total_document_count: documents.length,
        folders: created ? [node(created, documents.some(doc => doc.folder_path === nested)
          ? [node(created + '/local', [node(nested)])] : [])] : [] } }
    }
    if (url.pathname === kb + '/documents') {
      if (request.method() === 'POST') {
        const parts = request.postData()?.match(/name="filename"\r\n\r\n([^\r]+)\r\n/)
        const name = parts?.[1] ?? ''
        expect(['目标/plain.txt', '目标/local/nested/nested.txt']).toContain(name)
        const cut = name.lastIndexOf('/')
        const document = { id: String(documents.length + 1), kb_id: 'kb', filename: name.slice(cut + 1),
          file_type: 'txt', status: 'active', parse_status: 'pending', folder_path: name.slice(0, cut),
          summary: null, tag_ids: [], current_version: null, latest_version: null, created_at: '', updated_at: '' }
        documents.push(document)
        return { status: 201, body: { document, deduplicated: false } }
      }
      const folder = url.searchParams.get('folder_path') || ''
      const keyword = url.searchParams.get('keyword') || ''
      const recursive = url.searchParams.get('folder_recursive') === 'true'
      const items = documents.filter(doc => doc.filename.includes(keyword) &&
        (doc.folder_path === folder || (recursive && (!folder || doc.folder_path.startsWith(folder + '/')))))
      return { body: { items, total: items.length } }
    }
  })
  await page.goto('knowledge/kb/content')
  const tree = page.locator('.kb-folder-tree')
  await tree.getByRole('button', { name: '新建子目录' }).click()
  const dialog = page.locator('.t-dialog:visible')
  await dialog.getByRole('textbox').fill('目标')
  await dialog.getByRole('button', { name: '创建', exact: true }).click()
  await expect(tree.locator('.kb-folder-row.active')).toContainText('目标')

  const fileInput = page.locator('.doc-filter-actions input[type="file"]:not([webkitdirectory])')
  const upload = page.getByRole('dialog', { name: '上传文档确认' })
  const plain = {
    name: 'plain.txt', mimeType: 'text/plain', buffer: Buffer.from('plain'),
  }
  await fileInput.setInputFiles(plain)
  await expect(upload.getByText('plain.txt', { exact: true })).toBeVisible()
  await expect(upload.getByText('使用知识库默认配置')).toBeVisible()
  await expect(upload.getByRole('button', { name: '更改上传位置' })).toContainText('目标')
  await expect(upload.getByRole('button', { name: '关闭', exact: true })).toBeFocused()
  await page.setViewportSize({ width: 375, height: 740 })
  await expect(upload.getByRole('button', { name: '确认上传并解析' })).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(upload).toHaveCount(0)
  expect(documents).toHaveLength(0)
  await page.setViewportSize({ width: 1440, height: 900 })

  await tree.locator('.kb-folder-row').first().click()
  await fileInput.setInputFiles(plain)
  await upload.getByRole('button', { name: '更改上传位置' }).click()
  await page.locator('.upload-destination-popup:visible').getByRole('button', { name: '目标', exact: true }).press('Enter')
  await expect(upload.getByRole('button', { name: '更改上传位置' })).toContainText('目标')
  await upload.getByRole('button', { name: '继续添加' }).click()
  await expect(page.getByText('上传文件夹', { exact: true })).toBeVisible()
  const [chooser] = await Promise.all([
    page.waitForEvent('filechooser'),
    page.getByText('上传文档', { exact: true }).click(),
  ])
  await chooser.setFiles({
    name: 'discard.txt', mimeType: 'text/plain', buffer: Buffer.from('discard'),
  })
  await upload.getByRole('listitem').filter({ hasText: 'discard.txt' }).getByRole('button', { name: '移除' }).click()
  await upload.getByRole('button', { name: '确认上传并解析' }).click()
  await expect.poll(() => documents.length).toBe(1)
  await tree.locator('.kb-folder-row').filter({ hasText: '目标' }).click()
  const list = page.locator('.doc-list-view')
  await expect(list.getByRole('button', { name: 'plain.txt', exact: true })).toBeVisible()
  await list.getByRole('button', { name: 'plain.txt · 操作' }).click()
  const menu = page.locator('.card-more:visible')
  await expect(menu.getByRole('button', { name: '删除文档' })).toBeVisible()
  await expect(menu.getByText('取消解析', { exact: true })).toHaveCount(0)
  await page.keyboard.press('Escape')

  await page.getByRole('button', { name: '卡片视图', exact: true }).click()
  const cards = page.locator('.doc-card-view')
  await expect(cards.getByRole('button', { name: 'plain.txt', exact: true })).toBeVisible()
  await expect(list).toHaveCount(0)
  const local = testInfo.outputPath('local')
  mkdirSync(join(local, 'nested'), { recursive: true })
  writeFileSync(join(local, 'nested', 'nested.txt'), 'nested')
  await page.locator('.doc-filter-actions input[webkitdirectory]').setInputFiles(local)
  await expect(upload).toContainText('local/nested')
  await upload.getByRole('button', { name: '确认上传并解析' }).click()
  await expect.poll(() => documents.length).toBe(2)
  await cards.getByRole('button', { name: 'local', exact: true }).click()
  await page.getByRole('button', { name: '列表视图', exact: true }).click()
  await list.getByRole('button', { name: 'nested', exact: true }).click()
  await expect(list.getByRole('button', { name: 'nested.txt', exact: true })).toBeVisible()
  await expect(page.locator('.doc-folder-path')).toContainText('nested')
  await page.locator('.doc-folder-path').getByRole('button', { name: '目标', exact: true }).click()
  await expect(list.getByRole('button', { name: 'plain.txt', exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: '搜索文档名称...' }).fill('nested')
  await expect(list.getByRole('button', { name: 'nested.txt', exact: true })).toBeVisible()
  await expect(list.getByRole('button', { name: 'plain.txt', exact: true })).toHaveCount(0)
  await expectResponsive(page)
})


test('企业管理员可新增编辑删除沙箱引擎配置', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a/admin/sandboxes'
  const defaults = { type: 'docker', image: 'python:3.11-slim', memory_mb: 512, cpus: 1, pids: 128,
    workspace_quota_mb: 512, exec_timeout_max_seconds: 120, skill_timeout_seconds: 120, skill_timeout_max_seconds: 600 }
  let revision = 0
  let failSave = true
  let record: Record<string, unknown> | undefined
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/auth/me') return { body: { success: true, data: {
      user: { id: 'u', username: 'Admin', email: 'admin@example.test', tenant_id: 'a', is_platform_admin: false },
      tenant: { id: 'a', name: 'Acme' },
      memberships: [{ tenant_id: 'a', tenant_name: 'Acme', role: 'admin', entries: ['workspace', 'enterprise'] }],
    } } }
    if (path === root && request.method() === 'GET') return { body: { items: record ? [record] : [],
      can_manage: true, enabled: true, revision, defaults: { docker: defaults } } }
    if (path === root && request.method() === 'POST' || path === root + '/new/configuration') {
      const body = request.postDataJSON()
      expect(body.revision).toBe(revision)
      if (failSave) {
        failSave = false
        return { status: 503, body: { error: { code: 'service_unavailable', message: 'sandbox_configuration_write_failed' } } }
      }
      revision++
      record = { name: 'new', display_name: body.values.display_name, description: body.values.description,
        type: 'docker', default: false, available: true, reason: '', editable: true, revision,
        configuration: body.values, policy: { paused: false, exec_timeout_max_seconds: 120,
          skill_timeout_seconds: 120, skill_timeout_max_seconds: 600 }, network: 'none', image: body.values.image,
        remote_profile: null, workspace_quota_mb: 512, limits: { cpus: 1 }, acceptance: null }
      return { status: request.method() === 'POST' ? 201 : 200, body: record }
    }
    if (path === root + '/new' && request.method() === 'DELETE') {
      expect(new URL(request.url()).searchParams.get('revision')).toBe(String(revision))
      record = undefined; revision++
      return { status: 204, body: null }
    }
    if (path === root + '/new' && record) return { body: record }
  })
  await page.goto('settings')
  await page.locator('#enterprise-navigation').getByRole('link', { name: '沙箱引擎' }).click()
  await page.getByRole('button', { name: '添加沙箱', exact: true }).click()
  let editor = page.locator('.sandbox-config-drawer')
  await expect(editor.getByRole('button', { name: '保存配置', exact: true })).toBeDisabled()
  await editor.getByRole('textbox', { name: '沙箱名称', exact: true }).fill('测试 Docker')
  await editor.getByRole('textbox', { name: '运行镜像', exact: true }).fill('python:3.12-slim')
  await page.screenshot({ path: '/tmp/nexus-sandbox-config-editor.png' })
  await editor.getByRole('button', { name: '保存配置', exact: true }).click()
  const failure = editor.getByRole('alert').filter({ hasText: '配置服务不可用或共享目录不可写' })
  await expect(failure).toBeInViewport()
  await expect(editor.getByRole('textbox', { name: '沙箱名称', exact: true })).toHaveValue('测试 Docker')
  await expect(page.locator('.sandbox-card')).toHaveCount(0)
  await editor.getByRole('button', { name: '保存配置', exact: true }).click()
  await expect(page.locator('.sandbox-card')).toContainText('测试 Docker')
  await page.keyboard.press('Escape')
  await page.locator('.sandbox-card').click()
  editor = page.locator('.sandbox-config-drawer')
  await expect(editor.getByRole('textbox', { name: '运行镜像', exact: true })).toHaveValue('python:3.12-slim')
  await editor.getByRole('textbox', { name: '沙箱名称', exact: true }).fill('修改 Docker')
  await editor.getByRole('button', { name: '保存配置', exact: true }).click()
  await expect(page.locator('.sandbox-card')).toContainText('修改 Docker')
  await page.keyboard.press('Escape')
  await page.locator('.sandbox-card').getByRole('button', { name: '更多', exact: true }).click()
  await page.getByText('删除沙箱', { exact: true }).click()
  await page.getByRole('button', { name: '删除沙箱', exact: true }).click()
  await expect(page.locator('.sandbox-card')).toHaveCount(0)
})

test('工具管理中文展示与整项启停', async ({ page, api }, testInfo) => {
  await api.signIn()
  const root='/api/v1/tenants/a', disabled=new Set<string>()
  const tools=['bash','job_start'].map(name=>({name,description:'English tool description',group:'sandbox',
    builtin:true,read_only:false,requires_approval:false,side_effects:true,risk_level:'medium',enabled_in_tenant:true,disabled:false}))
  api.handle(request=>{
    const path=new URL(request.url()).pathname
    if(path===root+'/me/permissions') return {body:{apis:['tools:manage']}}
    if(path===root+'/admin/agent-tools') return {body:{tools:tools.map(tool=>({...tool,disabled:disabled.has(tool.name),enabled_in_tenant:!disabled.has(tool.name)})),groups:['sandbox'],public_tools:[{name:'shell',tier:'base',actions:{run:'bash',start:'job_start'}}],default_tools:[],can_enable_tools:true}}
    if(path.startsWith(root+'/admin/builtin-disabled/tool/')) {
      const name=path.split('/').at(-1)!
      if(request.method()==='PUT') disabled.add(name);else disabled.delete(name)
      return {status:204,body:null}
    }
  })
  await page.goto('tools')
  const master=page.locator('.tool-group-header [role=switch]')
  await expect(page.locator('.tier-grid h2')).toHaveText('基础')
  await expect(page.locator('.tool-group-header')).toContainText('shell')
  await expect(page.locator('.tool-group [role=switch]')).toHaveCount(1)
  await expect(page.locator('.operation-list')).toHaveCount(0)
  await expect(page.locator('.tool-use')).toContainText('执行命令')
  await master.click()
  await page.locator('.t-dialog:visible').getByRole('button',{name:/^(确认|确定)$/}).click()
  await expect(master).toHaveAttribute('aria-checked','false')
  expect([...disabled]).toEqual(['bash', 'job_start'])
  await master.click()
  await expect(master).toHaveAttribute('aria-checked','true')
  expect(disabled.size).toBe(0)
  await expectResponsive(page)
  await page.screenshot({path:testInfo.outputPath('tool-group-switches.png')})
})

test('智能体工具配置中文单开关保存全部绑定', async ({ page, api }, testInfo) => {
  await api.signIn()
  const root='/api/v1/tenants/a'
  const writes:Record<string,unknown>[]=[]
  const row:Record<string,unknown>={id:'agent-tools',tenant_id:'a',ownership:'enterprise',can_maintain:true,name:'工具联动测试',description:'',
    status:'active',runtime_type:'native',instructions:'测试工具配置',model_profile_id:'model-1',
    budgets:{},resource_bindings:[],created_at:'',updated_at:''}
  const tools=['bash','job_start','read_file'].map(name=>({name,description:'English tool description',group:'sandbox',
    builtin:true,read_only:false,requires_approval:false,side_effects:true,risk_level:'medium',enabled_in_tenant:true,disabled:false}))
  api.handle(request=>{
    const path=new URL(request.url()).pathname
    if(path===root+'/me/permissions') return {body:{apis:['enterprise_agents:manage','tools:manage']}}
    if(path===root+'/admin/agents') return {body:[row]}
    if(path===root+'/admin/agents/agent-tools') {
      if(request.method()==='PUT') {const body=request.postDataJSON();writes.push(body);Object.assign(row,body)}
      return {body:row}
    }
    if(path===root+'/admin/model-settings') return {body:{providers:[],defaults:{},can_manage_tenant:true}}
    if(path===root+'/admin/agent-tools') return {body:{tools,groups:['sandbox'],
      public_tools:[{name:'read',tier:'base',actions:{file:'read_file'}},
        {name:'shell',tier:'base',actions:{run:'bash',start:'job_start'}}], default_tools:[],can_enable_tools:true,
      group_info:[{id:'sandbox',label:'Sandbox',default_enabled:false,locked:false,tool_count:2,planned:'',available:true,reason:''}]}}
    if(path===root+'/admin/knowledge/bases') return {body:{items:[]}}
    if(path===root+'/skills') return {body:[]}
  })
  await page.goto('agents')
  await page.locator('.resource-directory-card').filter({hasText:'工具联动测试'}).click()
  const editor=page.locator('.agent-editor-shell')
  await editor.locator('.settings-nav').getByRole('button',{name:/工具配置/}).click()
  const shell=editor.locator('.tool-group--shell')
  const master=shell.locator('.tool-master-switch')
  const read=editor.locator('.tool-group--read .tool-master-switch')
  await expect(master).toHaveAttribute('aria-checked','false')
  await master.click()
  await expect(master).toHaveAttribute('aria-checked','true')
  await expect(read).toHaveAttribute('aria-checked','false')
  await expect(shell).toContainText('执行命令、运行脚本或管理后台任务。')
  await expect(editor.locator('.tool-group--read [role=switch]')).toHaveCount(1)
  await expect(shell.locator('[role=switch]')).toHaveCount(1)
  await expect(shell.locator('details')).toHaveCount(0)
  await expect(editor.locator('.effective-chip-label:visible')).toHaveText(['shell'])
  await page.screenshot({path:testInfo.outputPath('agent-tool-switches.png')})
  await editor.getByRole('button',{name:'保存并关闭',exact:true}).click()
  await expect(editor).toHaveCount(0)
  expect(writes).toHaveLength(1)
  expect(writes[0]).toMatchObject({resource_bindings:[{kind:'tool',resource_id:'bash'},{kind:'tool',resource_id:'job_start'}]})
})

test('空间运行配置只提交六项默认值', async ({ page, api }) => {
  await api.signIn()
  const defaults = { budgets: { max_seconds: 600, max_rounds: 12, max_tokens: 0, max_output_tokens: 2048,
    model_timeout_seconds: 60 }, behavior: { model_retries: 2 } }
  const writes: Record<string, unknown>[] = []
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/tenants/a/admin') return { body: { id: 'a', code: 'ACME', name: 'Acme', description: '', role: 'owner', status: 'active', created_at: '2026-12-06T00:00:00Z' } }
    if (/\/tenants\/[^/]+\/runtime-settings$/.test(path)) {
      if (request.method() === 'PUT') writes.push(request.postDataJSON())
      return { body: { version: writes.length + 1, defaults,
        fields: { budgets: [{ name: 'max_seconds', min: 1, max: 86400, integer: false }],
          behavior: [{ name: 'model_retries', min: 0, max: 5, integer: true }] } } }
    }
  })
  await page.goto('enterprise')
  await page.locator('.t-tabs__nav-item').filter({ hasText: '运行配置' }).click()
  await expect(page.locator('#default-model_retries')).toBeEnabled()
  await expect(page.locator('#cap-max_seconds')).toHaveCount(0)
  await page.getByRole('button', { name: '保存配置', exact: true }).click()
  await expect.poll(() => writes.length).toBe(1)
  expect(writes[0]?.defaults).toEqual(defaults)
  expect(Object.keys(writes[0]!).sort()).toEqual(['defaults', 'expected_version'])
  expect(api.requests.some(path => path.includes('/api/v1/platform/runtime-settings'))).toBe(false)
  await expectResponsive(page)
})

test('Wiki 与 GraphRAG 分别使用 Wiki/图谱和实体/图谱双页签', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a/admin/knowledge/bases'
  const base = '/api/v1/tenants/a/knowledge/bases/kb'
  const graph = base + '/graph'
  const build = {
    id: 'build', state: 'ready', mode: 'microsoft_graphrag', stage: 'done', progress: {},
    entity_count: 2, relation_count: 1, community_count: 1, error: null, attempts: 1,
    created_at: '2026-12-12T10:00:00Z', updated_at: '2026-12-12T10:05:00Z',
  }
  const bases = [
    { id: 'kb', name: '图谱测试', strategy: { graph: true, wiki: false } },
    { id: 'kb2', name: 'Wiki 测试', strategy: { graph: false, wiki: true } },
  ].map(item => ({
    ...item, tenant_id: 'a', ownership: 'enterprise', shared: false, description: '',
    type: 'document', visibility: 'tenant', knowledge_count: 0, can_manage: true, can_edit: true,
    indexing_strategy: item.strategy,
  }))
  const sharedRoot = '/api/v1/tenants/a/knowledge/bases'
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === root || path === sharedRoot) return { body: { items: bases } }
    if (path === '/api/v1/tenants/a/knowledge/shared-bases') return { body: { items: [] } }
    if (path === '/api/v1/tenants/a/knowledge/parser-engines') return { body: { data: [] } }
    for (const item of bases) {
      if (path === sharedRoot + '/' + item.id) return { body: item }
      if ([root, sharedRoot].some(base => path === base + '/' + item.id + '/folders')) {
        return { body: { root_document_count: 0, total_document_count: 0, folders: [] } }
      }
      if ([root, sharedRoot].some(base => path === base + '/' + item.id + '/documents')) {
        return { body: { items: [], total: 0 } }
      }
    }
    if (path.endsWith('/tags')) return { body: { items: [] } }
    if (path.endsWith('/wiki/stats')) return { body: {
      pending_tasks: 0, failed_tasks: 0, pending_issues: 0, pending_index_pages: 0, failed_index_pages: 0,
      ready_index_pages: 1, is_active: false, recent_tasks: [], recent_index_failures: [],
    } }
    if (path.endsWith('/wiki/tasks')) return { body: { total: 1, items: [{
      id: 'task', document_id: 'doc', document_name: '星河.md', version_id: 'version', action: 'synthesize',
      state: 'done', attempts: 1, last_error: null, available_at: '2026-12-12T10:00:00Z',
      created_at: '2026-12-12T10:00:00Z', updated_at: '2026-12-12T10:01:00Z',
    }] } }
    if (path.endsWith('/wiki/graph')) return { body: { nodes: [], edges: [] } }
    if (path.includes('/wiki/')) return { body: { pages: [], folders: [], groups: [], total: 0 } }
    if (path === graph) return { body: {
      enabled: true, ready: build, latest: null, history: [build], unindexed_documents: 2,
      config: { mode: 'microsoft_graphrag', store: 'builtin', model_id: null, entity_types: [], relation_types: [], instructions: '' },
    } }
    if (path === graph + '/overview') return { body: {
      nodes: [
        { id: 'a', name: '订单系统', type: '系统', description: '处理订单。', degree: 1 },
        { id: 'b', name: '统一认证', type: '服务', description: '提供登录。', degree: 1 },
      ],
      edges: [{ id: 'ab', source: 'a', target: 'b', description: '依赖统一认证。', keywords: [], weight: 1 }],
      build, communities: [], truncated: false,
    } }
    if (path === graph + '/browse') {
      const resource = new URL(request.url()).searchParams.get('resource') || 'entities'
      const items = resource === 'entities' ? [
        { id: 'a', name: '订单系统', type: '系统', description: '处理订单。', degree: 1, source_count: 1 },
        { id: 'b', name: '统一认证', type: '服务', description: '提供登录。', degree: 1, source_count: 1 },
      ] : resource === 'relations' ? [
        { id: 'ab', source: '订单系统', target: '统一认证', description: '依赖统一认证。', keywords: [], weight: 1, source_count: 1 },
      ] : resource === 'segments' ? [
        { id: 'segment', document_name: '架构.md', ordinal: 1, section: ['访问控制'], content: '订单系统依赖统一认证。' },
      ] : [
        { id: 'community', level: 1, title: '订单与认证', size: 2, summary: '订单系统依赖统一认证。' },
      ]
      return { body: { resource, items, total: items.length, offset: 0, limit: 20, build, restricted: false } }
    }
  })

  await page.goto('knowledge/kb/content')
  const input = page.locator('.doc-filter-actions input[type="file"]:not([webkitdirectory])')
  await expect(input).toHaveCount(1)
  await page.getByRole('tab', { name: '实体', exact: true }).click()
  await expect(input).toHaveCount(0)
  await expect(page.locator('.kb-view-tab.indexing')).toHaveCount(0)
  await expect(page.getByText(/尚未进入图谱/)).toHaveCount(0)
  const graphTabs = page.locator('.graph-tabs')
  await expect(graphTabs.getByRole('tab')).toHaveText(['实体', '关系', '分段', '社区', '构建状态'])
  const canvas = page.getByRole('group', { name: /实体关系图/ })
  await expect(canvas).toHaveCount(0)
  await expect(page.locator('.graph-data').getByText('订单系统')).toBeVisible()
  await graphTabs.getByRole('tab', { name: '关系' }).click()
  await expect(page.getByText('依赖统一认证。').first()).toBeVisible()
  await graphTabs.getByRole('tab', { name: '分段' }).click()
  await expect(page.getByText('架构.md')).toBeVisible()
  await graphTabs.getByRole('tab', { name: '社区' }).click()
  await expect(page.getByText('订单与认证')).toBeVisible()
  await graphTabs.getByRole('tab', { name: '构建状态' }).click()
  await expect(page.getByText('最近构建')).toBeVisible()
  await expect(page.getByText('Microsoft GraphRAG')).toBeVisible()
  await page.getByRole('tab', { name: '图谱', exact: true }).click()
  await expect(page.locator('.graph-visualization .entity-graph')).toBeVisible()
  await expect(canvas.locator('line')).toHaveCount(1)
  await canvas.getByRole('button', { name: '订单系统' }).press('Enter')
  await expect(page.getByRole('complementary', { name: '实体详情' })).toContainText('依赖统一认证。')
  await expect(page.getByText(/关系图仅展示部分/)).toHaveCount(0)
  await page.getByRole('tab', { name: '文档' }).click()
  await expect(input).toHaveCount(1)
  await expect(canvas).toHaveCount(0)

  await page.goto('knowledge/kb2/content')
  const wikiTab = page.getByRole('tab', { name: 'Wiki', exact: true })
  await wikiTab.click()
  await expect(wikiTab).toHaveAttribute('aria-selected', 'true')
  await expect(page).toHaveURL(/tab=wiki$/)
  await page.getByRole('button', { name: /状态与任务/ }).click()
  await expect(page.getByText('Wiki 状态与任务')).toBeVisible()
  await expect(page.getByText('星河.md')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('tab', { name: '图谱', exact: true }).click()
  await expect(page.locator('.wiki-graph-canvas')).toBeVisible()
  await expect(page).toHaveURL(/tab=graph$/)
  await page.getByRole('tab', { name: 'Wiki', exact: true }).click()
  await expect(page.locator('.wiki-graph-canvas')).toHaveCount(0)
  await expect(page).toHaveURL(/tab=wiki$/)
})

test('企业 Codex 编辑器回显限制，切回原生时清除提示词并保留限制', async ({ page, api }) => {
  await api.signIn()
  const root = '/api/v1/tenants/a'
  const writes: unknown[] = []
  const limits = { startup_timeout_seconds: 45, strict_isolation: true, network_access: false }
  const row = {
    id: 'codex-demo', tenant_id: 'a', ownership: 'enterprise', can_maintain: true, name: '企业业务助手',
    description: '', status: 'active', runtime_type: 'codex', instructions: '研究助手', model_profile_id: 'model-1',
    budgets: { codex: { mode: 'custom', ...limits } }, resource_bindings: [], created_at: '', updated_at: '',
  }
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === root + '/me/permissions') return { body: { apis: ['enterprise_agents:manage', 'tools:manage'] } }
    if (path === root + '/admin/agents') return { body: [row] }
    if (path === root + '/admin/agents/codex-demo') {
      if (request.method() === 'PUT') writes.push(request.postDataJSON())
      return { body: row }
    }
    if (path === root + '/admin/model-settings') return { body: { providers: [], defaults: {}, can_manage_tenant: true } }
    if (path === root + '/admin/agent-tools') return { body: {
      tools: [], groups: [], default_tools: [], can_enable_tools: true,
      codex: { custom_mode: true, authoring_tools: [], mcp_configured: true, startup_timeout_seconds: 15, strict_isolation: false, network_access: true },
    } }
    if (path === root + '/admin/knowledge/bases') return { body: { items: [] } }
    if (path === root + '/skills') return { body: [] }
  })
  await page.goto('agents')
  await page.locator('.resource-directory-card').filter({ hasText: row.name }).click()
  const editor = page.locator('.agent-editor-shell')
  await expect(editor.getByRole('radio', { name: /^平台定制/ })).toBeChecked()
  await expect(editor.locator('#codex-timeout')).toHaveValue('45')
  await expect(editor.getByRole('switch', { name: '严格隔离' })).toBeChecked()
  const prompt = editor.locator('.settings-nav').getByRole('button', { name: /提示词/ })
  await expect(prompt).toBeVisible()
  await editor.getByRole('radio', { name: /^Codex 默认/ }).click()
  await expect(prompt).toHaveCount(0)
  page.once('dialog', dialog => dialog.accept())
  await editor.getByRole('button', { name: '保存并关闭', exact: true }).click()
  await expect(editor).toHaveCount(0)
  expect(writes).toMatchObject([{ instructions: '', budgets: { codex: { mode: 'original', ...limits } } }])
})
