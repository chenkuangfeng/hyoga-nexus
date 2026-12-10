# Spec: Run Watchdog

## Requirements

### Requirement: Rule-based stall detection
Worker 内的监控协程按 `[watchdog].interval_seconds` 检查处于 `running` 的 Run（等待输入与等待审批的 Run 不检查），只用规则，不调用模型：
- `idle`：超过 `idle_seconds` 没有新的 `run_events`。
- `repeat`：连续 `repeat_threshold` 次 `tool.started` 的工具名与参数摘要（`signature`）相同。

#### Scenario: 命中规则
- **WHEN** 某个 `running` Run 命中 `idle` 或 `repeat`
- **THEN** 追加 `run.watchdog_alert` 事件（payload：`rule`、`observed`、`threshold`），同一规则在一次停滞期内只告警一次，规则恢复后再次停滞会重新告警。

#### Scenario: 不改变执行
- **WHEN** Watchdog 告警或检测失败
- **THEN** 不取消、不重试、不修改 Run 状态；检测异常只记日志。

### Requirement: Derived attention flag
Run 响应包含 `attention_required`，由事件派生：最新的 `run.watchdog_alert` 晚于所有非 Watchdog 事件与 `run.watchdog_ack` 时为 true。不新增持久化字段。

### Requirement: Acknowledge
`POST /tenants/{tenant_id}/runs/{run_id}/watchdog/acknowledge` 写入 `run.watchdog_ack`（202，返回 Run 视图）；终态 Run 上不写入确认。

### Requirement: Configuration
`[watchdog]` 配置在 worker 启动时读取并校验，无效值拒绝启动。

## Out of scope
- 模型判断"是否偏离目标"（需要时另行提案）。
- 回合数规则：由预算 `max_rounds` 约束。
- 自动取消、重试、改写提示词。

## Known limitation
Web 工作台的告警条组件已实现但未挂载（对话页按要求不显示），当前 Web 端没有确认入口。
