# Runtime 设计

Native 由 `RunOrchestrator` 驱动回合，外部适配器自行驱动执行，统一通过 `nexus_core.runtime.AgentRuntime` 与平台交互。应用入口注入安全网络客户端，Runtime 不依赖 platform。配置来自不可变 AgentVersion 快照，资源访问仍需执行时授权。共享历史与压缩接口见[上下文包](../../context/README.md)，真实环境验证见[路线图](../../../docs/roadmap.md)。

## 专题导航

- [Native 编排、进展与工具调用](design/native.md)
- [模型网络、失败、用量与限流](design/models.md)
- [请求装配、预算与提示缓存](design/request.md)
- [工具证据、自动压缩与轨迹](design/compaction.md)
- [摘要来源、交换规划与恢复](design/summary.md)
- [Codex 协议、上下文与模型轨迹](design/codex.md)
- [Native 执行与恢复](design/execution.md)
- [Codex 协议与权限](design/external.md)
- [Claude Code（规划）](design/claude.md)
