# Hyoga Nexus 架构

本文件包含两部分：**1. 总体设计**与 **2. 模块设计**。实施顺序、状态与验收见 [roadmap.md](roadmap.md)。

---

## 1. 总体设计

### 1.1 架构原则

- **平台与运行时分离**：平台掌握身份、空间、授权、审批、事件与审计；Native、Codex、Claude Code 只是执行器，共用同一套契约。
- **授权在执行时复核**：每次工具调用、检索和资源读取都重新查询数据库，不信任快照、模型参数或技能声明。
- **事件先持久化再推送**：所有 Runtime 输出统一为 `RunEvent`；只有明确的 `completed` 才是成功。
- **参考项目借鉴设计，按职责拆分实现**：每个模块的借鉴来源与取舍见第 2 节；不嵌入整个第三方项目，不保留参考项目的超大单文件结构。
- **不确定即显式失败**：结果未知的执行标记为 `unknown` 并阻塞会话，直到显式解除，不自动重放有副作用的工具；未验证的能力标记 `unverified`，不对外宣称可用。

### 1.2 总体结构

```text
Web / IM / API → 身份与授权 → Session / Run → Outbox → Worker
  Worker → Native / Codex / Claude Code（规划） → RunEvent → 数据库 → SSE
  Native → ToolGateway → 工具、技能、知识库、记忆、领域工具
  外部适配器 → 受控工作区 / 经授权的平台 MCP 服务
```

**进程与存储**：默认（`[deployment].mode = "split"`）API 与 worker 是两个进程；`embedded` 模式下 worker 线程运行在 API 进程内，事件通道用进程内 memory，不需要 Redis，适合本地与小规模部署（见[实时事件通道](../packages/platform/docs/design/events.md)）。多租户部署使用 PostgreSQL 作为事实源，Outbox 派发。单机部署使用单个 SQLite 文件作为事实源，两个进程共用该文件；普通读取不开启数据库事务、不抢写锁，显式写事务和首次写语句使用 `BEGIN IMMEDIATE`，派发使用同一套账本规则（见 2.12）。两种部署的执行模型相同（见 2.2）。

**Run 与后台作业**：Run 继续使用 `outbox_records`，保留会话串行、准入、事件和崩溃恢复语义；Run 之外的持久工作统一写入 `background_jobs`，按 `knowledge`、`wiki`、`graph`、`memory`、`maintenance`、`delivery`、`automation` lane 独立并发。worker 可用 `--role run|background|all` 拆分角色，后台调度不再等待 Run 清空；领域表继续保存业务结果和断点，Job 负责租约、去重、重试、取消与监控。知识库完成整批向量索引后触发增强、Wiki 和一次 GraphRAG 构建；文档新增、删除或内容修改先取消运行中的旧图谱构建，删除和分段修改立即重建，上传与重解析在索引完成后立即重建。同一 worker 进程内，交互 Run、GraphRAG 对话与知识库 Embedding 共享模型 Profile 的限流冷却和自适应并发状态。租户 owner/admin 可在管理端系统分组查看和停止 Job。

### 1.3 包职责与依赖规则

| 包 | 职责 | 边界 |
|---|---|---|
| `core` | 标识、端口、DTO、事件、错误码、运行时契约 | 不依赖其他本地包或厂商 SDK |
| `context` | 多 Runtime 共享历史、预算、摘要与恢复 | [上下文契约](../packages/context/docs/design.md) |
| `platform` | 身份、空间、智能体版本、资源绑定、会话、运行、队列、凭据引用、授权、审计 | 编排公共服务；不导入 `guanlan` |
| `runtimes` | Native 引擎与外部适配器 | 厂商 SDK 类型不出适配器边界 |
| `tools` | 工具定义、注册、授权网关、通用内置工具 | 领域工具属于领域包 |
| `skills` | 技能发现、解析、版本、依赖、来源检疫 | 技能只描述流程，不授予权限 |
| `mcp` | MCP 客户端、服务端、按工具暴露 | 不默认开放整个服务 |
| `memory` | 记忆规则：草稿审核、版本、归档、有界索引；经存储端口访问数据 | 只依赖 core，不导入数据库或平台包；写入带来源与作用域 |
| `knowledge` | 文档、解析、分块、索引、检索、引用 | 全 Python；不与记忆或结构化行情数据混用 |
| `sandbox` | 执行后端接缝、工作区、租约、产物 | `local` 在 Worker 当前环境直接执行，可用于生产；隔离由独立后端或部署提供 |
| `connectors` | 渠道消息标准化与投递 | 不复制智能体循环 |
| `guanlan` | 股票数据、研究、回测、领域工具 | 通过公共协议注册工具和技能 |

