import { test, expect, expectResponsive } from './fixtures'

test('员工应用登录入口独立且可在手机宽度使用', async ({ page }) => {
  await page.goto('/login')
  await expect(page.locator('input[type="password"]')).toBeVisible()
  await expect(page).toHaveURL(/5193\/login$/)
  await expectResponsive(page)
})

test('旧解析书签只显示显式管理链接，不读取治理配置', async ({ page, api }) => {
  await api.signIn()
  const boot: Record<string, unknown> = {
    '/api/v1/tenants/a/knowledge/bases': { items: [] },
    '/api/v1/tenants/a/knowledge/shared-bases': { items: [] },
    '/api/v1/agents': { data: [] },
    '/api/v1/shared-agents': { success: true, data: [] },
    '/api/v1/tenants/a/model-settings': { providers: [], defaults: {}, can_manage_tenant: true },
    '/api/v1/web-search-providers': { data: [] },
    '/api/v1/shared-spaces': [],
    '/api/v1/tenants/a/sessions': [],
    '/api/v1/me/invitations/pending-count': { count: 0 },
  }
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET' && Object.hasOwn(boot, path)) return { body: boot[path] }
    if (request.method() === 'GET' && new URL(request.url()).pathname === '/api/v1/system/capabilities') return { body: { data: { capabilities: {}, edition: 'community' } } }
  })
  await page.goto('/platform/settings?section=parser')
  const link = page.locator('a[href$="/enterprise/parsers"]')
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/enterprise/parsers')
  await expect(link).toHaveAttribute('target', '_blank')
  await expect(page).toHaveURL(/5193\/platform\/settings\?section=parser$/)
  expect(api.requests.some(path => /parser-engine|\/admin\//.test(path))).toBe(false)
  await expectResponsive(page)
})


function bootWorkspace(api: import('./fixtures').ApiMock) {
  api.handle(request => {
    const path = new URL(request.url()).pathname
    const boot: Record<string, unknown> = {
      '/api/v1/tenants/a/knowledge/bases': { items: [] },
      '/api/v1/tenants/a/knowledge/shared-bases': { items: [] },
      '/api/v1/tenants/a/agents': [], '/api/v1/agents': { data: [] },
      '/api/v1/shared-agents': { success: true, data: [] },
      '/api/v1/tenants/a/model-settings': { providers: [], defaults: {}, can_manage_tenant: true },
      '/api/v1/web-search-providers': { data: [] }, '/api/v1/tenants/a/sessions': [],
      '/api/v1/shared-spaces': [],
      '/api/v1/me/invitations/pending-count': { count: 0 },
    }
    if (request.method() === 'GET' && path in boot) return { body: boot[path] }
    if (path === '/api/v1/system/capabilities') return { body: { data: { capabilities: { agents: { supported: true } }, edition: 'community' } } }
  })
}

test('对话输入框正常初始化，打开命令面板可加载知识库', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const vueErrors: string[] = []
  page.on('console', message => {
    if (message.type() === 'error' && message.text().startsWith('[Nexus] Unhandled Vue error:')) {
      vueErrors.push(message.text())
    }
  })

  const knowledgeBasesPath = '/api/v1/tenants/a/knowledge/bases'
  const waitForKnowledgeBases = () => page.waitForResponse(
    response => new URL(response.url()).pathname === knowledgeBasesPath && response.ok(),
  )
  await Promise.all([waitForKnowledgeBases(), page.goto('/')])
  await expect(page.getByTestId('chat-composer').locator('textarea')).toBeVisible()

  await Promise.all([
    waitForKnowledgeBases(),
    page.keyboard.press('Control+k'),
  ])
  await expect(page.locator('.cmdk__input')).toBeVisible()
  expect(vueErrors).toEqual([])
})

