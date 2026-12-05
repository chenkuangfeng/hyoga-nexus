# 聊天上下文用量

### ADDED Requirements

#### Requirement: 上下文窗口事实
Runtime MUST 在 `model.started` 与 `model.completed` 事件中携带本次 Run 生效的 `max_context_tokens`，并将同一值写入该次模型请求轨迹快照的 `max_context_tokens`。窗口值 MUST 来自平台已解析的 `ExecutionBudget.max_context_tokens`，前端不得重复推导。

##### Scenario: 新 Run 的模型事件
- **当** Runtime 发起一次模型请求
- **那么** `model.started` 的 payload 包含大于零的 `max_context_tokens`
- **并且** 对应轨迹记录的 `request_snapshot.max_context_tokens` 与之相同

#### Requirement: 上下文用量展示
原生对话页 MUST 在输入栏底部控制区显示当前会话的上下文已用量与窗口总量对应的百分比；有数据时 MUST 同时显示百分比文本，不得只依赖颜色。

##### Scenario: 实时请求
- **当** 当前 Run 发出 `model.started` 且 payload 携带输入估算与窗口总量
- **那么** 输入栏显示「已用 / 总量」对应的百分比
- **并且** 明细说明该数值为发送前输入估算

##### Scenario: 重新打开已完成会话
- **当** 页面加载一个已完成会话且实时事件为空
- **那么** 使用该会话已持久化的模型请求轨迹恢复最近一次上下文用量
- **并且** 旧轨迹缺少窗口字段时不显示伪造的百分比

##### Scenario: 无数据
- **当** 处于欢迎态、尚无模型请求或记录缺少窗口字段
- **那么** 不渲染上下文用量指示器

#### Requirement: 用量口径
上下文「已用」MUST 使用请求输入估算（`input_estimate_tokens` / `request_input_estimate_tokens`）或供应商返回的输入用量说明；MUST NOT 使用 Run 累计 Token 计算占用比例。

#### Requirement: 可访问性
用量指示器 MUST 提供包含百分比与 Token 数值的可读标签，支持键盘聚焦打开明细；警告与危险状态 MUST 同时通过文字百分比和说明表达。
