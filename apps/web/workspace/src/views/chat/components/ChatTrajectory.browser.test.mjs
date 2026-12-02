// Opt in with NEXUS_TRAJECTORY_BROWSER=1. Real Vue component, TDesign and workspace theme.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('five activity kinds show focused details, exact model snapshots, and single tool results with keyboard/mobile support',
  { skip: process.env.NEXUS_TRAJECTORY_BROWSER !== '1', timeout: 120_000 }, async () => {
    const root = fileURLToPath(new URL('../../../../', import.meta.url))
    const core = fileURLToPath(new URL('../../../../../core/src', import.meta.url))
    const server = await createServer({
      root, configFile: false, cacheDir: root + '/node_modules/.vite-trajectory-test',
      plugins: [vue(), {
        name: 'trajectory-fixture',
        configureServer(server) {
          server.middlewares.use((req, res, next) => {
            if (req.url !== '/fixture') return next()
            res.setHeader('Content-Type', 'text/html')
            res.end('<html><body style="margin:0"><div id="app" style="height:100vh"></div><script type="module" src="/trajectory-fixture.js"></script></body></html>')
          })
        },
        resolveId(id) { if (id === '/trajectory-fixture.js') return '\0' + id },
        load(id) {
          if (id !== '\0/trajectory-fixture.js') return
          return `
            import { createApp, reactive, h } from 'vue';
            import { createI18n } from 'vue-i18n';
            import { Alert } from 'tdesign-vue-next/es/alert/index.mjs';
            import { Loading } from 'tdesign-vue-next/es/loading/index.mjs';
            import { Empty } from 'tdesign-vue-next/es/empty/index.mjs';
            import { Button } from 'tdesign-vue-next/es/button/index.mjs';
            import 'tdesign-vue-next/dist/tdesign.css';
            import '/src/assets/theme/theme.css';
            import ChatTrajectory from '/src/views/chat/components/ChatTrajectory.vue';
            import zh from '@nexus-web/core/i18n/locales/zh-CN.ts';
            const call = id => ({ id, name: 'read_' + id, arguments: '{}' });
            const result = id => ({ role: 'tool', tool_call_id: id, content: '结果' + id });
            const record = (sequence, messages, status='completed') => ({ id:'tr'+sequence,run_id:'r',sequence,turn:sequence,attempt:1,purpose:'assistant',status,
              input_estimate_tokens:100,run_total_tokens:sequence*120,request_snapshot:{messages,tools:[]},
              response_snapshot:{text:'',tool_calls:sequence===1?[call('a'),call('b')]:[],total_tokens:120},
              usage:{input:100,output:20,cache_read:40},error_code:null,
              started_at:'2026-12-01T00:00:0'+sequence+'Z',completed_at:'2026-12-01T00:00:0'+sequence+'Z' });
            const origin = record(1, [{role:'system',content:'<user_memory kind="resident">用户偏好简洁说明</user_memory>'}]);
            const failed = record(2, [result('a'),result('b')], 'failed');
            const completed = record(3, [result('a'),result('b')]);
            completed.response_snapshot.text = '检查完成';
            failed.error_code = 'model_request_failed';
            const messages = [{id:'u',run_id:'r',sequence:1,role:'user',content:'检查两项',created_at:'2026-12-01T00:00:00Z'},
              ...['a','b'].map((id,index)=>({id,run_id:'r',sequence:index+2,...result(id),created_at:'2026-12-01T00:00:01Z'})),
              {id:'answer',run_id:'r',sequence:5,role:'assistant',content:'检查完成',created_at:'2026-12-01T00:00:04Z'}];
            window.trajectoryFixture = reactive({records:[origin,failed,completed],messages,loading:false,error:false});
            window.trajectoryData = {origin,failed,completed,messages};
            createApp({render:()=>h(ChatTrajectory,window.trajectoryFixture)}).use(Alert).use(Loading).use(Empty).use(Button).use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}})).mount('#app');`
        },
      }],
      resolve: { alias: { '@nexus-web/core': core, '@': root + '/src' }, dedupe: ['vue', 'vue-i18n'] },
      optimizeDeps: { noDiscovery: true, entries: [], include: ['vue', 'vue-i18n', ...['alert', 'loading', 'empty', 'button'].map(name => `tdesign-vue-next/es/${name}/index.mjs`)] },
      server: { host: '127.0.0.1', port: 0, fs: { allow: [fileURLToPath(new URL('../../../../../', import.meta.url))] } },
    })
    const { chromium, expect } = await import('@playwright/test')
    let browser
    try {
      await server.listen()
      browser = await chromium.launch({ headless: true,
        ...(process.env.NEXUS_E2E_CHROMIUM_PATH ? { executablePath: process.env.NEXUS_E2E_CHROMIUM_PATH } : {}),
        args: ['--js-flags=--max-old-space-size=256'],
      })
      const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/fixture`)
      const tool = page.locator('[data-kind="tool"]').filter({ hasText: 'read_a' })
      const inspector = page.getByTestId('trajectory-inspector')
      const inputRow = page.locator('.trajectory__input-row')
      await inputRow.click()
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-content')).toHaveText('检查两项')
      await inputRow.click()
      await page.locator('[data-kind="memory"]').click()
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-content')).toHaveText('用户偏好简洁说明')
      await expect(inspector).not.toContainText('user_memory')
      await expect(tool.locator('.trajectory__summary')).toHaveText('read_a')
      await expect(tool).toContainText('结果估算')
      await expect(page.locator('[data-kind="request"]')).toHaveCount(3)
      await expect(page.locator('[data-kind="assistant"] .trajectory__tokens')).toHaveText('')
      await tool.focus()
      await tool.press('Enter')
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-tool-result')).toHaveCount(1)
      await expect(inspector.getByTestId('trajectory-tool-result')).toHaveText('结果a')
      await expect(inspector.getByTestId('trajectory-tool-call')).toContainText('read_a')
      await expect(inspector).not.toContainText('结果b')
      await expect(inspector.getByTestId('trajectory-request')).toHaveCount(0)

      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #1'}).click()
      await expect(inspector.getByRole('tab')).toHaveCount(2)
      await expect(inspector.getByRole('tab').nth(0)).toHaveText('请求信息')
      await expect(inspector.getByRole('tab').nth(1)).toHaveText('响应信息')
      await expect(inspector.getByRole('tab', {name:'请求信息'})).toHaveAttribute('aria-selected','true')
      await expect(inspector.getByTestId('trajectory-request')).toContainText('user_memory')
      await expect(inspector.locator('.trajectory__metrics')).toContainText('100 / 20')
      await expect(inspector.getByTestId('trajectory-response')).toHaveCount(0)
      await inspector.getByRole('tab', {name:'请求信息'}).press('ArrowRight')
      await expect(inspector.getByRole('tab', {name:'响应信息'})).toBeFocused()
      await expect(inspector.getByTestId('trajectory-response')).toContainText('read_a')
      await expect(inspector.getByTestId('trajectory-response')).not.toContainText('检查完成')
      await inspector.getByRole('tab', {name:'响应信息'}).press('Home')
      await expect(inspector.getByRole('tab', {name:'请求信息'})).toBeFocused()
      await inspector.getByRole('tab', {name:'请求信息'}).press('End')
      await expect(inspector.getByRole('tab', {name:'响应信息'})).toBeFocused()

      await page.locator('[data-kind="assistant"]').click()
      await expect(inspector.getByRole('tab')).toHaveCount(2)
      await expect(inspector.locator('header')).toContainText('#3')
      await expect(inspector.getByTestId('trajectory-request')).toContainText('结果b')
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByTestId('trajectory-response')).toContainText('检查完成')
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #2'}).click()
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByRole('alert')).toHaveText('model_request_failed')

      await page.evaluate(() => {
        window.trajectoryFixture.messages.push({id:'legacy',run_id:'r',sequence:9,role:'assistant',content:'旧助手正文',created_at:'2026-12-01T00:00:09Z'})
      })
      await page.locator('[data-kind="assistant"]').filter({hasText:'旧助手正文'}).click()
      await expect(inspector.getByRole('tab')).toHaveCount(2)
      await expect(inspector).toContainText('未保存该条助手消息关联的请求信息')
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByTestId('trajectory-response')).toHaveText('旧助手正文')

      await page.evaluate(() => {
        window.trajectoryData.origin.response_snapshot.tool_calls[0] = {id:'a',name:'tool_call',arguments:JSON.stringify({name:'read_a',arguments:{query:'single-call'}})}
        window.trajectoryFixture.records = [structuredClone(window.trajectoryData.origin)]
        window.trajectoryFixture.messages = window.trajectoryData.messages.filter(message => message.role !== 'tool')
      })
      await tool.click()
      await expect(tool.locator('.trajectory__summary')).toHaveText('read_a')
      await expect(inspector.getByTestId('trajectory-tool-call')).toContainText('single-call')
      await expect(inspector.getByTestId('trajectory-tool-call')).not.toContainText('tool_call')
      await expect(inspector.getByRole('status')).toHaveText('尚无执行结果')
      await page.evaluate(() => {
        window.trajectoryFixture.records = [window.trajectoryData.origin, window.trajectoryData.failed, window.trajectoryData.completed]
        window.trajectoryFixture.messages = window.trajectoryData.messages
      })
      await expect(inspector.getByTestId('trajectory-tool-result')).toHaveCount(1)
      await expect(inspector.getByTestId('trajectory-tool-result')).toHaveText('结果a')
      await page.setViewportSize({ width: 375, height: 812 })
      await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' })
      await page.evaluate(() => document.documentElement.setAttribute('theme-mode', 'dark'))
      await expect(inspector).toBeVisible()
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'no page overflow at 375px')
      await page.screenshot({ path: '/tmp/nexus-trajectory-mobile.png', fullPage: true })
      await page.setViewportSize({ width: 1280, height: 800 })
      await page.screenshot({ path: '/tmp/nexus-trajectory-desktop.png', fullPage: true })
      const foreground = await page.locator('.trajectory').evaluate(element => getComputedStyle(element).color)
      assert.notEqual(foreground, 'rgb(0, 0, 0)', 'dark mode inherits a readable theme color')
      assert.deepEqual(errors, [])
    } finally {
      await browser?.close()
      await server.close()
    }
  })
