# 验证记录

环境为 Linux、Python 3.11、临时 SQLite 数据库、Node.js 22 与 pnpm 10。没有在用户的实际 Windows 数据库上执行删除，也未做 PostgreSQL 实机验收。

## 已通过

- 后端会话删除、产物、worker 并发、未知运行恢复和派发账本的 72 项回归。
- 完整前端类型检查：core 声明解析、workspace 45 组、enterprise 5 组均通过。
- 两个应用的生产构建和应用依赖边界检查。
- 新增删除会话浏览器专项：确认必须说明产物、操作前不发删除请求、202 时保留会话并展示删除中、后台完成后移除侧栏。

小内存环境下默认类型检查/构建进程曾被 SIGKILL。使用相同编译器和配置，调整进程参数后完成：先单独运行 core vue-tsc，使用 `--max-old-space-size=768 --max-semi-space-size=1 --optimize-for-size --no-concurrent-marking --no-concurrent-sweeping`，随后执行完整 `pnpm type-check`。生产构建也使用这些 Node 参数，配合 `GOMEMLIMIT=96MiB GOMAXPROCS=1 MALLOC_ARENA_MAX=1` 分别执行 Vite 的 workspace/enterprise 原配置，未改变源码或构建内容。

## 全量前端单测的既有失败

全部单测已经实际执行；不将失败记为通过。根构建脚本 8 项通过；core 221 项通过、11 项失败；workspace 1851 项通过、5 项失败、5 项跳过；enterprise 111 项通过、4 项失败。

- core 智能体编辑器 8 项：测试替身缺少当前组件依赖的 `@nexus-web/core/api/nexus-memory`。
- core 另外 3 项：已有 `nexusAgent.toolGroupSwitch.executionUnavailable` 翻译键不一致；已有“租户”文案；记忆翻译检查仍扫描不存在的 `apps/web/admin/src`。
- workspace 5 项：未修改的 `ChatTrajectory.vue` 字号字面量超过原样式基线；记忆开关旧断言；3 项旧占位断言仍要求已经实现的界面保持占位。
- enterprise 4 项：未修改的 `stores/context.test.ts` 权限状态断言。

上述组件、测试和对应状态模块与当前 HEAD 相同。本次六种语言的变更仅新增三个一致的 chatHeader 删除文案键；不修改已有失败对应的翻译键或旧文案，不混入与本任务无关的修复。

## 完整浏览器回归

开发环境 workspace 完整回归出现 `Page crashed`：2 项通过、11 项失败；单独新进程运行删除专项通过。继续以已构建生产产物复核，并单独执行 enterprise 全部回归。最终结果在 tasks.md 补充；完整门禁未通过前不归档本变更。
