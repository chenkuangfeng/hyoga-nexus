# 验证记录

## 功能验证

- 后端最终定向回归：`uv run --locked pytest tests/test_global_runtime_settings.py tests/test_platform_migrations.py tests/test_platform.py tests/test_native_behaviour.py tests/test_publish_native_validation.py tests/test_run_transactions.py -q`，46 项通过。
- 管理端生产构建：`node scripts/build.mjs enterprise` 通过，生产模块图边界检查通过。

- 全局服务与 API：验证平台管理员权限、企业 owner 被拒绝、首次及后续乐观锁冲突、审计、不合法字段/类型、分数型超时和重试间隔、Token 无限和请求次数自动语义、硬上限应用顺序、Run 提交冻结/幂等重放、执行消费快照及旧 Run 兼容。
- 前端独立专项 9 项通过；设置地址/平台入口回归 10 项通过。另一次包含编辑器旧工具组回归的运行共 25 项通过、2 项工具组用例失败（补齐旧 mock 后显现，未改变工具组门禁以绕过断言）。
- 前端专项：验证新智能体继承、显式预算编辑、切换继承只移除受管理字段、不物化旧智能体缺省值、导航权限、保存和冲突保留草稿。
- Playwright：`corepack pnpm test:browser:enterprise --grep '全局运行配置'` 开发服务和真实管理端生产产物的两项用例均通过；包含保存请求、409 冲突、企业管理员拒绝、1440/720/375px 无横向溢出及暗色/减少动画模式下控件可见性。使用显式模拟 API，服务端接口另由 TestClient 验证，不等同真实部署验收。
- `node scripts/type-check.mjs enterprise` 通过：共享 core 682 项声明引用、管理端全部 62 个源文件和 Vue 模板（5 个工程）、426 项管理端声明引用。

## 已确认的仓库既有失败

已临时使用 HEAD 原始相关源码复现，不改写生产行为绕过断言：

- `tests/test_native_runtime.py::test_waiting_input_checkpoint_and_memory_draft_are_durable`：断言检查点应位于 system 消息，与现有工作记忆尾置行为不符。
- `tests/test_native_runtime.py::test_tool_timeout_exit_and_continuation_protocol`：断言最后四条消息角色，与现有尾部工作记忆消息不符。
- `NexusAgentEditorModal.test.ts` 原有测试缺少 `nexus-memory` mock，已在本次组件测试中补齐该 mock 与新增的数字输入标签指令 mock，以验证真实编辑器流程。
- `nexusAgentForm.test.ts` 的记忆开关用例：仍断言旧版默认召回行为。
- `localeKeyAudit.test.ts`：中文/繁体中文已有三个工具组/工具加载键未与其他语言对齐；本次新增运行配置键无缺失，语言消息语法编译通过。

数据库元数据测试原来硬编码表总数，新增配置表后改为验证 `run_context_blocks` 和 `global_runtime_settings` 的实际契约；迁移回环继续对完整 ORM 元数据检查。

## 环境与未通过门禁

后续补充的平台管理员无企业角色用例已能通过全局页面可见性的断言；导航拒绝步骤及再次运行时，Chromium 被系统 OOM 终止/创建页面超时，尚须在资源空闲时完整复跑。同一工作区另有独立任务运行构建与测试，未终止其进程。

当前机器约 1.9GB RAM。完整 `corepack pnpm type-check` 在工作台工程被 SIGKILL（137）；降低 Node 堆上限后报 JavaScript heap out of memory。完整 `corepack pnpm build` 在工作台渲染 chunk 阶段被系统 OOM 终止；640MB 堆上限则报 Node 堆不足。已按串行方式重试，未将失败当作通过。

本地开发数据库仍处于较早的迁移版本，本次未对其执行跨多条历史迁移的升级；空库升级和迁移回环在临时数据库验证。正式使用需升级数据库、重启后端并部署新前端。
