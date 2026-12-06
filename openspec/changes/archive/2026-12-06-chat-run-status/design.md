# 设计

沿用 WeKnora 的工具链尾部状态节点（`frontend/src/views/chat/components/AgentStreamDisplay.vue`），参考 Hermes 的 `agent/display.py` 为状态添加图标和累计用时。浏览器以发送时间或服务端 Run 创建时间计算等待用时。历史总用时和工具耗时使用现有 Run 生命周期与工具调用事件时间戳，缺少配对事件时省略。

新的 `tool.started` 事件追加模型工具调用 ID，前端用它关联轨迹行，并通过 invocation ID 配对起止事件。早期事件缺少调用 ID 时，工具详情省略耗时。
