# Codex 工作区布局与技能物料化

待确认。对应[工作区布局规格](../../specs/workspace-agent-layout/spec.md)与 [Codex 适配器规格](../../specs/codex-runtime-adapter/spec.md)。

## 背景

Codex 接入后，工作区出现两套根目录：业务树在 `tenants/<tenant>/agents/<agent>/users/<user>/`，Codex 用户级状态在隐藏的 `.codex_homes/<tenant_uuid>/users/<principal_uuid>/`。两者命名规则不同，Codex 目录不在布局规格和回收路径内。平台技能同时存在 Sandbox 投影、Codex 临时挂载和 `toolbox` 数据库读取三条路径。

## 目标

- 保留 `tenants/<tenant>/agents/<agent>/users/<user>/` 业务树和按智能体的私有技能、HOME、data 与会话目录；智能体仍是文件隔离维度。
- 新增用户级 `tenants/<tenant>/users/<user>/codex/`，把 `.codex_homes` 迁入并按持久化显示名命名；线程仍按 `(tenant, user)` 共享。
- Native 与 Codex 共用 `skills/<name>@<hash12>/` 内容投影与投影实现；Codex 原生终端从该目录构建按 Run 过滤的视图，保持现有脚本可见性规则，不再从数据库重复发布。
- 提供统一路径模块和删除逻辑，附可 dry-run 的迁移命令与旧路径回退。

## 非目标

- 不把 `sessions/`、`skills/`、`home/`、`data/` 扁平到用户级，不改变私有技能按 `(tenant, agent, owner)` 隔离的契约。
- 不调整 `artifacts/` 归档结构。
- 不改变 CLI 版本门槛与能力声明机制；部署配置分组见 [codex-runtime-modes](../2026-12-19-codex-runtime-modes/design.md)。

## 影响

- 升级需运行一次迁移；未迁移时 Worker 回退旧路径并记录告警。
- 成员移除、会话删除与 Agent 归档的目录回收同步更新；旧 `.codex_homes` 在迁移期由删除逻辑一并覆盖。
- 文档、示例、Worker/Sandbox/Platform 路径测试同步更新。

## 验收

- 新装部署只产生一棵业务树与一个用户级 Codex 目录，目录名与数据库中持久化的 `workspace_dir_name` 一致。
- Native 与 Codex 原生终端看到相同的 `/skills` 投影；切换运行时不需要重复落盘。
- 迁移命令可 dry-run、幂等，回滚保留旧目录直到验收完成。
- 成员移除删除新、旧 Codex 目录；会话删除只删除绑定线程的 rollout。