`apps/` 是组合根：`api` 装配 HTTP，`worker` 装配后台任务与 Runtime，`web` 提供交互。领域扩展由入口显式注册。

## 2. 模块设计

代码位于 `packages/<包>/src/` 与 `apps/`。技能内容在根 `skills/`，配置在 `configs/`，迁移在 `migrations/`。软件测试见 `tests/`，质量评估见 `evals/`，金融回测归观澜。

按任务进入下表专题，参考源码见对应专题的「参考实现」。实施状态与验收以[路线图](roadmap.md)为准。

| 编号 | 设计与参考实现 | 模块入口 |
|---|---|---|
| 2.1 | [运行时契约](../packages/core/docs/design/runtime.md) | [`core`](../packages/core/docs/design.md) |
| 2.2 | [Native 执行与恢复](../packages/runtimes/docs/design/execution.md) | [`runtimes`](../packages/runtimes/docs/design.md) |
| 2.3 | [Codex 协议与权限](../packages/runtimes/docs/design/external.md) | [`runtimes`](../packages/runtimes/docs/design.md) |
| 2.4 | [Claude Code（规划）](../packages/runtimes/docs/design/claude.md) | [`runtimes`](../packages/runtimes/docs/design.md) |
| 2.5 | [工具与授权网关](../packages/tools/docs/design/gateway.md) | [`tools`](../packages/tools/docs/design.md) |
| 2.6 | [技能发布与执行](../packages/skills/docs/design.md) | [`skills`](../packages/skills/docs/design.md) |
| 2.7 | [MCP 客户端与服务端](../packages/mcp/docs/design/protocol.md) | [`mcp`](../packages/mcp/docs/design.md) |
| 2.8 | [记忆层级与生命周期](../packages/memory/docs/design/lifecycle.md) | [`memory`](../packages/memory/docs/design.md) |
| 2.9 | [沙箱隔离与产物](../packages/sandbox/docs/design/isolation.md) | [`sandbox`](../packages/sandbox/docs/design.md) |
| 2.10 | [索引、检索与证据](../packages/knowledge/docs/design/retrieval.md) | [`knowledge`](../packages/knowledge/docs/design.md) |
| 2.11 | [权限、授权与审批](../packages/platform/docs/design/authorization.md) | [`platform`](../packages/platform/docs/design.md) |
| 2.12 | [会话、事件与持久化](../packages/platform/docs/design/persistence.md) | [`platform`](../packages/platform/docs/design.md) |
| 2.13 | [模型协议、网络与凭据](../packages/platform/docs/design/credentials.md) | [`platform`](../packages/platform/docs/design.md) |
| 2.14 | [渠道接入与投递](../packages/connectors/docs/design/delivery.md) | [`connectors`](../packages/connectors/docs/design.md) |
| 2.15 | [Web 工作台](../apps/web/docs/design.md) | [`web`](../apps/web/docs/design.md) |
| 2.16 | [观澜独立工作台（规划）](../openspec/changes/2026-12-26-guanlan-stock-research/design.md) | 根目录 `guanlan/`（待实施），[MCP 集成](../openspec/changes/2026-12-26-guanlan-stock-research/design/agent.md) |
