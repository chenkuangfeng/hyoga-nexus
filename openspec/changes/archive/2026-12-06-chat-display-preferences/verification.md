# 验证记录

## 已执行

- `uv run --locked pytest tests/test_auth.py -q`：13 通过。
- `uv run --locked pytest tests/test_chat_display_preferences.py -q`：7 通过，覆盖局部合并、清除、账号隔离、非法字段、严格布尔校验、认证和 CSRF。
- 前端 `chatDisplay.test.ts`、`nexusAgentEvents.test.ts`、`AgentStreamDisplay.artifacts.test.mjs`、`answerToolbarCompletion.test.mjs`：33 通过，覆盖展示投影、事件映射与既有操作回归。
- 本次变更的 `vue-tsc --noEmit` 专项检查通过：API 类型与客户端、偏好 store、展示投影、选择器、时间线和常规设置（复用现有依赖声明，缺失声明回到真实源码）。临时配置位于被忽略的 `apps/web/node_modules/.cache/chat-display-check.json`。
- Playwright「对话显示偏好服务端保存，刷新后保留并可回退失败」通过，含窄屏尺寸检查。
- `git diff --check` 通过。

## 验证限制

- 完整 `pnpm type-check` 被系统 OOM/SIGKILL 终止，不能记为通过；未运行完整生产构建和全量测试。
- 常规浏览器命令受本机约 1.9GB RAM、swappiness=0 限制。改用临时配置直接启动相同 Vite 应用及单进程 Chromium，减少包装进程占用；用例与 API fixture 保持真实组件行为。单进程浏览器不能可靠复用多个测试上下文，因此设置页与对话页分别运行。
- 对话页的简洁聚合、完整/调试/隐藏切换、失败保留、会话隔离与恢复默认、窄屏断言均已跑通，但完整用例收尾的控制台检查仍失败：Vite 被 OOM 杀死后 Mermaid 动态模块请求失败。内核日志确认 node 被 OOM 终止，不将该结果表述为浏览器用例通过。
- 补齐测试环境中 Mermaid core 的 CommonJS 依赖预打包（dayjs、sanitize-url、fastdom），未替换或屏蔽图表渲染器。全量 Mermaid 预打包同样超出内存，未采用该配置。
- 变更保持未归档，待资源充足时执行 `pnpm test:browser:workspace --grep '对话显示偏好|工具过程合并'`，完成剩余验证再同步规格。

## 工具链底部运行反馈

- 独立启动真实工作台及 Chromium 的三个专项 Playwright 用例通过，覆盖简洁、隐藏、换会话、工具长进展与追加消息。常规 Playwright 启动仍受 Vite 依赖预打包资源限制。
- 事件投影、轨迹组件浏览器用例、进度/样式和 Mermaid 流式专项通过。修改的六个 Vue 文件通过脚本和模板编译。语言包检查中新增与引用键检查通过，现有 nexusAgent 三组缺失键导致总对齐检查失败。
