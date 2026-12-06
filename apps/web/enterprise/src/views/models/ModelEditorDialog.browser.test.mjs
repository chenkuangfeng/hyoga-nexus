// Opt in with NEXUS_MODEL_DISCOVERY_BROWSER=1. Real Vue, TDesign selector and editor/drawer.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('enterprise model discovery keeps custom input, handles stale/failed/empty lists and reuses saved credentials',
  { skip: process.env.NEXUS_MODEL_DISCOVERY_BROWSER !== '1', timeout: 120_000 }, async () => {
    const root = fileURLToPath(new URL('../../../', import.meta.url))
    const core = fileURLToPath(new URL('../../../../core/src', import.meta.url))
    const server = await createServer({ root, configFile: false, cacheDir: root + '/node_modules/.vite-model-discovery-test',
      plugins: [vue(), {
        name: 'model-discovery-fixture',
        configureServer(server) {
          server.middlewares.use((req, res, next) => {
            if (req.url !== '/fixture') return next()
            res.setHeader('Content-Type', 'text/html')
            res.end('<html><body style="margin:0"><div id="app"></div><script type="module" src="/model-fixture.js"></script></body></html>')
          })
        },
        resolveId(id) {
          if (id === '/model-discovery-api.js') return '\0@nexus-web/core/api/enterprise-models'
          if (id === '/model-fixture.js') return '\0' + id
          if (id === '@nexus-web/core/api/enterprise-models' || id === core + '/api/enterprise-models' || id === core + '/api/enterprise-models.ts') return '\0@nexus-web/core/api/enterprise-models'
        },
        load(id) {
          if (id === '\0@nexus-web/core/api/enterprise-models') return `
            export const enterpriseModelProtocol = value => value || 'openai_chat_completions';
            export const createEnterpriseModelWithProvider = async (...args) => {window.modelWindowWrites.push(args)};
            export const saveEnterpriseModel = async (...args) => {window.modelWindowWrites.push(args)};
            export const testEnterpriseModelDraft = async (...args) => {window.modelWindowChecks.push(args);return {ok:true,message:'verified'}};
            export const discoverEnterpriseModels = async (...args) => {
              window.discoveryCalls.push(args);
              if (window.discoveryDeferred) return new Promise(resolve => { window.releaseDiscovery = resolve });
              return window.discoveryReply;
            };`
          if (id !== '\0/model-fixture.js') return
          return `
            import {createApp,h,reactive} from 'vue';
            import {createI18n} from 'vue-i18n';
            import TDesign from 'tdesign-vue-next';
            import 'tdesign-vue-next/dist/tdesign.css';
            import '@nexus-web/core/styles/theme.css';
            import ModelEditorDialog from '/src/views/models/ModelEditorDialog.vue';
            import zh from '@nexus-web/core/i18n/locales/zh-CN.ts';
            window.discoveryCalls=[];window.modelWindowWrites=[];window.modelWindowChecks=[];
            window.discoveryReply={ok:true,models:['remote-a','remote-b'],truncated:false};
            window.editorFixture=reactive({revision:0,editing:undefined});
            createApp({render:()=>h(ModelEditorDialog,{key:window.editorFixture.revision,tenant:'tenant-a',initialType:'chat',editing:window.editorFixture.editing})})
              .use(TDesign).use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}})).mount('#app');`
        },
      }],
      resolve: { alias: [{find:'@nexus-web/core/api/enterprise-models',replacement:'/model-discovery-api.js'},
        {find:'@nexus-web/core',replacement:core},{find:'@',replacement:root+'/src'}], dedupe: ['vue', 'vue-i18n'] },
      optimizeDeps: { noDiscovery: true, entries: [], include: ['vue', 'vue-i18n', 'tdesign-vue-next'] },
      server: { host: '127.0.0.1', port: 0, fs: { allow: [fileURLToPath(new URL('../../../../', import.meta.url))] } },
    })
    const { chromium, expect } = await import('@playwright/test')
    let browser
    try {
      await server.listen()
      browser = await chromium.launch({ headless: true,
        ...(process.env.NEXUS_E2E_CHROMIUM_PATH ? { executablePath: process.env.NEXUS_E2E_CHROMIUM_PATH } : {}) })
      const page = await browser.newPage({ viewport: { width: 1100, height: 900 } })
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/fixture`)
      const editor = page.locator('.setting-drawer:visible')
      const select = editor.locator('.model-name-select')
      const name = select.locator('input')
      const address = editor.getByLabel('Base URL'), key = editor.getByLabel('API Key')
      const fetch = editor.getByRole('button', { name: '获取模型', exact: true })
      await expect(fetch).toBeVisible({ timeout: 45000 })
      // Discovery must work before a model name has been selected.
      await address.fill('https://models.example/v1')
      await key.fill('fixture-key')
      await fetch.click()
      await expect(editor.locator('section .form-desc[role="status"]')).toContainText('已获取 2 个模型')
      await expect(name).toHaveValue('')
      await page.evaluate(() => { window.discoveryReply={ok:true,models:[],truncated:false} })
      await fetch.click()
      await expect(editor.locator('section .form-desc[role="status"]')).toContainText('模型列表为空')
      // Custom input still works with an empty remote catalog and does not create duplicate rows.
      await name.fill('manual-model')
      await page.locator('.t-select-option:visible').getByText('manual-model', { exact: true }).click()
      await page.evaluate(() => { window.discoveryReply={ok:true,models:['remote-a','remote-b'],truncated:false} })
      await fetch.click()
      await expect(editor.locator('section .form-desc[role="status"]')).toContainText('已获取 2 个模型')
      await expect(name).toHaveValue('manual-model')
      await select.click()
      await page.locator('.t-select-option:visible').getByText('remote-b', { exact: true }).click()
      await expect(name).toHaveValue('remote-b')
      const capacity = editor.locator('#model-context-window-k')
      await expect(capacity).toBeVisible()
      await expect(capacity).toHaveValue('200')
      await capacity.fill('10'); await capacity.blur()
      await editor.getByRole('button', {name:'测试连接',exact:true}).click()
      await expect.poll(() => page.evaluate(() => window.modelWindowChecks.length)).toBe(1)
      assert.equal(await page.evaluate(() => window.modelWindowChecks[0][2].options.context_window_k), 10)
      await editor.getByRole('button', {name:'保存并关闭',exact:true}).click()
      await expect.poll(() => page.evaluate(() => window.modelWindowWrites.length)).toBe(1)
      assert.equal(await page.evaluate(() => window.modelWindowWrites[0][2].options.context_window_k), 10)
      assert.equal(await page.evaluate(() => window.discoveryCalls[0][1].api_key), 'fixture-key')

      await page.evaluate(() => { window.discoveryReply={ok:false,models:[],truncated:false,code:'model_discovery_unsupported'} })
      await fetch.click()
      await expect(editor.getByRole('alert')).toContainText('不支持自动获取')
      await expect(name).toHaveValue('remote-b')
      await page.evaluate(() => { window.discoveryReply={ok:true,models:[],truncated:false} })
      await fetch.click()
      await expect(editor.locator('section .form-desc[role="status"]')).toContainText('模型列表为空')

      await page.evaluate(() => { window.discoveryDeferred=true })
      await fetch.click()
      await address.fill('https://other.example/v1')
      await page.evaluate(() => { window.releaseDiscovery({ok:true,models:['stale-model'],truncated:false});window.discoveryDeferred=false })
      await expect(editor.locator('section .form-desc[role="status"]')).toHaveCount(0)
      await select.click()
      await expect(page.locator('.t-select-option:visible').getByText('stale-model', {exact:true})).toHaveCount(0)
      await name.press('Escape')
      await page.setViewportSize({width:375,height:900})
      await expect(fetch).toBeInViewport()
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await page.screenshot({path:'/tmp/nexus-model-discovery-mobile.png'})

      await page.evaluate(() => {
        window.editorFixture.editing={provider:{id:'saved',name:'Custom',base_url:'https://saved.example/v1',key_configured:true,key_mask:'****',models:[]},
          model:{id:'model',name:'saved-model',display_name:'saved-model',model_type:'chat',options:{context_window_k:128}}};
        window.editorFixture.revision++;
        window.discoveryReply={ok:true,models:['saved-model'],truncated:false};
      })
      await expect(editor.locator('#model-context-window-k')).toHaveValue('128')
      await expect(editor.getByLabel('API Key')).toHaveValue('')
      await editor.getByRole('button',{name:'获取模型',exact:true}).click()
      await expect(editor.locator('section .form-desc[role="status"]')).toContainText('已获取 1 个模型')
      const saved = await page.evaluate(() => window.discoveryCalls.at(-1))
      assert.equal(saved[3], 'saved')
      assert.equal(saved[1].api_key, undefined)
      assert.deepEqual(errors, [])
    } finally {
      await browser?.close()
      await server.close()
    }
  })
