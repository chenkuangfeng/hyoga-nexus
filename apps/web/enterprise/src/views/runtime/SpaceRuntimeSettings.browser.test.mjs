// Real Vue/TDesign tabs and settings form with explicit API/auth fixtures; no real-service claims.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('space info runtime tab scopes six defaults, saves and fits mobile',
  { skip: process.env.NEXUS_SPACE_RUNTIME_BROWSER !== '1', timeout: 120000 }, async () => {
    const root = fileURLToPath(new URL('../../../', import.meta.url))
    const core = fileURLToPath(new URL('../../../../core/src', import.meta.url))
    const server = await createServer({ root, configFile: false,
      cacheDir: root + '/node_modules/.vite-space-runtime-test',
      plugins: [{ name: 'space-runtime-fixtures', enforce: 'pre',
        configureServer(server) { server.middlewares.use((req, res, next) => {
          if (req.url !== '/fixture') return next()
          res.setHeader('Content-Type', 'text/html')
          res.end('<html><body style="margin:0"><div id="app"></div><script type="module" src="/fixture.js"></script></body></html>')
        }) },
        resolveId(id) {
          if (id === '/fixture.js') return '\0fixture'
          if (id === '@nexus-web/core/stores/auth' || id === core + '/stores/auth' || id === core + '/stores/auth.ts') return '\0auth'
          if (id === '@nexus-web/core/utils/request' || id === core + '/utils/request' || id === core + '/utils/request.ts') return '\0request'
          if (id === 'tdesign-vue-next') return '\0message'
          if (id === './EnterpriseInfo.vue' || id === './memory/SpaceMemorySettings.vue') return '\0stub'
        },
        load(id) {
          if (id === '\0stub') return 'export default { render() { return null } }'
          if (id === '\0auth') return `import {reactive} from 'vue'; export const auth=reactive({effectiveTenantId:'a',currentTenantRole:'owner',user:{is_platform_admin:false}}); export const useAuthStore=()=>auth;`
          if (id === '\0request') return `export const get=async path=>{const r=await fetch(path);if(!r.ok)throw Error('request failed');return r.json()};export const put=async(path,body)=>{const r=await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});if(!r.ok)throw {$httpStatus:r.status};return r.json()};`
          if (id === '\0message') return `export { MessagePlugin } from 'tdesign-vue-next/es/message/index.mjs';`
          if (id !== '\0fixture') return
          return `import {createApp} from 'vue'; import {createI18n} from 'vue-i18n';
            import {Tabs,TabPanel} from 'tdesign-vue-next/es/tabs/index.mjs';
            import {Alert} from 'tdesign-vue-next/es/alert/index.mjs';
            import {Loading} from 'tdesign-vue-next/es/loading/index.mjs';
            import {Button} from 'tdesign-vue-next/es/button/index.mjs';
            import {InputNumber} from 'tdesign-vue-next/es/input-number/index.mjs';
            import {Switch} from 'tdesign-vue-next/es/switch/index.mjs';
            import 'tdesign-vue-next/dist/tdesign.css';
            import Space from '/src/views/EnterpriseSpacePage.vue';
            import zh from '@nexus-web/core/i18n/locales/zh-CN.ts';
            import {auth} from '@nexus-web/core/stores/auth';window.auth=auth;
            const app=createApp(Space);app.use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}}));
            app.use(Tabs);app.use(TabPanel);for(const [name,c] of Object.entries({TAlert:Alert,TLoading:Loading,TButton:Button,TInputNumber:InputNumber,TSwitch:Switch}))app.component(name,c);
            app.mount('#app');`
        },
      }, vue()], resolve: { alias: { '@nexus-web/core': core } },
      optimizeDeps: { noDiscovery: true, include: ['vue', 'vue-i18n', ...['tabs', 'alert', 'loading', 'button', 'input-number', 'switch', 'message'].map(name => `tdesign-vue-next/es/${name}/index.mjs`)] },
      server: { host: '127.0.0.1', port: 0 },
    })
    const { chromium, expect } = await import('@playwright/test')
    let browser
    try {
      await server.listen()
      browser = await chromium.launch({ headless: true, args: ['--js-flags=--max-old-space-size=512'] })
      const page = await browser.newPage({ viewport: { width: 1000, height: 800 } })
      const writes = [], reads = [], errors = []
      page.on('pageerror', error => errors.push(error.message))
      await page.route('**/api/v1/**', route => {
        const request = route.request(), path = new URL(request.url()).pathname
        reads.push(path)
        assert.match(path, /^\/api\/v1\/tenants\/[ab]\/runtime-settings$/)
        const defaults = { budgets: { max_seconds: 600, max_rounds: 12, max_tokens: 0, max_output_tokens: 2048, model_timeout_seconds: 60 }, behavior: { model_retries: 2 } }
        if (request.method() === 'PUT') {
          writes.push({ path, ...request.postDataJSON() })
          Object.assign(defaults, request.postDataJSON().defaults)
        }
        return route.fulfill({ json: { version: writes.length + 1, defaults,
          fields: { budgets: [{ name:'max_seconds',min:1,max:86400,integer:false }],
            behavior: [{ name:'model_retries',min:0,max:5,integer:true }] } } })
      })
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/fixture`)
      await expect.poll(() => page.locator('body').innerText()).not.toBe('')
      assert.deepEqual(errors, [])
      const body = await page.locator('body').innerText()
      assert.ok(body.includes('运行配置'), body)
      await page.locator('.t-tabs__nav-item').filter({ hasText: '运行配置' }).click()
      await expect(page.getByText('本空间独立维护运行默认值', { exact: false })).toBeVisible()
      await expect(page.locator('#default-model_retries')).toBeEnabled()
      await expect(page.locator('#cap-max_seconds')).toHaveCount(0)
      await expect(page.locator('[id^="override-"]')).toHaveCount(0)
      await page.locator('#default-model_retries').fill('4')
      await page.locator('#default-model_retries').blur()
      await page.getByRole('button', { name:'保存配置',exact:true }).click()
      await expect.poll(() => writes.length).toBe(1)
      assert.equal(writes[0].defaults.behavior.model_retries, 4)
      assert.equal(Object.keys(writes[0].defaults.budgets).length, 5)
      assert.equal('overrides' in writes[0], false)
      await page.evaluate(() => { window.auth.effectiveTenantId='b';window.auth.currentTenantRole='admin' })
      await expect.poll(() => reads.some(path => path.includes('/b/'))).toBe(true)
      await page.setViewportSize({ width:390,height:844 })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true)
      assert.deepEqual(errors, [])
    } finally { await browser?.close(); await server.close() }
  })
