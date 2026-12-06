# 设计：WeKnora 风格对话页接入 Nexus 会话与 Run

> 状态：已确认（与 proposal.md 一并确认）。

## 1. 参考映射

| WeKnora（e1f9a6166） | Nexus 当前状态 | 处理 |
| --- | --- | --- |
| `views/chat/index.vue` | 已复制，只在助手面板使用 | 作为主页面骨架，替换数据层 |
| `components/Input-field.vue` | 已复制，依赖 `api/chat`、知识库选择 | 去掉知识库与附件依赖，保留输入、发送、停止、排队、steer |
| `views/chat/components/AgentStreamDisplay.vue` | 已复制，与参考相差约 22 行 | 以参考版本为准，事件源改为 Run 事件 |
| `views/chat/components/ToolResultRenderer.vue`、`ToolApprovalCard.vue` | 已复制，有 Nexus 专用变体 | 保留 Nexus 变体（如 `NexusDocResult`），其余对齐参考 |
| `composables/useChatStreamHandler.ts` | 未接入 | 用 Run 事件 + `nativeRunState.ts` 替代 WeKnora 的 SSE 处理 |
| `stores/chatResources.ts` | 未接入 | 评估后只保留会话列表所需部分 |

## 2. 数据层

- 会话：`listSessions` / `createSession` / `getSession` 使用 `api/native-runs.ts` 已有的封装，并补充重命名与删除（如后端支持，否则隐藏）。
- 消息：历史消息来自 `GET .../messages`，映射为 WeKnora 消息模型（`role`、`content`、`events`、`created_at`）。映射函数独立成模块，便于测试。
- Run：提交返回 `RunView`；事件订阅沿用 native-run-workbench 的 SSE 客户端；按 `sequence` 去重，`Last-Event-ID` 续读。

## 3. 路由

- `/platform/creatChat`：新建页；选择已发布智能体后创建会话并跳转 `/platform/chat/:chatid`。
- `/platform/chat/:chatid`：会话页；会话不存在或无权限时显示错误状态，不泄漏其他空间的信息。
- `/platform/knowledge-bases/:kbId/creatChat`：重定向到 `/platform/creatChat`（待确认决定第 3 项）。
- `/platform/native`、`/platform/native/sessions/:sessionId`：重定向到对应会话页（待确认决定第 4 项）。

## 4. 与参考实现的已知偏离

以下偏离在实施时逐条记录到 `apps/web/docs/design.md`：

- 知识库、引用、附件、推荐追问、后台任务：v1 不提供（见 proposal 第 4 项）。
- 会话 ID 与路由参数使用 Nexus UUID，不使用 WeKnora 的会话格式。
- 权限判断全部交给服务端；前端隐藏按钮只作为体验优化。

## 5. 测试

- 纯函数与映射：消息映射、事件去重、排队与 steer 状态（单元测试）。
- 组件：输入区的发送/停止/排队、告警条的三个操作、会话页的加载/空/错误状态。
- 样式守卫与 i18n 审计沿用现有测试。
- `pnpm build` 与浏览器用例需要在内存充足的环境执行（本机因内存不足无法完成完整构建）。

## Hermes steer 与回答归属

源码对比：本地 Hermes `agent/agent_runtime_helpers.py::apply_pending_steer_to_tool_results` 和 `agent/turn_iteration_prep.py::_inject_steer_after_newest_tool_result` 把 steer 作为独立 user 消息放到工具结果之后，继续当前执行；`agent/prompt_builder.py::steer_user_row` 标识其来源。Hermes 还提供 interrupt / queue 模式，本次对齐执行中补充指令的 steer 路径，不扩展忙时模式。Nexus `directives.consume` 已按顺序原子落库和消费，orchestrator 在完整工具批次后的轮边界接收，保留现有授权、幂等与完成前补消费机制。

前端以 run_id 作为回答归属，不因同一 Run 内的 user_steer 分割回答。中间工具、文本、引用聚合成一个回答，事件流只投影一次；不同 Run 即使文本相同也保留各自回答。pendingUsers 在当前 Run 回答前展示；纯投影处理不修改消息、事件或创建执行。

### 流式回复位置与可读性

沿用 WeKnora 的工具时间线与答复正文组件。事件投影先完成工具与思考关联，再用同一有序时间线渲染，稳定事件 ID 承接增量。共享 Markdown 渲染保留流式语法稳定处理，移除尾部遮罩。

### 追加消息气泡去重

遵循 WeKnora `useChatStreamHandler.ts` 以消息 ID 复用即时气泡的方式。Native 在消费追加指令时使用指令 ID 写入对应的用户消息，前端保留提交响应中的 ID，并优先展示同 ID 的持久消息。Run 内的回答聚合以 Run ID 为作用域，按最后一条相关消息定位。输入框先消费当前草稿，再发送事件，忽略重复到达的旧输入事件。

阶段性回复沿用持久化的 `message.completed`，工具轮附加 `interim` 标记。模型明确提供的可展示思考内容通过 `reasoning.delta` 和 `reasoning.completed` 独立传递。参考 WeKnora `internal/agent/think.go`、`useChatStreamHandler.ts` 和 `AgentStreamDisplay.vue`，沿用紧凑工具步骤、灯泡图标和思考折叠。

SenseNova 的 Chat Completions 使用 `reasoning` 作为可展示思考字段。兼容适配器优先读取 `reasoning_content`，缺少该字段时读取 `reasoning`。

Web 对话统一采用 WeKnora e1f9a6166 的顺序。思考与工具在同一时间线渲染，工具开始时把预告正文归入过程，工具进展挂在其步骤上，移除独立助手抬头、整轮计时条与浮动思考块。SenseNova 字段兼容和轨迹耗时沿用现有契约。

本次沿用 WeKnora 的工具、思考和交互组件。借鉴 Hermes 的末尾状态槽，以一张固定三行卡呈现当前行动、累计时间与两行最新进展。正文由现有 Run 完成事件定稿，并以模型轮次形成稳定键；每段吸收上一段定稿后产生的思考和工具，段标题由助手头像与名称组成，思考与工具以概要行折叠在标题下方，点击概要行展开。待处理审批、提问和失败在对话直接呈现。无正文的尾部过程在结束时单独保留。

段标题由助手头像与名称组成，其下折叠概要行复用 WeKnora 的过程树概要和展开箭头。底部增加固定四行空间，包括标题及最多三行预览。无思考增量时按模型阶段显示等待反馈。工具步骤在启动时即展示名称，没有上报时显示正在等待结果，已返回的最近工具在下一段定稿前仍可查看简要信息。

工作台 Run 创建时记录内置公开进展策略，恢复时继承原 Run 的策略。Native 按 WeKnora 的请求级运行提示思路，在编排器的主请求视图内合并一句简明进展规则，复用实际请求预算估算和溢出重试。规则引导模型遵循已确认的事实，避免重复工具调用，并沿用现有阶段性正文事件。摘要与标题独立走各自的提示组装，IM、计划任务和委派继续使用各自的执行路径。
