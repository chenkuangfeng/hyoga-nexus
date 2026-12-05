# 设计

## 数据来源

- **分母（窗口总量）**：Runtime 已从 `ExecutionBudget.max_context_tokens` 获得本次 Run 生效的窗口；平台在提交时已按 `min(智能体 context_window_k, 模型 context_window_k)` 解析。Runtime 将其加入 `model.started`、恢复请求的 `model.started` 与 `model.completed` 事件，并写入轨迹请求快照的 `max_context_tokens`。前端不重复解析模型/智能体配置。
- **分子（已用）**：使用 `input_estimate_tokens`，即发送前对完整输入（历史、工具定义、本轮内容）的估算；`model.completed` 使用 `request_input_estimate_tokens`。`run_total_tokens` 是 Run 累计请求与输出计费量，不能作为上下文占用。
- **持久化回放**：页面重新打开已完成会话时实时事件为空，改用已加载的 `RunTrajectoryRecord`：取最近一条携带 `max_context_tokens` 且非上下文压缩操作的记录。旧记录没有该字段时隐藏指示器。

## 前端

- 纯函数 `utils/contextUsage.ts` 负责事件/轨迹解析、数值校验、百分比取整与阈值分级，便于单元测试；非法或缺失字段返回 `null`。
- `components/chat/ContextUsageIndicator.vue` 渲染 `16px` 环形进度与百分比文本。颜色阈值：`>= 90%` 危险、`>= 75%` 警告（小窗口的压缩触发比例不低于 75%），其余为次要文本色；颜色之外始终有百分比文字和 `aria-label`。
- 组件放在输入框底部控制栏、智能体选择器右侧（`Input-field.vue` 的 `nexusMode` 控制区），这是对话页在紧凑/嵌入模式下唯一常驻的操作区。
- 悬浮或点击打开明细：已用、总量、剩余 Tokens，并注明「按最近一次请求发送前的输入估算」。无供应商实际 usage 时不把估算标成实际值。
- 欢迎态、无会话和无模型请求时不渲染。

## 兼容与风险

- 事件 payload 与轨迹快照新增可选字段，属于向后兼容增量；现有 usage 账本只读取 `usage` 字段，不受影响。
- 旧 Run 或旧快照没有窗口字段时前端隐藏，不回填猜测值；不做数据迁移。
- 百分比以完整窗口为分母，不减去输出预留；输出预留和压缩阈值仍由 Runtime 决定。