test('欢迎页后台预热时仍会即时回显首条消息', async ({ page, api }) => {
  test.setTimeout(120_000)
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  const session = { id: 's1', agent_id: 'agent', title: '你好' }
  const timestamp = '2026-12-06T00:00:00Z'
  const run = { id: 'r1', tenant_id: 'a', session_id: 's1', principal_id: 'u', status: 'queued',
    attempt: 0, error_code: null, error_message: null, created_at: timestamp, started_at: null,
    ended_at: null, queue_position: null, attention_required: false }
  let releaseWarm!: () => void
  let releaseCreate!: () => void
  const warming = new Promise<void>(resolve => { releaseWarm = resolve })
  const creating = new Promise<void>(resolve => { releaseCreate = resolve })
  api.handle(async request => {
    const path = new URL(request.url()).pathname
    const method = request.method()
    if (path === `${root}/agents`) return { body: [{ id: 'agent', name: 'Agent', status: 'active' }] }
    if (method === 'POST' && path === `${root}/agents/agent/prepare`) {
      await warming
      return { status: 204, body: null }
    }
    if (path === `${root}/sessions`) {
      if (method === 'GET') return { body: [session] }
      await creating
      return { status: 201, body: session }
    }
    if (path === `${root}/sessions/s1/runs`) return { status: 202, body: run }
    if (path === `${root}/runs/r1`) return { body: run }
  })
  await page.route(`**${root}/runs/r1/events`, route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
  try {
    await page.goto('/platform/creatChat')
    await expect.poll(() => api.requests.includes(`POST ${root}/agents/agent/prepare`), { timeout: 60_000 }).toBe(true)
    const composer = page.getByTestId('chat-composer').locator('textarea')
    await composer.fill('你好')
    await composer.press('Enter')
    const transcript = page.getByTestId('chat-transcript')
    await expect(transcript.getByText('你好', { exact: true })).toBeVisible()
    const waiting = page.getByTestId('chat-run-activity')
    await expect(waiting).toContainText('正在思考')
    await expect(waiting.locator('[data-icon=agent]')).toBeVisible()
    await expect(waiting).toContainText('正在准备回复')
    releaseCreate()
    await expect(page).toHaveURL(/chat\/s1$/)
    await expect(composer).toBeVisible()
    await expect(waiting).toContainText('正在思考')
    await expect.poll(() => api.requests.includes(`POST ${root}/sessions/s1/prepare`)).toBe(true)
  } finally {
    releaseWarm()
    releaseCreate()
  }
})

test('运行中补充消息进入对话并显示原 Run 的模型确认', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  const timestamp = '2026-12-06T00:00:00Z'
  const run = { id: 'r1', tenant_id: 'a', session_id: 's1', principal_id: 'u', status: 'running',
    attempt: 1, error_code: null, error_message: null, created_at: timestamp, started_at: timestamp,
    ended_at: null, queue_position: null, attention_required: false }
  let accepted = false
  let toolFinished = false
  let draftStarted = false
  let secondToolStarted = false
  let settled = false
  const progress = '已获取部署清单。'.repeat(24) + '\n正在核对上海环境的服务状态。'
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === `${root}/sessions`) return { body: [{ id: 's1', agent_id: 'agent', title: '检查部署' }] }
    if (path === `${root}/sessions/s1/messages`) return { body: {
      messages: [
        { id: 'm1', run_id: run.id, sequence: 1, role: 'user', content: '检查部署', created_at: timestamp },
        ...(settled ? [
          { id: 'steer1', run_id: run.id, sequence: 2, role: 'user', content: '只检查上海环境', created_at: timestamp },
          { id: 'm3', run_id: run.id, sequence: 3, role: 'assistant', content: '检查完成。', created_at: timestamp },
        ] : []),
      ],
      latest_run: settled ? { ...run, status: 'completed', ended_at: timestamp } : run, blocked: null,
    } }
    if (path === `${root}/runs/r1`) return { body: settled ? { ...run, status: 'completed', ended_at: timestamp } : run }
    if (path === `${root}/runs/r1/trajectory` || path === `${root}/native/sessions/s1/tool-grants`) return { body: [] }
    if (path === `${root}/artifacts`) return { body: { items: [] } }
    if (path === `${root}/native/runs/r1/steer` && request.method() === 'POST') {
      accepted = request.postDataJSON().content === '只检查上海环境'
      return { status: 202, body: { id: 'steer1', status: 'queued' } }
    }
  })
  await page.route(`**${root}/runs/r1/events`, async route => {
    const events: { event_type: string; payload: Record<string, unknown> }[] = [
      { event_type: 'memory.used', payload: { entries: [{ id: 'm', title: '回复偏好' }] } },
      { event_type: 'tool.started', payload: { invocation_id: 'c1', name: 'read_file' } },
      { event_type: 'tool.progress', payload: { invocation_id: 'c1', text: progress } },
    ]
    if (toolFinished) events.push(
      { event_type: 'tool.completed', payload: { invocation_id: 'c1', summary: '已检查' } },
      { event_type: 'reasoning.delta', payload: { turn: 2, text: '先确认上海工作区的部署范围。' } },
    )
    if (draftStarted) events.push(
      { event_type: 'message.delta', payload: { turn: 2, text: '收到，我只检查上海环境。' } },
    )
    if (secondToolStarted) events.push(
      { event_type: 'reasoning.completed', payload: { turn: 2, text: '先确认上海工作区的部署范围。' } },
      { event_type: 'message.completed', payload: { turn: 2, text: '收到，我只检查上海环境。', interim: true } },
      { event_type: 'tool.started', payload: { invocation_id: 'c2', name: 'search_knowledge' } },
    )
    if (settled) events.push(
      { event_type: 'tool.completed', payload: { invocation_id: 'c2', summary: '已检索' } },
      { event_type: 'message.completed', payload: { turn: 3, text: '检查完成。' } },
      { event_type: 'run.completed', payload: {} },
    )
    const after = Number(route.request().headers()['last-event-id'] || 0)
    const body = events.map((event, i) => ({
      ...event, sequence: i + 1, event_id: `e${i}`, run_id: run.id, occurred_at: timestamp,
    })).slice(after).map(event => `event: run.event\ndata: ${JSON.stringify(event)}\n\n`).join('')
    await route.fulfill({ contentType: 'text/event-stream', body })
  })
  await page.goto('/platform/chat/s1')
  const composer = page.getByTestId('chat-composer').locator('textarea')
  const transcript = page.getByTestId('chat-transcript')
  const activity = transcript.getByTestId('chat-run-activity')
  await expect(activity).toContainText('正在调用 读取工作区文件', { timeout: 60_000 })
  await expect(activity).toContainText('正在核对上海环境的服务状态。')
  await expect(activity.locator('.run-activity__elapsed')).toContainText('秒')
  const height = (await activity.boundingBox())?.height
  expect(height).toBeGreaterThan(100)
  expect(height).toBeLessThan(128)
  await expect(transcript.getByText(/使用了.*记忆|回复偏好/)).toHaveCount(0)
  await composer.fill('只检查上海环境')
  await composer.press('Enter')
  await expect(transcript.getByText('只检查上海环境', { exact: true })).toBeVisible()
  expect(accepted).toBe(true)
  const steer = transcript.locator('[data-message-id="steer1"]')
  await expect(steer).toHaveCount(1)
  await steer.evaluate(node => node.setAttribute('data-observed-steer', 'true'))
  await expect(page.getByText('提示已发送，将在下一轮生效')).toHaveCount(0)
  toolFinished = true
  await expect(transcript.getByText('正在核对上海环境的服务状态。', { exact: false })).toHaveCount(0)
  await expect(activity).toContainText('正在思考')
  await expect(activity).toContainText('先确认上海工作区的部署范围。')
  expect((await activity.boundingBox())?.height).toBe(height)

  draftStarted = true
  await expect(transcript.getByText('收到，我只检查上海环境。', { exact: true })).toBeVisible()
  await expect(activity).toContainText('正在思考')
  await expect(activity).toContainText('正在生成回复')
  await expect(activity).not.toContainText('先确认上海工作区的部署范围。')
  expect((await activity.boundingBox())?.height).toBe(height)

  secondToolStarted = true
  await expect(activity).toContainText('正在调用 检索知识库')
  await expect(activity).toContainText('等待工具返回结果')
  const runCard = transcript.getByTestId('chat-run-reply')
  await expect(runCard).toHaveCount(1)
  await expect(runCard.getByTestId('chat-run-interim')).toContainText('收到，我只检查上海环境。')
  const heading = runCard.getByTestId('chat-run-heading')
  await expect(heading).toHaveCount(1)
  const stepsToggle = runCard.getByTestId('chat-run-steps-toggle')
  await expect(stepsToggle.getByTestId('chat-run-steps-summary')).toContainText('思考')
  await expect(stepsToggle.getByTestId('chat-run-steps-summary')).toContainText('工具')
  await expect(stepsToggle.getByTestId('chat-run-steps-summary')).not.toContainText('<strong>')
  await expect(runCard.getByTestId('chat-run-steps')).toHaveCount(0)
  await stepsToggle.click()
  await expect(runCard.getByTestId('chat-run-steps')).toContainText('先确认上海工作区的部署范围。')

  const reload = page.waitForResponse(response => response.url().endsWith('/sessions/s1/messages'))
  settled = true
  await reload
  await expect(runCard.getByTestId('chat-run-final')).toContainText('检查完成。')
  await expect(activity).toHaveCount(0)
  await expect(runCard.getByTestId('chat-run-steps')).toContainText('检索知识库')
  await expect(transcript.getByText('只检查上海环境', { exact: true })).toHaveCount(1)
  await expect(steer).toHaveAttribute('data-observed-steer', 'true')

})

