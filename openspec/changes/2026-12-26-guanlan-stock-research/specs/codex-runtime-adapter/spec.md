## MODIFIED Requirements

### Requirement: Nexus MCP 平台工具
两种提示词模式 MUST 至多注册一个 Run 级 `nexus` 服务，默认仅暴露 `toolbox`（`search`、`load`、`call`，按授权裁剪动作）；仅当存在要求平台沙箱的已绑定技能时额外暴露独立的受控工具 `run_skill`。当工作进程组合根注入已授权的只读领域工具（`source="domain"` 且 `read_only=True`）且智能体对应领域工具组开启并可用时，`toolbox` SHALL 将其纳入同一动态发现与受控调用面，平台通用包不反向导入具体领域包。第三方服务和原生工具独立管理。

#### Scenario: 发现范围与参数声明
- **WHEN** Codex 请求 `tools/list` 或调用 `toolbox(action="search")`
- **THEN** `toolbox` 的描述动态列出本 Run 授权业务工具（含组合根注入且当前门控开启的只读领域工具）的紧凑参数签名与用途，Schema 标注每个动作允许的字段；`search` 按主体返回过滤后的完整参数 Schema 与技能摘要，无扩展时不注册，不暴露未授权元数据

#### Scenario: 业务工具分派与参数纠偏
- **WHEN** Codex 通过 `toolbox(action="call")` 请求平台操作或已授权只读领域工具
- **THEN** 逐次复核参数、身份、资源、风险、审批和幂等，拒绝只读写入、未知动作、任意执行与脚本转发。已授权工具的参数格式错误返回脱敏字段级提示；越权或未知动作返回 `tool_not_allowed` 并记录审计，未知写入结果不得自动重试
