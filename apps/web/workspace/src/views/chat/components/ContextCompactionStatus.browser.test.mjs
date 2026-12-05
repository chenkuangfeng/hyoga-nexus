// Real Vue rendering driven by the same replayable Run reducer used by NexusChatPage.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('chat compaction status follows live events, replay, completion and cancellation',
  { skip: process.env.NEXUS_COMPACTION_BROWSER !== '1', timeout: 90_000 }, async () => {
    const root = fileURLToPath(new URL('../../../../', import.meta.url))
    const core = fileURLToPath(new URL('../../../../../core/src', import.meta.url))
    const server = await createServer({
      root, configFile:false, cacheDir:root+'/node_modules/.vite-compaction-status-test',
      plugins:[vue(), {
        name:'compaction-status-fixture',
        configureServer(server) {
          server.middlewares.use((req,res,next) => {
            if (req.url !== '/fixture') return next()
            res.setHeader('Content-Type','text/html')
            res.end('<html><body style="margin:0"><div id="app"></div><script type="module" src="/compaction-status-fixture.js"></script></body></html>')
          })
        },
        resolveId(id) { if (id === '/compaction-status-fixture.js') return '\0'+id },
        load(id) {
          if (id !== '\0/compaction-status-fixture.js') return
          return `
            import {createApp,h,shallowRef} from 'vue';
            import {createI18n} from 'vue-i18n';
            import ContextCompactionStatus from '/src/views/chat/components/ContextCompactionStatus.vue';
            import {emptyRunState,appendEvent,isCompacting,compactionPhase} from '/src/views/native/nativeRunState.ts';
            import zh from '@nexus-web/core/i18n/locales/zh-CN.ts';
            import '/src/assets/theme/theme.css';
            const run = {id:'r',status:'running'};
            const state = shallowRef(emptyRunState(run));
            let sequence = 0;
            window.compactionFixture = {
              send(kind,id,phase) {
                const event = {event_id:'e'+(++sequence),run_id:'r',sequence,event_type:kind,schema_version:1,payload:{operation_id:id,phase},occurred_at:new Date().toISOString()};
                state.value = appendEvent(state.value,event);
              },
              status(status) { state.value = {...state.value,run:{...run,status}} },
              replay() { const events = state.value.events; state.value = events.reduce(appendEvent,emptyRunState(run)) }
            };
            createApp({render:()=>h(ContextCompactionStatus,{active:isCompacting(state.value),phase:compactionPhase(state.value)})})
              .use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}})).mount('#app');
          `
        },
      }],
      resolve:{alias:{'@nexus-web/core':core,'@':root+'/src'},dedupe:['vue','vue-i18n']},
      optimizeDeps:{noDiscovery:true,entries:[],include:['vue','vue-i18n']},
      server:{host:'127.0.0.1',port:0,fs:{allow:[fileURLToPath(new URL('../../../../../',import.meta.url))]}},
    })
    const {chromium,expect} = await import('@playwright/test')
    let browser
    try {
      await server.listen()
      browser = await chromium.launch({headless:true,args:['--js-flags=--max-old-space-size=256']})
      const page = await browser.newPage({viewport:{width:375,height:812}})
      const errors=[]
      page.on('pageerror',error=>errors.push(error.message))
      await page.goto(server.resolvedUrls.local[0]+'fixture')
      await page.waitForFunction(()=>Boolean(window.compactionFixture))
      const hint=page.getByRole('status')
      await expect(hint).toHaveCount(0)
      await page.evaluate(()=>window.compactionFixture.send('context.compaction.started','c1','tool'))
      await expect(hint).toHaveText('正在整理工具结果…')
      await expect(hint).toHaveAttribute('aria-atomic','true')
      await page.evaluate(()=>window.compactionFixture.replay())
      await expect(hint).toHaveText('正在整理工具结果…')
      await page.evaluate(()=>window.compactionFixture.send('context.compaction.phase','c1','model'))
      await expect(hint).toHaveText('正在生成上下文摘要…')
      await page.evaluate(()=>window.compactionFixture.send('context.compaction.phase','c1','history'))
      await expect(hint).toHaveText('正在提取历史摘录…')
      await page.emulateMedia({reducedMotion:'reduce',colorScheme:'dark'})
      await page.evaluate(()=>document.documentElement.setAttribute('theme-mode','dark'))
      assert.equal(await hint.locator('[aria-hidden]').evaluate(el=>getComputedStyle(el).animationName),'none')
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
      await page.evaluate(()=>window.compactionFixture.send('context.compaction.finished','c1'))
      await expect(hint).toHaveCount(0)
      await page.evaluate(()=>window.compactionFixture.send('context.compaction.started','c2'))
      await expect(hint).toBeVisible()
      await page.evaluate(()=>window.compactionFixture.status('cancelled'))
      await expect(hint).toHaveCount(0)
      assert.deepEqual(errors,[])
    } finally {
      await browser?.close()
      await server.close()
    }
  })