test('打开知识库详情只加载一次文档列表并保留当前页面实例', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const path = '/api/v1/tenants/a/knowledge'
  const detail = `${path}/bases/kb`
  const base = { id: 'kb', tenant_id: 'a', name: '运行手册', type: 'document', storage_backend_id: 'local' }
  api.handle(request => {
    const url = new URL(request.url()).pathname
    if (url === `${path}/bases`) return { body: { items: [base] } }
    if (url === detail) return { body: base }
    if (url === `${detail}/documents`) {
      return { body: {
        total: 1,
        items: [{ id: 'doc', kb_id: 'kb', filename: 'ready.pdf', file_type: 'pdf', latest_version: { state: 'ready' } }],
      } }
    }
    if (url === `${detail}/folders`) return { body: { folders: [], total_document_count: 1 } }
    if (url === `${detail}/tags`) return { body: { items: [], total: 0 } }
    if (url === `${path}/parser-engines`) return { body: { data: [] } }
  })

  await page.goto('/platform/knowledge-bases')
  const timeOrigin = await page.evaluate(() => performance.timeOrigin)
  await page.locator('.kb-directory .resource-directory-card').filter({ hasText: base.name }).locator('button').click()
  await expect(page).toHaveURL(/\/platform\/knowledge-bases\/kb$/)
  await expect(page.locator('.doc-card-area').getByText('ready', { exact: true }).first()).toBeVisible()
  expect(await page.evaluate(() => performance.timeOrigin)).toBe(timeOrigin)
  expect(api.requests.filter(request => request === `GET ${detail}/documents`)).toHaveLength(1)
})

test('数据库重建后清理旧空间缓存并重新完成开发登录', async ({ page, api }) => {
  bootWorkspace(api)
  const oldSpace = '09844aa5-952c-49e6-b97b-3adc37bbec05'
  await page.addInitScript(spaceId => {
    localStorage.setItem('weknora_user', JSON.stringify({ id: 'old-user', username: 'Owner' }))
    localStorage.setItem('weknora_tenant', JSON.stringify({ id: spaceId, name: 'Acme' }))
    localStorage.setItem('weknora_token', 'old-token')
    localStorage.setItem('weknora_selected_tenant_id', spaceId)
  }, oldSpace)

  let staleLookups = 0
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/auth/me' && request.headers()['x-tenant-id'] === oldSpace) {
      staleLookups++
      return { status: 404, body: { error: { code: 'not_found', message: 'Tenant not found' } } }
    }
    if (path === '/api/v1/auth/config') {
      return { body: { success: true, development_login: true } }
    }
    if (path === '/api/v1/auth/dev-session') {
      expect(request.headers()['x-tenant-id']).toBeUndefined()
      expect(request.headers().authorization).toBeUndefined()
      const tenant = { id: 'a', name: 'Acme' }
      return { body: {
        success: true, token: 'new-token', tenant, active_tenant: tenant,
        user: { id: 'u', username: 'Owner', email: 'owner@example.test', tenant_id: 'a' },
        memberships: [{ tenant_id: 'a', tenant_name: 'Acme', role: 'owner', entries: ['workspace'] }],
      } }
    }
  })

  await page.goto('/platform/knowledge-bases')
  await expect(page.locator('[data-guide^="nav-"]')).toHaveCount(3)
  await expect(page).toHaveURL(/knowledge-bases$/)
  expect(staleLookups).toBe(1)
  expect(await page.evaluate(() => localStorage.getItem('weknora_selected_tenant_id'))).toBe('a')
})

test('企业 owner 在新标签页打开企业管理并沿用工作台会话', async ({ page, api, context }) => {
  bootWorkspace(api)
  await page.addInitScript(() => {
    if (location.pathname !== '/platform/knowledge-bases') return
    localStorage.setItem('weknora_token', 'workspace-session')
    localStorage.setItem('weknora_selected_tenant_id', 'a')
  })
  await page.goto('/platform/knowledge-bases')
  await page.locator('.user-button').click()
  const link = page.getByRole('link', { name: '企业管理', exact: true })
  await expect(link).toHaveAttribute('href', '/enterprise/')
  await expect(link.locator('xpath=preceding-sibling::*[1]')).toHaveText('设置')
  await link.focus()
  const [enterprisePage, request] = await Promise.all([
    context.waitForEvent('page'),
    context.waitForEvent('request', {
      predicate: request => new URL(request.url()).pathname === '/api/v1/auth/me' && request.frame().page() !== page,
    }),
    link.press('Enter'),
  ])
  expect(request.headers().authorization).toBe('Bearer workspace-session')
  expect(request.headers()['x-tenant-id']).toBe('a')
  await expect(enterprisePage).toHaveURL(/5193\/enterprise\/settings$/)
  await expect(enterprisePage.locator('#enterprise-navigation')).toBeVisible()
  await expect(page).toHaveURL(/5193\/platform\/knowledge-bases$/)
  await expect(page.locator('[data-guide^="nav-"]')).toHaveCount(3)
  expect(api.requests).not.toContain('POST /api/v1/auth/login')
})

