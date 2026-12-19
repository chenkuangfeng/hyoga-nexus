// Opt in with NEXUS_TRAJECTORY_BROWSER=1. Real Vue component, TDesign and workspace theme.
import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

test('readable request segments, separate definitions, response sections and plain assistant results support keyboard/mobile',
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
            origin.context_sources = { agent: 1, memory: 1, private_name: 5 };
            origin.request_snapshot.diagnostics = { layers: { history: 80 }, change: 'initial', assembly_ms: 4 };
            origin.request_snapshot.context_preparation = { milliseconds: 27, hits: ['memory', 'skills'] };
            origin.request_snapshot.messages.push(
              {role:'user',content:'检查两项'},
              {role:'assistant',content:'先读取存档',tool_calls:[{id:'history',name:'archive_lookup',arguments:JSON.stringify({query:'archive',filters:{enabled:true,tags:['a','b']}})}]},
              {role:'tool',tool_call_id:'history',content:JSON.stringify({answer:'先前资料',rows:[{id:1}]})}
            );
            origin.request_snapshot.tools = [{name:'read_a',description:'定义说明只在独立标签出现',parameters:{type:'object',properties:{query:{type:'string',description:'检索词'}},required:['query']},side_effects:false}];
            origin.response_snapshot.tool_calls[0].arguments = JSON.stringify({query:'alpha',options:{enabled:true,ids:[1,2]}});
            const failed = record(2, [result('a'),result('b')], 'failed');
            const completed = record(3, [result('a'),result('b')]);
            completed.turn = 6;
            failed.response_snapshot.cache_read_reported = false;
            completed.response_snapshot.input_tokens_total = 150;
            completed.response_snapshot.text = '检查完成';
            failed.error_code = 'model_request_failed';
            const messages = [{id:'u',run_id:'r',sequence:1,role:'user',content:'检查两项',created_at:'2026-12-01T00:00:00Z'},
              ...['a','b'].map((id,index)=>({id,run_id:'r',sequence:index+2,...result(id),created_at:'2026-12-01T00:00:01Z'})),
              {id:'steer',run_id:'r',sequence:4,role:'user',content:'只检查上海环境',created_at:'2026-12-01T00:00:02.5Z'},
              {id:'answer',run_id:'r',sequence:5,role:'assistant',content:'检查完成',created_at:'2026-12-01T00:00:04Z'}];
            const event = (event_type, time, payload = {}) => ({run_id:'r', event_type, occurred_at:'2026-12-01T00:'+(time.includes(':') ? time : '00:' + time)+'Z',payload});
            const eventsByRun = new Map([['r', [
              event('run.queued', '00'),
              event('context.assembled', '00.100', {blocks:[{},{}]}),
              event('runtime.thread_restarted', '00.200'),
              event('runtime.thread_synced', '01:04', {sequence:42}),
              event('tool.started', '01.200', {invocation_id:'ia',tool_call_id:'a'}),
              event('tool.started', '01.300', {invocation_id:'ib',tool_call_id:'b'}),
              event('tool.completed', '01.500', {invocation_id:'ib'}),
              event('tool.completed', '02.000', {invocation_id:'ia'}),
              event('run.completed', '01:05'),
            ]]]);
            window.trajectoryFixture = reactive({records:[origin,failed,completed],messages,eventsByRun,loading:false,error:false});
            window.trajectoryData = {origin,failed,completed,messages};
            createApp({render:()=>h(ChatTrajectory,window.trajectoryFixture)}).use(Alert).use(Loading).use(Empty).use(Button).use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':zh}})).mount('#app');`
        },
      }],
      resolve: { alias: { '@nexus-web/core': core, '@': root + '/src' }, dedupe: ['vue', 'vue-i18n'] },
      optimizeDeps: { noDiscovery: true, entries: [], include: ['tdesign-vue-next', 'vue', 'vue-i18n', 'highlight.js', 'dompurify', 'katex', ...['alert', 'loading', 'empty', 'button'].map(name => `tdesign-vue-next/es/${name}/index.mjs`)] },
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
      page.on('pageerror', error => { errors.push(error.message); console.error(error.message) })
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/fixture`, { timeout: 90_000 })
      const tool = page.locator('[data-kind="tool"]').filter({ hasText: 'read_a' })
      const inspector = page.getByTestId('trajectory-inspector')
      await expect(page.locator('.trajectory__overview')).toContainText('占输入 32%')
      const run = page.locator('tbody[data-run-id="r"]')
      const runToggle = run.getByRole('button', { name: 'Run 1 · 共 3 轮 · 1 分 5 秒' })
      const inputs = run.locator('[data-kind="user"]')
      await expect(inputs.locator('.trajectory__summary')).toHaveText(['检查两项', '只检查上海环境'])
      await inputs.nth(1).click()
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-content')).toHaveText('只检查上海环境')
      await expect(runToggle).toHaveAttribute('aria-expanded', 'true')
      await runToggle.press('Enter')
      await expect(runToggle).toHaveAttribute('aria-expanded', 'false')
      await expect(inputs.first()).toBeHidden()
      await expect(tool).toBeHidden()
      await runToggle.press('Space')
      await expect(inputs.nth(1)).toBeVisible()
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
      await expect(inspector.getByTestId('trajectory-tool-elapsed')).toContainText('800')
      await expect(inspector).not.toContainText('结果b')
      await expect(inspector.getByTestId('trajectory-request')).toHaveCount(0)

      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #1'}).click()
      await expect(inspector.getByRole('tab')).toHaveCount(3)
      await expect(inspector.getByRole('tab').nth(0)).toHaveText('请求信息')
      await expect(inspector.getByRole('status')).toContainText('线程已重建')
      await expect(inspector.getByRole('status')).toContainText('#42')
      await expect(inspector.getByTestId('trajectory-sources')).toContainText('记忆 × 1')
      await expect(inspector).not.toContainText('private_name')
      await expect(inspector.getByRole('tab').nth(1)).toHaveText('响应信息')
      await expect(inspector.getByRole('tab').nth(2)).toHaveText('工具定义')
      await expect(inspector.getByRole('tab', {name:'请求信息'})).toHaveAttribute('aria-selected','true')
      await expect(inspector.locator('.trajectory__metrics')).toContainText('启动准备耗时')
      await expect(inspector.locator('.trajectory__metrics')).toContainText('常驻记忆 · 技能目录')
      await inspector.locator('.trajectory__diagnostics summary').click()
      await expect(inspector.locator('.trajectory__diagnostics')).toContainText('历史 · 80')
      await expect(inspector.getByTestId('trajectory-request')).toContainText('先前资料')
      await expect(inspector.getByTestId('trajectory-request').locator('[data-segment-kind]')).toHaveCount(4)
      assert.deepEqual(await inspector.getByTestId('trajectory-request').locator('[data-segment-kind]').evaluateAll(elements => elements.map(element => element.getAttribute('data-segment-kind'))), ['conversation','conversation','conversation','calls'])
      await expect(inspector.getByTestId('trajectory-request')).toContainText('archive_lookup')
      const historyCalls = inspector.getByTestId('trajectory-request').locator('[data-segment-kind="calls"]')
      await expect(historyCalls.getByTestId('trajectory-request-call')).toHaveCount(1)
      await expect(historyCalls.getByTestId('trajectory-request-call')).toContainText('archive')
      await expect(historyCalls.getByTestId('trajectory-request-call').locator('.trajectory__calls-index')).toHaveText('1')
      await expect(historyCalls.getByTestId('trajectory-request-result')).toContainText('先前资料')
      await expect(inspector.getByTestId('trajectory-request').locator('[data-segment-kind="result"]')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-request')).not.toContainText('"messages"')
      await expect(inspector.getByTestId('trajectory-request')).not.toContainText('定义说明只在独立标签出现')
      await expect(inspector.getByTestId('trajectory-request').locator('.trajectory-value__fields')).not.toHaveCount(0)
      await expect(inspector.locator('.trajectory__metrics')).toContainText('100 / 20')
      await expect(inspector.getByTestId('trajectory-response')).toHaveCount(0)
      await inspector.getByRole('tab', {name:'请求信息'}).press('ArrowRight')
      await expect(inspector.getByRole('tab', {name:'响应信息'})).toBeFocused()
      await expect(inspector.getByTestId('trajectory-response-call')).toHaveCount(2)
      await expect(inspector.getByTestId('trajectory-response-call').first()).toContainText('read_a')
      await expect(inspector.getByTestId('trajectory-response-call').first()).toContainText('alpha')
      await expect(inspector.getByTestId('trajectory-returned-result')).toContainText('无文本响应')
      await expect(inspector.getByTestId('trajectory-response')).not.toContainText('"tool_calls"')
      await expect(inspector.getByTestId('trajectory-response')).not.toContainText('"query"')
      await expect(inspector.getByTestId('trajectory-response')).not.toContainText('检查完成')
      await inspector.getByRole('tab', {name:'响应信息'}).press('Home')
      await expect(inspector.getByRole('tab', {name:'请求信息'})).toBeFocused()
      await inspector.getByRole('tab', {name:'请求信息'}).press('End')
      await expect(inspector.getByRole('tab', {name:'工具定义'})).toBeFocused()
      await expect(inspector.getByTestId('trajectory-definitions')).toContainText('定义说明只在独立标签出现')
      await expect(inspector.getByTestId('trajectory-definitions')).not.toContainText('检索词')
      await expect(inspector.getByTestId('trajectory-definitions')).not.toContainText('properties')

      await page.locator('[data-kind="assistant"]').click()
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-content')).toHaveText('检查完成')
      await expect(inspector.getByTestId('trajectory-request')).toHaveCount(0)
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #3'}).click()
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByTestId('trajectory-returned-result')).toContainText('检查完成')
      await expect(inspector.getByTestId('trajectory-response-calls')).toContainText('本次响应没有工具调用')
      await page.evaluate(() => { window.trajectoryFixture.records[2].response_snapshot.text = JSON.stringify({answer:'结构化结果',meta:{ok:true}}) })
      await expect(inspector.getByTestId('trajectory-returned-result')).toContainText('结构化结果')
      await expect(inspector.getByTestId('trajectory-returned-result')).not.toContainText('"answer"')
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #2'}).click()
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByRole('alert')).toHaveText('model_request_failed')

      await page.evaluate(() => {
        window.trajectoryFixture.messages.push({id:'legacy',run_id:'r',sequence:9,role:'assistant',content:'旧助手正文',created_at:'2026-12-01T00:00:09Z'})
      })
      await page.locator('[data-kind="assistant"]').filter({hasText:'旧助手正文'}).click()
      await expect(inspector.getByRole('tab')).toHaveCount(0)
      await expect(inspector.getByTestId('trajectory-content')).toHaveText('旧助手正文')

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
      await page.evaluate(() => {
        const parent = structuredClone(window.trajectoryData.completed)
        Object.assign(parent, {id:'compaction-4',sequence:4,turn:6,purpose:'context_compaction',input_estimate_tokens:9000,
          usage:{},run_total_tokens:426,request_snapshot:{compaction:{reason:'threshold',tokens_before:9000,trigger_tokens:8500,target_tokens:2000}},
          response_snapshot:{text:'压缩摘要：保留任务目标',compaction:{tokens_after:1800,omitted_messages:8,strategy:'model_summary',changed:true}}})
        const child = structuredClone(window.trajectoryData.completed)
        Object.assign(child, {id:'summary-5',sequence:5,turn:7,purpose:'context_summary',usage:{input:60,output:6},run_total_tokens:426,
          request_snapshot:{parent_record_id:parent.id,messages:[{role:'system',content:'Summarize history'},{role:'user',content:'旧历史正文'}],tools:[]},
          response_snapshot:{text:'压缩摘要：保留任务目标',tool_calls:[],total_tokens:66}})
        window.trajectoryFixture.records.push(parent, child)
      })
      await expect(runToggle).toHaveText('Run 1 · 共 3 轮 · 1 分 5 秒')
      await expect(run.locator('.trajectory__summary').filter({ hasText: '模型请求 #3' })).toContainText('第 6 轮')
      const compression = page.locator('[data-kind="compaction"]')
      await expect(compression).toContainText('9,000 → 1,800')
      await expect(compression.locator('.trajectory__tokens')).toBeEmpty()
      await expect(page.locator('.trajectory__stat').first()).toContainText('4')
      await compression.focus()
      await page.keyboard.press('Enter')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('8,500')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('达到压缩阈值')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('压缩摘要：保留任务目标')
      await inspector.getByRole('button', {name:'摘要模型请求 #5'}).click()
      await expect(inspector.getByTestId('trajectory-request')).toContainText('旧历史正文')
      await expect(inspector).toContainText('66')
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByTestId('trajectory-returned-result')).toContainText('压缩摘要：保留任务目标')
      await inspector.getByRole('button', {name:'上下文压缩 #4'}).click()
      await page.evaluate(() => {
        const parent = window.trajectoryFixture.records.find(record => record.id === 'compaction-4')
        parent.response_snapshot.compaction.strategy = 'bounded_excerpts'
        parent.response_snapshot.compaction.degraded_reason = 'summary_input_exceeds_window'
      })
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('摘要输入超过窗口')
      await page.evaluate(() => {
        const parent = window.trajectoryFixture.records.find(record => record.id === 'compaction-4')
        Object.assign(parent.response_snapshot.compaction,{phase:'history',model_called:true,degraded_reason:'summary_above_budget',summary_result_tokens:9000,summary_acceptance_tokens:8499,protected_tokens:7000,source_records:300,omitted_records:290,summary_attempts:2,checkpoint_saved:true})
      })
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('摘要加近期消息后仍超过接受上限，已弃用')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('8,499')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('来源记录数')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('290')
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('检查点已保存')
      await page.evaluate(() => {
        window.trajectoryFixture.records.find(record => record.id === 'compaction-4').response_snapshot.compaction.checkpoint_saved = false
      })
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('检查点未保存')
      await page.evaluate(() => {
        window.trajectoryFixture.records = window.trajectoryFixture.records.filter(record => record.id !== 'summary-5')
        const parent = window.trajectoryFixture.records.find(record => record.id === 'compaction-4')
        Object.assign(parent.response_snapshot.compaction,{phase:'tool',model_called:false,strategy:'hermes_tool_prune',degraded_reason:null})
      })
      await expect(inspector.getByRole('heading',{name:'工具结果整理',exact:true})).toBeVisible()
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('不调用模型、不产生额外模型 Token 消耗')
      await expect(page.locator('.trajectory__stat').first()).toContainText('3')
      await page.evaluate(() => {
        const parent = window.trajectoryFixture.records.find(record => record.id === 'compaction-4')
        Object.assign(parent.response_snapshot.compaction,{phase:'history',model_called:false,strategy:'bounded_excerpts'})
      })
      await expect(inspector.getByTestId('trajectory-compaction')).toContainText('本次没有调用摘要模型')

      await page.setViewportSize({width:375,height:812})
      await expect(inspector.getByTestId('trajectory-compaction')).toBeVisible()
      await page.screenshot({path:'/tmp/nexus-compaction-mobile.png',fullPage:true})
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'compaction has no mobile page overflow')
      await page.setViewportSize({width:1280,height:800})
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #1'}).click()
      await inspector.getByRole('tab', {name:'工具定义'}).click()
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
      // Natural-language bodies share Markdown; parameter strings remain literal.
      await page.setViewportSize({ width: 1280, height: 800 })
      await page.evaluate(() => {
        const md = '## 格式检查\n\n- **重点**\n\n| 项目 | 状态 |\n| --- | --- |\n| 文件 | 正常 |\n\n```text\n原文代码\n```\n\n<script>window.trajectoryUnsafe = true</script>\n[危险链接](javascript:alert(1))'
        window.trajectoryFixture.records[0].request_snapshot.messages.find(message => message.role === 'user').content = md
        window.trajectoryFixture.records[2].response_snapshot.text = md
        window.trajectoryFixture.messages.find(message => message.id === 'a').content = md
        window.trajectoryFixture.records[0].response_snapshot.tool_calls[0] = {id:'a',name:'read_a',arguments:JSON.stringify({query:'**保持参数原文**'})}
      })
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #1'}).click()
      await inspector.getByRole('tab', {name:'请求信息'}).click()
      await expect(inspector.getByTestId('trajectory-request').getByRole('heading', {name:'格式检查'})).toBeVisible()
      await expect(inspector.getByTestId('trajectory-request').locator('strong').filter({hasText:'重点'})).toHaveCount(1)
      await expect(inspector.getByTestId('trajectory-request').locator('table')).toHaveCount(1)
      await expect(inspector.getByTestId('trajectory-request').locator('pre code')).toContainText('原文代码')
      await page.locator('[data-kind="request"]').filter({hasText:'模型请求 #3'}).click()
      await inspector.getByRole('tab', {name:'响应信息'}).click()
      await expect(inspector.getByTestId('trajectory-returned-result').getByRole('heading', {name:'格式检查'})).toBeVisible()
      await tool.click()
      await expect(inspector.getByTestId('trajectory-tool-result').getByRole('heading', {name:'格式检查'})).toBeVisible()
      await expect(inspector.getByTestId('trajectory-tool-call')).toContainText('**保持参数原文**')
      await expect(inspector.getByTestId('trajectory-tool-call').locator('strong').filter({hasText:'保持参数原文'})).toHaveCount(0)
      await expect(inspector.locator('script, a[href^="javascript:"]')).toHaveCount(0)
      assert.equal(await page.evaluate(() => window.trajectoryUnsafe), undefined)
      await page.setViewportSize({width:375,height:812})
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Markdown has no mobile page overflow')
      await page.locator('[data-kind="compaction"]').click()
      await page.evaluate(() => {
        window.trajectoryFixture.records.find(record => record.id === 'compaction-4').response_snapshot.text = '## 摘要结论\n\n- **保留任务目标**'
        const child = structuredClone(window.trajectoryData.completed)
        Object.assign(child, {id:'summary-5',sequence:5,turn:7,purpose:'context_summary',
          request_snapshot:{parent_record_id:'compaction-4',messages:[],tools:[]},
          response_snapshot:{text:'## 模型摘要\n\n- 已确认结论',tool_calls:[]}})
        window.trajectoryFixture.records.push(child)
      })
      await expect(inspector.getByTestId('trajectory-compaction').getByRole('heading', { name: '摘要结论' })).toBeVisible()
      await inspector.getByRole('button', { name: '摘要模型请求 #5' }).click()
      await inspector.getByRole('tab', { name: '响应信息' }).click()
      await expect(inspector.getByTestId('trajectory-returned-result').getByRole('heading', { name: '模型摘要' })).toBeVisible()
      assert.deepEqual(errors, [])
    } finally {
      await browser?.close()
      await server.close()
    }
  })
