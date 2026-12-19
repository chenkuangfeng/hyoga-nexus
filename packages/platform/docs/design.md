# 平台设计

平台负责身份、资源授权、版本、会话、运行和审计。应用服务组织事务，持久化模型位于 `persistence/models/`。Run 冻结启动配置，每次使用资源时复核授权。秘密仅按引用解析。部署与验收见[路线图](../../../docs/roadmap.md)。

## 空间运行配置

空间维护七项默认值，智能体可覆盖其中五项。详见[版本、继承与快照](design/settings.md)。

## 专题导航

- [模型服务、版本和凭据](design/models.md)
- [租户、角色、组织与企业治理](design/identity.md)
- [智能体授权与个人技能](design/agents.md)
- [Native 状态与 Run 事务边界](design/runs.md)
- [数据库、事件通道与后台作业](design/jobs.md)
- [知识库共享、目录与沙箱产物](design/resources.md)
- [上下文来源、授权与预热](design/context.md)
- [实时事件通道与 SSE](design/events.md)
- [压缩恢复与工作检查点](design/recovery.md)
- [Codex 编排、审批与跨 Runtime 会话](design/codex.md)
- [权限、授权与审批](design/authorization.md)
- [会话、事件与持久化](design/persistence.md)
- [模型协议、网络与凭据](design/credentials.md)
- [事件通道基准](run-events-benchmark.md)
- [Run 故障恢复](run-recovery.md)