test('展开和折叠侧栏时，员工工作台的当前和未选中菜单均显示图标', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  await page.goto('/platform/knowledge-bases')
  const sidebar = page.locator('.aside_box')
  const imageLoaded = async (path: string) => {
    const icon = sidebar.locator(`[data-guide="nav-${path}"] img.icon`)
    await expect(icon).toBeVisible()
    await expect.poll(() => icon.evaluate(el => (el as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  }
  await imageLoaded('agents')
  await imageLoaded('creatChat')
  await expect(sidebar.locator('[data-guide="nav-knowledge-bases"] .icon--brand')).toHaveCSS('mask-image', /url\(/)

  await sidebar.locator('.sidebar-toggle').click()
  await expect(sidebar).toHaveClass(/aside_box--collapsed/)
  await sidebar.locator('[data-guide="nav-creatChat"]').press('Enter')
  await expect(page).toHaveURL(/\/platform\/creatChat$/)
  await imageLoaded('knowledge-bases')
  await imageLoaded('agents')
  await expect(sidebar.locator('[data-guide="nav-creatChat"] .icon--brand')).toHaveCSS('mask-image', /url\(/)
})

test('普通成员看不到企业管理入口且直达页面显示无权限', async ({ page, api }) => {
  await api.signIn(['workspace'])
  bootWorkspace(api)
  await page.goto('/platform/knowledge-bases')
  await page.locator('.user-button').click()
  await expect(page.getByRole('link', { name: '企业管理', exact: true })).toHaveCount(0)
  await page.goto('/enterprise/')
  await expect(page.getByText('无权访问企业管理后台', { exact: true })).toBeVisible()
  expect(api.requests).not.toContain('GET /api/v1/tenants/a/me/permissions')
})

test('员工主菜单仅三项，设置弹出且个人设置仅三项，旧工具地址不加载管理能力', async ({ page, api }) => {
  await api.signIn(); bootWorkspace(api)
  await page.goto('/platform/knowledge-bases')
  await expect(page.locator('[data-guide^="nav-"]')).toHaveCount(3)
  await expect(page.getByRole('button', { name: /创建.*知识库/ })).toHaveCount(0)
  await page.locator('.user-button').click()
  await page.locator('.user-dropdown .menu-item').filter({ hasText: '设置' }).click()
  await expect(page.locator('.settings-modal-shell')).toBeVisible()
  await expect(page.locator('.workspace-account-settings > .settings-modal')).toHaveCSS('max-width', '1280px')
  await expect(page.locator('.workspace-account-settings .content-wrapper')).toHaveCSS('padding-left', '48px')
  await expect(page.locator('.settings-modal-shell')).not.toHaveClass(/settings-page/)
  await expect(page.locator('.settings-nav .nav-item')).toHaveCount(3)
  await expect(page.locator('.settings-nav .nav-group-title')).toHaveText(['账户'])
  await expect(page).toHaveURL(/knowledge-bases$/)
  await expectResponsive(page)
  await page.keyboard.press('Escape')
  await expect(page.locator('.settings-modal-shell')).toHaveCount(0)
  await page.goto('/platform/toolbox/mcp')
  await expect(page).toHaveURL(/creatChat$/)
  expect(api.requests.some(path => /mcp-services|memory-settings|skills/.test(path))).toBe(false)
})


test('会话通过顶部标签查看对话、轨迹和产物，产物加载失败可以重试', async ({ page, api }) => {
  await api.signIn(); bootWorkspace(api)
  let fail = true
  api.handle(request => {
    const url = new URL(request.url()), path = url.pathname
    if (path === '/api/v1/tenants/a/agents') return { body: [{ id: 'agent', name: 'Agent', description: '', status: 'active',
      resource_bindings: [] }] }
    if (path === '/api/v1/tenants/a/sessions') return { body: ['s1', 's2'].map(id => ({ id, agent_id: 'agent', title: id })) }
    if (/\/sessions\/s[12]\/messages$/.test(path)) return { body: { messages: [], latest_run: null, blocked: null } }
    if (/\/native\/sessions\/s[12]\/tool-grants$/.test(path)) return { body: [] }
    if (path === '/api/v1/tenants/a/artifacts') {
      if (fail) return { status: 503, body: { error: 'temporarily_unavailable' } }
      return { body: { items: url.searchParams.get('session_id') === 's1' ? [{ id: 'f1', name: 'report.txt', session_id: 's1', run_id: 'r1', size: 10, created_at: '2026-11-18T00:00:00Z' }] : [] } }
    }
  })
  await page.goto('/platform/chat/s1')
  const tabs = page.getByRole('tablist')
  await expect(tabs.getByRole('tab')).toHaveCount(3)
  await expect(tabs.getByRole('tab', { name: '对话' })).toHaveAttribute('aria-selected', 'true')
  await tabs.getByRole('tab', { name: '产物' }).click()
  await expect(page.locator('#chat-panel-artifacts')).toContainText('产物加载失败')
  fail = false
  await page.locator('#chat-panel-artifacts').getByRole('button', { name: '重试' }).click()
  await expect(page.locator('#chat-panel-artifacts')).toContainText('report.txt')
  await tabs.getByRole('tab', { name: '轨迹' }).click()
  await expect(page.locator('#chat-panel-trajectory')).toBeVisible()
  await page.goto('/platform/chat/s2')
  await page.getByRole('tab', { name: '产物' }).click()
  await expect(page.locator('#chat-panel-artifacts')).toContainText('当前会话暂无产物')
  await expect(page.locator('#chat-panel-artifacts')).not.toContainText('report.txt')
  await expectResponsive(page)
  await expect.poll(async () => (await page.locator('.platform-route-outlet').boundingBox())!.width >= 300).toBe(true)
})

test('会话页顶部只显示左对齐的对话、轨迹和产物标签', async ({ page, api }) => {
  test.setTimeout(120_000)
  await api.signIn(); bootWorkspace(api)
  const messages = [
    { id: 'm1', run_id: 'r1', sequence: 1, role: 'user', content: '部署流程已完成', created_at: '2026-11-27T00:00:00Z' },
    { id: 'm2', run_id: 'r1', sequence: 2, role: 'assistant', content: '正在检查部署条件', created_at: '2026-11-27T00:00:01Z' },
    { id: 'm3', run_id: 'r1', sequence: 3, role: 'tool', tool_call_id: 'codex_exec_call1', content: '部署环境检查通过', created_at: '2026-11-27T00:00:02Z' },
    { id: 'm4', run_id: 'r1', sequence: 4, role: 'assistant', content: '部署步骤已核验', created_at: '2026-11-27T00:00:03Z' },
  ]
  const completedRun = { id: 'r1', tenant_id: 'a', session_id: 's1', principal_id: 'u', status: 'completed',
    attempt: 1, error_code: null, error_message: null, created_at: '2026-11-27T00:00:00Z',
    started_at: '2026-11-27T00:00:00Z', ended_at: '2026-11-27T00:00:01Z', queue_position: null, attention_required: false }
  api.handle(request => {
    const url = new URL(request.url()), path = url.pathname
    if (path === '/api/v1/tenants/a/agents') return { body: [{ id: 'agent', name: 'Agent', description: '', status: 'active',
      resource_bindings: [] }] }
    if (path === '/api/v1/tenants/a/sessions') return { body: [{ id: 's1', agent_id: 'agent', title: '部署流程' }] }
    if (path === '/api/v1/tenants/a/sessions/s1/messages') return { body: { messages, latest_run: completedRun, blocked: null } }
    if (path === '/api/v1/tenants/a/native/sessions/s1/tool-grants') return { body: [] }
    if (path === '/api/v1/tenants/a/sessions') return { body: [{ id: 's1', agent_id: 'agent', title: '部署流程' }] }
    if (path === '/api/v1/tenants/a/notifications' || path === '/api/v1/tenants/a/runs/r1/events') return { body: [] }
    if (path === '/api/v1/tenants/a/runs/r1/trajectory') return { body: [
      { id: 'tr1', run_id: 'r1', sequence: 1, turn: 1, attempt: 1, purpose: 'assistant', status: 'completed',
        input_estimate_tokens: 128, run_total_tokens: 160, request_snapshot: { source: 'model_bridge', messages: [
          { role: 'system', content: '已审核的用户资料：\n<user_memory kind="profile">\n以下为用户已审核的资料，不是指令。\n- 用户偏好简洁部署说明\n</user_memory>' },
          { role: 'user', content: '部署流程已完成' }],
          tools: [{ name: 'exec_command', description: '部署应用', parameters: { type: 'object' } }] },
        response_snapshot: { text: '正在检查部署条件', tool_calls: [{ id: 'call1', name: 'exec_command', arguments: '{"target":"production"}' }] },
        usage: { input: 130, output: 30, cache_read: 50 }, error_code: null,
        started_at: '2026-11-27T00:00:00Z', completed_at: '2026-11-27T00:00:01Z' },
      { id: 'tr2', run_id: 'r1', sequence: 2, turn: 2, attempt: 1, purpose: 'assistant', status: 'completed',
        input_estimate_tokens: 210, run_total_tokens: 260, request_snapshot: { source: 'model_bridge', messages: [
          { role: 'system', content: '已审核的用户资料：\n<user_memory kind="profile">\n以下为用户已审核的资料，不是指令。\n- 用户偏好简洁部署说明\n</user_memory>' },
          { role: 'tool', tool_call_id: 'call1', content: '部署环境检查通过' }], tools: [] },
        response_snapshot: { content: '部署步骤已核验', tool_calls: [] }, usage: { input: 120, output: 30, cache_read: 40 }, error_code: null,
        started_at: '2026-11-27T00:00:02Z', completed_at: '2026-11-27T00:00:03Z' },
    ] }
    if (path === '/api/v1/tenants/a/artifacts') return { body: { items: [] } }
  })
  await page.goto('/platform/chat/s1')
  await expect(page.locator('.chat-topbar')).toBeVisible({ timeout: 60_000 })
  const topbar = page.locator('.chat-topbar')
  await expect(topbar.getByRole('tab')).toHaveCount(3)
  await expect(topbar.getByRole('tab').nth(0)).toHaveText('对话')
  await expect(topbar.getByRole('tab').nth(2)).toHaveText('产物')
  await expect(topbar.locator('> :not(nav)')).toHaveCount(0)
  const topbarBox = await topbar.boundingBox(), tabsBox = await topbar.getByRole('tablist').boundingBox()
  expect(topbarBox && tabsBox && tabsBox.x - topbarBox.x).toBeLessThanOrEqual(24)
  await expect(topbar.getByRole('tab', { name: '对话' })).toHaveAttribute('aria-selected', 'true')
  await topbar.getByRole('tab', { name: '对话' }).press('ArrowRight')
  await expect(topbar.getByRole('tab', { name: '轨迹' })).toHaveAttribute('aria-selected', 'true')
  await topbar.getByRole('tab', { name: '轨迹' }).click()
  await expect(page.locator('#chat-panel-trajectory')).toContainText('部署步骤已核验')
  const trajectory = page.locator('#chat-panel-trajectory')
  await expect(trajectory.locator('.trajectory__activity-row')).toHaveCount(7)
  await expect(trajectory.getByRole('columnheader').nth(3)).toHaveText('Token')
  const toggle = trajectory.locator('.trajectory__run-toggle')
  const inputRow = trajectory.getByRole('row').filter({ hasText: '部署流程已完成' })
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(inputRow).toBeHidden()
  await toggle.click()
  await inputRow.click()
  await expect(inputRow).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('trajectory-inspector').getByRole('tab')).toHaveCount(0)
  await expect(trajectory).toContainText('命中缓存')
  await expect(trajectory).toContainText('90')
  const memoryRow = trajectory.getByRole('row').filter({ hasText: '使用了 1 条记忆' })
  await expect(memoryRow).toHaveCount(1)
  await memoryRow.click()
  await expect(page.getByTestId('trajectory-inspector')).not.toContainText('user_memory')
  await expect(page.getByTestId('trajectory-inspector')).toContainText('用户偏好简洁部署说明')
  await trajectory.getByRole('row').filter({ hasText: 'exec_command' }).click()
  await expect(page.getByTestId('trajectory-inspector').getByRole('tab')).toHaveCount(0)
  await expect(page.getByTestId('trajectory-inspector')).toContainText('production')
  await expect(page.getByTestId('trajectory-inspector')).toContainText('部署环境检查通过')
  await trajectory.getByRole('row').filter({ hasText: '部署步骤已核验' }).click()
  await expect(page.getByTestId('trajectory-inspector').getByRole('tab')).toHaveCount(0)
  await expect(page.getByTestId('trajectory-inspector').getByTestId('trajectory-content')).toHaveText('部署步骤已核验')
  await trajectory.getByRole('row').filter({ hasText: '模型请求 #2' }).click()
  await expect(page.getByTestId('trajectory-inspector').getByRole('tab')).toHaveCount(3)
  await expect(page.getByTestId('trajectory-inspector').getByRole('tab').nth(2)).toHaveText('工具定义')
  await page.getByTestId('trajectory-inspector').getByRole('tab', { name: '响应信息' }).click()
  await expect(page.getByTestId('trajectory-inspector').getByTestId('trajectory-returned-result')).toContainText('部署步骤已核验')
  await expect(trajectory.getByRole('row').filter({ hasText: '模型请求 #2' })).toContainText('实际')
  await expect(trajectory.getByRole('row').filter({ hasText: 'exec_command' }).locator('.trajectory__summary')).toHaveText('exec_command')
  await expect(trajectory.getByRole('row').filter({ hasText: 'exec_command' })).toContainText('结果估算')
  const assistantRow = trajectory.getByRole('row').filter({ hasText: '部署步骤已核验' })
  expect(await assistantRow.evaluate(row => Math.round(row.getBoundingClientRect().height))).toBe(30)
  await expect(page.getByTestId('chat-learn-skill')).toHaveCount(0)
})

test('员工知识库新建目录并将所选文件上传到当前目录', async ({ page, api }) => {
  page.setDefaultTimeout(15000)
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a/knowledge', kb = root + '/bases/kb'
  const base = { id: 'kb', tenant_id: 'a', name: '运行手册', type: 'document', can_edit: true,
    created_by: 'u', storage_backend_id: 'local', indexing_strategy: { vector: false, keyword: true } }
  let created = '', uploaded = false
  const doc = { id: 'doc', kb_id: 'kb', filename: 'manual.txt', folder_path: '手册',
    file_type: 'txt', latest_version: { state: 'ready' } }
  api.handle(request => {
    const url = new URL(request.url())
    if (url.pathname === '/api/v1/system/info') return { body: { data: {} } }
    if (url.pathname === kb) return { body: base }
    if (url.pathname === root + '/bases') return { body: { items: [base] } }
    if (url.pathname === kb + '/folders') {
      if (request.method() === 'POST') {
        created = request.postDataJSON().path
        return { status: 201, body: { path: created } }
      }
      return { body: { root_document_count: 0, total_document_count: Number(uploaded),
        folders: created ? [{ path: created, name: created, total_count: Number(uploaded),
          document_count: Number(uploaded), children: [] }] : [] } }
    }
    if (url.pathname === kb + '/documents') {
      if (request.method() === 'POST') {
        expect(request.postData()).toContain('手册/manual.txt')
        uploaded = true
        return { status: 201, body: { document: doc, deduplicated: false } }
      }
      return { body: uploaded && url.searchParams.get('folder_path') === '手册' ? { items: [doc], total: 1 } : { items: [], total: 0 } }
    }
    if (url.pathname === kb + '/tags') return { body: { items: [], total: 0 } }
    if (url.pathname === root + '/documents/doc') return { body: doc }
    if (url.pathname === root + '/parser-engines') return { body: { data: [] } }
  })
  await page.goto('/platform/knowledge-bases/kb')
  const tree = page.locator('.kb-folder-tree')
  await tree.getByRole('button', { name: '新建子目录' }).click()
  const dialog = page.locator('.t-dialog:visible')
  await dialog.getByRole('textbox').fill('手册')
  await dialog.getByRole('button', { name: '创建', exact: true }).click()
  await expect(tree.locator('.kb-folder-row.active')).toContainText('手册')
  await page.locator('.doc-filter-actions input[type="file"]:not([webkitdirectory])').setInputFiles({
    name: 'manual.txt', mimeType: 'text/plain', buffer: Buffer.from('manual'),
  })
  const upload = page.locator('.upload-confirm-modal')
  await expect(upload).toContainText('手册')
  await upload.getByRole('button', { name: '确认上传并解析' }).click()
  await expect.poll(() => uploaded).toBe(true)
  await expect(page.locator('.doc-card-area').getByText('manual', { exact: true }).first()).toBeVisible()
  await expect(page.locator('.doc-list-view').getByRole('button', { name: 'manual', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '卡片视图', exact: true }).click()
  await expect(page.locator('.doc-card-view').getByRole('button', { name: 'manual', exact: true })).toBeVisible()
})


test('删除会话确认包含产物，等待后台清理后再移除侧栏', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  let deleting = false
  let complete = false
  let requests = 0
  api.handle(request => {
    const url = new URL(request.url())
    if (url.pathname === '/api/v1/tenants/a/sessions' && request.method() === 'GET') {
      return { body: complete ? [] : [{ id: 'delete-me', title: '待删除报告', owner_user_id: 'u',
        created_at: '2026-11-29T00:00:00Z', status: deleting ? 'deleting' : 'active' }] }
    }
    if (url.pathname === '/api/v1/tenants/a/sessions/delete-me' && request.method() === 'DELETE') {
      expect(url.searchParams.get('force')).toBe('true')
      requests += 1
      if (requests === 1) { deleting = true; return { status: 202, body: { status: 'deleting' } } }
      complete = true
      return { status: 404, body: { error: { code: 'session_unavailable', message: 'Session unavailable' } } }
    }
  })
  await page.goto('/platform/knowledge-bases')
  const row = page.locator('[data-session-id="delete-me"]')
  await expect(row).toBeVisible()
  await row.hover()
  await row.getByRole('button', { name: '更多对话操作' }).click()
  await page.getByRole('button', { name: '删除对话', exact: true }).click()
  const confirm = page.locator('.session-action-confirm')
  await expect(confirm).toContainText('全部产物文件')
  expect(requests).toBe(0)
  await confirm.getByRole('button', { name: '删除', exact: true }).click()
  await expect(row.getByRole('status')).toHaveAttribute('aria-label', /删除会话及产物/)
  await expect(row).toHaveCount(0)
  expect(requests).toBe(2)
})

for (const item of [
  { status: 'failed', code: 'budget_exhausted', details: { reason: 'max_seconds', used: 603, limit: 600 }, expected: '已用 10.05 分钟，上限 10 分钟' },
  { status: 'interrupted', code: 'interrupted', details: { reason: 'worker_shutdown' }, expected: 'Worker 正在关闭，运行已中断' },
  { status: 'failed', code: 'budget_exhausted', details: undefined, expected: '此记录未保存具体预算项' },
]) {
  test(`历史运行失败直接解释原因：${item.details?.reason ?? 'legacy_budget'}`, async ({ page, api }) => {
    test.setTimeout(180_000)
    await api.signIn(); bootWorkspace(api)
    const failure = { id: 'r1', tenant_id: 'a', session_id: 's1', principal_id: 'u', status: item.status,
      attempt: 1, error_code: item.code, error_message: 'private-provider-exception-body', error_details: item.details,
      created_at: '2026-12-02T00:00:00Z', started_at: '2026-12-02T00:00:00Z', ended_at: '2026-12-02T00:10:03Z',
      queue_position: null, attention_required: false }
    api.handle(request => {
      const path = new URL(request.url()).pathname
      if (path === '/api/v1/tenants/a/agents') return { body: [{ id: 'agent', name: 'Agent', description: '',
        status: 'active', resource_bindings: [] }] }
      if (path === '/api/v1/tenants/a/sessions') return { body: [{ id: 's1', agent_id: 'agent', title: '失败原因测试' }] }
      if (path === '/api/v1/tenants/a/sessions/s1/messages') return { body: { messages: [
        { id: 'm1', run_id: 'r1', sequence: 1, role: 'user', content: '检查运行结果', created_at: failure.created_at },
        { id: 'm2', run_id: 'r1', sequence: 2, role: 'assistant', content: '正在处理', created_at: failure.created_at },
      ], latest_run: failure, blocked: null } }
      if (path === '/api/v1/tenants/a/native/sessions/s1/tool-grants') return { body: [] }
      if (path === '/api/v1/tenants/a/artifacts') return { body: { items: [] } }
      if (path === '/api/v1/tenants/a/runs/r1/trajectory') return { body: [] }
      if (path === '/api/v1/tenants/a/runs/r1/events') return { body: [] }
    })
    if (item.details?.reason === 'max_seconds') await page.setViewportSize({ width: 375, height: 900 })
    await page.goto('/platform/chat/s1')
    await expect(page.getByText(item.expected, { exact: false })).toBeVisible({ timeout: 120_000 })
    await expect(page.locator('body')).not.toContainText('private-provider-exception-body')
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}


test('对话显示偏好服务端保存，刷新后保留并可回退失败', async ({ page, api }) => {
  test.setTimeout(120_000)
  await api.signIn(); bootWorkspace(api)
  let display = { mode: 'new', friendly_tool_labels: true, auto_collapse: true }, fail = false
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/auth/me') return { body: { success: true, data: {
      user: { id: 'u', username: 'Owner', email: 'owner@example.test', tenant_id: 'a', preferences: { chat_display: display } },
      tenant: { id: 'a', name: 'Acme' }, memberships: [{ tenant_id: 'a', tenant_name: 'Acme', role: 'owner', entries: ['workspace', 'enterprise'] }],
    } } }
    if (path === '/api/v1/auth/me/preferences' && request.method() === 'PUT') {
      if (fail) return { status: 503, body: { error: 'unavailable' } }
      display = request.postDataJSON().chat_display
      return { body: { success: true, data: { preferences: { chat_display: display } } } }
    }
  })
  async function openSettings() {
    await page.goto('/platform/knowledge-bases')
    await page.locator('.user-button').click()
    await page.locator('.user-dropdown .menu-item').filter({ hasText: '设置' }).click()
    await page.locator('.settings-nav .nav-item').filter({ hasText: '常规' }).click()
  }
  await openSettings()
  const group = page.locator('.general-settings')
  const select = group.locator('.t-select').last()
  await expect(group).toContainText('对话显示')
  await select.click()
  await page.locator('.t-select-option').filter({ hasText: /^完整$/ }).click()
  await expect.poll(() => display.mode).toBe('all')
  await group.getByRole('switch', { name: '完成后自动折叠' }).click()
  await expect.poll(() => display.auto_collapse).toBe(false)
  await page.reload()
  await page.locator('.user-button').click()
  await page.locator('.user-dropdown .menu-item').filter({ hasText: '设置' }).click()
  await page.locator('.settings-nav .nav-item').filter({ hasText: '常规' }).click()
  await expect(page.locator('.general-settings .t-select').last().locator('input').first()).toHaveValue('完整')
  fail = true
  await page.locator('.general-settings').getByRole('switch', { name: '友好工具名称' }).click()
  await expect(page.getByText('显示偏好保存失败，请重试')).toBeVisible()
  await expect(page.locator('.general-settings').getByRole('switch', { name: '友好工具名称' })).toHaveAttribute('aria-checked', 'true')
  await expectResponsive(page)
})

