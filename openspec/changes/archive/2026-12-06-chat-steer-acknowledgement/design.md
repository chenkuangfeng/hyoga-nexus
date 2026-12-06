# 实现设计

沿用 Octop `gateway/steer/coordinator.py` 的安全边界与 GenericAgent `agent_loop.py` 的逐轮工具交换。Native 把确认要求临时加入首次包含补充消息的模型请求。要求模型用用户语言简短复述关键补充，并在同一次响应中继续处理或给出结果。复用既有文本流和请求预算，历史保留模型实际输出。

工作台沿用 WeKnora `views/chat/index.vue` 的用户气泡与回答布局。提交成功后展示补充气泡，使用既有 Run 回答承载确认；会话、租户或 Run 已切换时忽略旧响应。
