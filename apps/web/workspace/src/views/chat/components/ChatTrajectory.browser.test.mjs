// Opt in with NEXUS_TRAJECTORY_BROWSER=1. Real Vue component, TDesign and workspace theme.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('trajectory links sent results and retry states, separates request costs, and supports keyboard/mobile',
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
            import { Tabs, TabPanel } from 'tdesign-vue-next/es/tabs/index.mjs';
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
            const origin = record(1, []);
            const failed = record(2, [result('a'),result('b')], 'failed');
            const completed = record(3, [result('a'),result('b')]);
            const messages = [{id:'u',run_id:'r',sequence:1,role:'user',content:'检查两项',created_at:'2026-12-01T00:00:00Z'},
              ...['a','b'].map((id,index)=>({id,run_id:'r',sequence:index+2,...result(id),created_at:'2026-12-01T00:00:01Z'})),
              {id:'answer',run_id:'r',sequence:5,role:'assistant',content:'检查完成',created_at:'2026-12-01T00:00:04Z'}];
            window.trajectoryFixture = reactive({records:[origin,failed,completed],messages,loading:false,error:false});
            window.trajectoryData = {origin,failed,completed,messages};
            createApp({render:()=>h(ChatTrajectory,window.trajectoryFixture)}).use(Tabs).use(TabPanel).use(Alert).use(Loading).use(Empty).use(Button).use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}})).mount('#app');`
        },
      }],
      resolve: { alias: { '@nexus-web/core': core, '@': root + '/src' }, dedupe: ['vue', 'vue-i18n'] },
      optimizeDeps: { noDiscovery: true, entries: [], include: ['vue', 'vue-i18n', ...['tabs', 'alert', 'loading', 'empty', 'button'].map(name => `tdesign-vue-next/es/${name}/index.mjs`)] },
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
      await expect(tool).toContainText('请求 #3 已携带结果')
      await expect(tool).toContainText('结果估算')
      await expect(page.locator('[data-kind="request"]')).toHaveCount(3)
      await expect(page.locator('[data-kind="assistant"] .trajectory__tokens')).toHaveText('')
      await tool.focus()
      await tool.press('Enter')
      const inspector = page.getByTestId('trajectory-inspector')
      await expect(inspector).toContainText('发起工具的请求 #1')
      await expect(inspector).toContainText('携带结果的请求 #2 · failed')
      await expect(inspector).toContainText('携带结果的请求 #3 · completed')
      await inspector.getByRole('tab', { name: '模型请求 (3)' }).click()
      await expect(inspector).toContainText('不能全部归属于某个工具')
      await inspector.getByRole('tab', { name: '模型请求 (3)' }).press('Home')
      await expect(inspector.getByRole('tab', { name: '详情', exact: true })).toBeFocused()
      await inspector.getByRole('tab', { name: '详情', exact: true }).press('End')
      await expect(inspector.getByRole('tab', { name: '模型请求 (3)' })).toBeFocused()
      await expect(inspector.locator('.trajectory__request-item').first()).toContainText('#3')
      for (const [status, text] of [['failed', '请求 #2 发送尝试失败'], ['running', '请求 #2 正在尝试发送']]) {
        await page.evaluate(status => {
          window.trajectoryFixture.records = [window.trajectoryData.origin, { ...window.trajectoryData.failed, status }]
        }, status)
        await expect(tool).toContainText(text)
      }
      await page.evaluate(() => { window.trajectoryFixture.records = [window.trajectoryData.origin] })
      await expect(tool).toContainText('未在后续请求快照中发现结果')
      await page.evaluate(() => {
        window.trajectoryFixture.messages = window.trajectoryData.messages.filter(message => message.role !== 'tool')
      })
      await expect(tool).toContainText('尚无执行结果')
      await page.evaluate(() => {
        window.trajectoryFixture.records = [window.trajectoryData.origin, window.trajectoryData.failed, window.trajectoryData.completed]
        window.trajectoryFixture.messages = window.trajectoryData.messages
      })
      await tool.click()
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