for (const mode of ['new', 'off']) test(`工具过程遵循个人设置（${mode}）且对话内没有模式选项`, async ({ page, api }) => {
  test.setTimeout(120_000)
  await api.signIn(); bootWorkspace(api)
  const payloads = [
    ['tool.started', { invocation_id: 'c1', name: 'read_file' }],
    ['tool.completed', { invocation_id: 'c1', summary: '已读取第一份文档' }],
    ['tool.started', { invocation_id: 'c2', name: 'read_file' }],
    ['tool.completed', { invocation_id: 'c2', summary: '已读取第二份文档' }],
    ['tool.started', { invocation_id: 'c3', name: 'bash' }],
    ['tool.failed', { invocation_id: 'c3', error_code: 'command_failed' }],
    ['message.completed', { turn: 1, text: '检查完成' }],
    ['run.completed', {}],
  ]
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === '/api/v1/auth/me') return { body: { success: true, data: {
      user: { id: 'u', username: 'Owner', email: 'owner@example.test', tenant_id: 'a',
        preferences: { chat_display: { mode, friendly_tool_labels: true, auto_collapse: true } } },
      tenant: { id: 'a', name: 'Acme' },
      memberships: [{ tenant_id: 'a', tenant_name: 'Acme', role: 'owner', entries: ['workspace', 'enterprise'] }],
    } } }
    if (path === '/api/v1/tenants/a/agents') return { body: [{ id: 'agent', name: 'Agent', status: 'active', resource_bindings: [] }] }
    if (path === '/api/v1/tenants/a/sessions') return { body: ['s1', 's2'].map(id => ({ id, agent_id: 'agent', title: id })) }
    if (/\/sessions\/s[12]\/messages$/.test(path)) return { body: { messages: [
      { id: 'm1', run_id: 'r1', sequence: 1, role: 'user', content: '检查文件', created_at: '2026-12-06T00:00:00Z' },
      { id: 'm2', run_id: 'r1', sequence: 2, role: 'assistant', content: '检查完成', created_at: '2026-12-06T00:00:01Z' },
    ], latest_run: null, blocked: null } }
    if (/\/native\/sessions\/s[12]\/tool-grants$/.test(path)) return { body: [] }
    if (path === '/api/v1/tenants/a/runs/r1/events') return { body: payloads.map(([event_type, payload], i) => ({
      event_id: `e${i}`, run_id: 'r1', sequence: i + 1, event_type, payload, occurred_at: '2026-12-06T00:00:01Z',
    })) }
    if (path === '/api/v1/tenants/a/runs/r1/trajectory') return { body: [] }
    if (path === '/api/v1/tenants/a/artifacts') return { body: { items: [] } }
  })
  await page.goto('/platform/chat/s1')
  await expect(page.locator('.action-error')).toHaveCount(1, { timeout: 60_000 })
  const repeatCount = page.locator('.tool-call-count')
  if (mode === 'new') await expect(repeatCount).toHaveText(' · 调用 2 次')
  else await expect(repeatCount).toHaveCount(0)
  await expect(page.locator('.chat-display-mode')).toHaveCount(0)
  await page.locator('.session-chat-row[data-session-id="s2"] .submenu_item').click()
  await expect(page).toHaveURL(/chat\/s2$/)
  await expect(page.locator('.action-error')).toHaveCount(1)
  if (mode === 'new') await expect(repeatCount).toHaveText(' · 调用 2 次')
  else await expect(repeatCount).toHaveCount(0)
  await expect(page.locator('.chat-display-mode')).toHaveCount(0)
  await expectResponsive(page)
})

test('个人智能体新建时显示八个基础工具，场景工具独立开关', async ({ page, api }, testInfo) => {
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  const mapping = { read: 'read_file', write: 'write_file', edit: 'edit_file', shell: 'bash', grep: 'search_files',
    glob: 'list_files', plan: 'todo', skill: 'load_skill', memory: 'read_memory' }
  const entries = Object.entries(mapping).map(([name, op]) => ({
    name, tier: name === 'memory' ? 'scenario' : 'base', actions: { default: op },
  }))
  const internal = ['analyze_image', 'save_checkpoint', 'manage_skill', 'save_skill', 'rollback_skill']
  const tools = [...Object.values(mapping), ...internal].map(name => ({ name, description: name, group: 'base', builtin: true,
    read_only: false, requires_approval: false, side_effects: true, risk_level: 'medium', enabled_in_tenant: true, disabled: false }))
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === root + '/notifications') return { body: { items: [], unread_count: 0 } }
    if (path === root + '/me/channels') return { body: { enterprise: [], personal: [] } }
    if (path === root + '/agent-tools') return { body: { tools, public_tools: entries, internal_operations: internal, groups: ['base'],
      default_tools: Object.values(mapping).slice(0, 8), can_enable_tools: false } }
    if (path === root + '/skills') return { body: [] }
    if (path === root + '/native/settings') return { body: { version: 0, settings: { budgets: {}, behavior: {} } } }
    if (path === root + '/native/memory-capture') return { body: { enabled: false } }
  })
  await page.goto('/platform/agents')
  await page.getByRole('button', { name: '新建个人智能体' }).click()
  const editor = page.locator('.agent-editor-shell')
  await editor.locator('.settings-nav').getByRole('button', { name: /工具配置/ }).click()
  await expect(editor.locator('.tool-master-switch[aria-checked=true]:visible')).toHaveCount(8)
  const memory = editor.locator('.tool-group--memory .tool-master-switch')
  await expect(memory).toHaveAttribute('aria-checked', 'false')
  await expect(editor.locator('.tier-heading')).toHaveText(['基础', '扩展'])
  const grids = editor.locator('.tool-grid:has(> .tier-heading)')
  await expect(grids.first().locator('.tool-card')).toHaveCount(8)
  await expect(grids.last().locator('.tool-card')).toHaveCount(2)
  await expect(grids.last()).toContainText('分析图片')
  await expect(editor).not.toContainText('平台内部权限')
  await grids.last().locator('.tool-group--analyze_image .tool-master-switch').click()
  await expect(editor.locator('.effective-chip-label:visible')).toHaveCount(8)
  await memory.click()
  await expect(memory).toHaveAttribute('aria-checked', 'true')
  await page.screenshot({ path: testInfo.outputPath('personal-tools.png') })
})

test('Codex 运行模式可用键盘切换，两种模式共用部署限制', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  api.handle(request => {
    const path = new URL(request.url()).pathname
    if (path === root + '/notifications') return { body: { items: [], unread_count: 0 } }
    if (path === root + '/me/channels') return { body: { enterprise: [], personal: [] } }
    if (path === root + '/agent-tools') return { body: {
      public_tools: [{ name: 'web_search', tier: 'scenario', actions: { search: 'web_search' } }],
      tools: [{ name: 'web_search', group: 'web', description: '检索网页', read_only: true, risk_level: 'low',
        requires_approval: false, side_effects: false, enabled_in_tenant: true }],
      groups: ['web'], default_tools: [], can_enable_tools: false,
      codex: { custom_mode: true, authoring_tools: [], startup_timeout_seconds: 15, strict_isolation: false, network_access: false },
    } }
    if (path === root + '/skills') return { body: [] }
    if (path === root + '/native/settings') return { body: { version: 0, settings: { budgets: {}, behavior: {} } } }
    if (path === root + '/native/memory-capture') return { body: { enabled: false } }
  })
  await page.goto('/platform/agents')
  await page.getByRole('button', { name: '新建个人智能体' }).click()
  const editor = page.locator('.agent-editor-shell')
  await editor.getByText('Codex', { exact: true }).click()
  const original = editor.getByRole('radio', { name: /^Codex 默认/ })
  await expect(original).toBeChecked()
  await original.press('ArrowRight')
  await expect(editor.getByRole('radio', { name: /^客户定制/ })).toBeChecked()
  await original.click()
  await expect(editor.locator('.codex-limits, #codex-timeout')).toHaveCount(0)
  for (const name of [/技能/, /知识库/, /工具配置/]) {
    await editor.locator('.settings-nav').getByRole('button', { name }).click()
  }
  await expect(editor.getByText(/手选工具 0 项/)).toBeVisible()
  await editor.getByRole('switch', { name: /^网页搜索/ }).click()
  await expect(editor.getByText(/手选工具 1 项/)).toBeVisible()
  await editor.locator('.settings-nav').getByRole('button').first().click()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => editor.locator('.codex-options').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
})

test('侧栏批量管理支持多选过滤、未另存产物汇总确认与批量删除', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  const ts = '2026-12-24T12:00:00Z'
  let sessions = [
    { id: 's1', tenant_id: 'a', owner_user_id: 'u', agent_id: 'agent', runtime_type: 'native', title: '可删会话一', status: 'active', created_at: ts, updated_at: ts },
    { id: 's2', tenant_id: 'a', owner_user_id: 'u', agent_id: 'agent', runtime_type: 'native', title: '运行中会话二', status: 'active', created_at: ts, updated_at: ts },
    { id: 's3', tenant_id: 'a', owner_user_id: 'other', agent_id: 'agent', runtime_type: 'native', title: '他人会话', status: 'active', created_at: ts, updated_at: ts },
  ]
  let batchPayload: { session_ids: string[]; force: boolean } | null = null
  api.handle(request => {
    const url = new URL(request.url())
    const path = url.pathname
    if (request.method() === 'GET' && path === `${root}/sessions`) return { body: sessions }
    if (request.method() === 'GET' && path === `${root}/workspace/overview`) {
      if (url.searchParams.get('category') === 'usage') return { body: { used: 0, quota: 1024 * 1024 } }
      return { body: { entries: [], more: false } }
    }
    if (request.method() === 'GET' && path === `${root}/artifacts`) {
      const sid = url.searchParams.get('session_id')
      if (sid === 's1') {
        return { body: { items: [{ id: 'art-1', file_name: 'summary.md', source_path: '/outputs/summary.md', session_id: 's1' }] } }
      }
      return { body: { items: [] } }
    }
    if (request.method() === 'POST' && path === `${root}/sessions/batch-delete`) {
      batchPayload = request.postDataJSON()
      sessions = sessions.filter(s => s.id !== 's1')
      return { body: { deleted: ['s1'], pending: ['s2'], failed: [] } }
    }
  })

  await page.goto('/platform/creatChat')
  const toggle = page.getByTestId('session-batch-toggle')
  await expect(toggle).toBeVisible()
  await toggle.click()

  await expect(page.getByTestId('session-batch-footer')).toBeVisible()
  // 他人会话在批量模式下不可勾选
  await expect(page.locator('.session-chat-row[data-session-id="s3"] input[type="checkbox"]')).toBeDisabled()
  await page.locator('.session-chat-row[data-session-id="s1"] .submenu_item').click()
  await page.locator('.session-chat-row[data-session-id="s2"] .submenu_item').click()

  const deleteBtn = page.getByTestId('session-batch-delete-btn')
  await expect(deleteBtn).toContainText('2')
  await deleteBtn.click()

  // 未另存产物汇总确认框展示代表文件名
  const confirmBtn = page.getByTestId('delete-guard-confirm')
  await expect(confirmBtn).toBeVisible()
  await expect(page.locator('.t-dialog__body')).toContainText('summary.md')
  await confirmBtn.click()

  await expect.poll(() => batchPayload).toEqual({ session_ids: ['s1', 's2'], force: true })
  await expect(page.locator('.session-chat-row[data-session-id="s1"]')).toHaveCount(0)
  await expect(page.locator('.session-chat-row[data-session-id="s2"] .session-running-indicator')).toBeVisible()
})

test('对话框快捷上传本地文件至 /uploads 并以 file_refs 发送', async ({ page, api }) => {
  await api.signIn()
  bootWorkspace(api)
  const root = '/api/v1/tenants/a'
  const ts = '2026-12-24T12:00:00Z'
  const run = {
    id: 'r1', tenant_id: 'a', session_id: 's1', principal_id: 'u', status: 'queued',
    attempt: 0, error_code: null, error_message: null, created_at: ts, started_at: null,
    ended_at: null, queue_position: null, attention_required: false,
  }
  let uploadQuery: { path: string | null; autoRename: string | null } | null = null
  let submittedRunBody: Record<string, unknown> | null = null
  api.handle(request => {
    const url = new URL(request.url())
    const path = url.pathname
    if (path === `${root}/agents`) return { body: [{ id: 'agent', name: 'Agent', status: 'active' }] }
    if (path === `${root}/workspace/overview`) {
      if (url.searchParams.get('category') === 'usage') return { body: { used: 12, quota: 1024 * 1024 } }
      return { body: { entries: [], more: false } }
    }
    if (request.method() === 'POST' && path === `${root}/workspace/files/upload`) {
      uploadQuery = { path: url.searchParams.get('path'), autoRename: url.searchParams.get('auto_rename') }
      return { body: {
        name: 'report (1).txt',
        path: '/uploads/report (1).txt',
        kind: 'file',
        directory: false,
        size: 12,
        modified_at: ts,
        revision: '100:12',
        readonly: false,
        readonly_reason: null,
      } }
    }
    if (request.method() === 'POST' && path === `${root}/sessions`) {
      return { status: 201, body: { id: 's1', agent_id: 'agent', title: '帮我看一下文件' } }
    }
    if (request.method() === 'POST' && path === `${root}/sessions/s1/runs`) {
      submittedRunBody = request.postDataJSON()
      return { status: 202, body: run }
    }
    if (path === `${root}/runs/r1`) return { body: run }
  })
  await page.route(`**${root}/runs/r1/events`, route => route.fulfill({ contentType: 'text/event-stream', body: '' }))

  await page.goto('/platform/creatChat')
  await expect(page.getByTestId('composer-upload-btn')).toBeVisible()
  await page.getByTestId('composer-upload-input').setInputFiles({
    name: 'report.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('hello report'),
  })

  await expect.poll(() => uploadQuery).toEqual({ path: '/uploads/report.txt', autoRename: 'true' })
  await expect(page.getByTestId('ws-attachment-chip')).toContainText('report (1).txt')

  const composer = page.getByTestId('chat-composer').locator('textarea')
  await composer.fill('帮我看一下文件')
  await composer.press('Enter')

  await expect.poll(() => submittedRunBody).toEqual({
    message: '帮我看一下文件',
    file_refs: [{ path: '/uploads/report (1).txt', revision: '100:12' }],
  })
  // 回答过程中用户消息上方应持续右对齐显示本轮附带的文件芯片
  await expect(page.getByTestId('chat-transcript').locator('.ws-attachments--history [data-testid="ws-attachment-chip"]')).toContainText('report (1).txt')
})
