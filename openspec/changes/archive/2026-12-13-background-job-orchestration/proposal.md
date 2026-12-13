# 统一后台作业编排

当前后台处理分散在 Run Outbox、`knowledge_jobs`、`knowledge_graph_builds`、记忆任务表、技能安装状态、
渠道投递表和多个进程内 tick 中。各 tick 只在“本轮没有 Run”时运行，持续对话会饿死知识库、记忆和投递；
知识库索引、Wiki、FAQ 与 GraphRAG 又各自扫描或租约，无法统一查看、限流、停止和恢复。

本次把 Run 之外的后台工作统一到 `background_jobs`：状态、并发 lane、幂等键、租约心跳、重试、取消请求和监控
都以这张表为准。Run 继续使用 `outbox_records`，因为它的准入、会话串行、事件和取消语义与普通后台作业不同。
现有领域表继续保存业务结果和可恢复阶段，不把知识文档、图谱构建或记忆草稿塞进 Job payload。

## 范围

- 新增 `background_jobs` 表、迁移、通用入队/领取/完成/重试/取消服务。
- worker 增加 `run`、`background`、`all` 角色；Run lane 与后台调度器并发运行，不再以“没有 Run”为前提。
- 按 lane 配置并发：`knowledge`、`wiki`、`graph`、`memory`、`maintenance`、`delivery`、`automation`。
- 知识库索引完成后触发增强、Wiki 合成；整批索引结束后再触发一次 GraphRAG；Wiki/FAQ 写入后进入索引作业。
- 把现有非 Run tick 接入统一作业：知识库、技能安装、记忆、会话删除、用量补记、自动化与渠道投递、
  企业微信同步、定时任务触发和周期维护。常驻渠道轮询仍由 supervisor 持有租约，不进入短作业表。
- 管理后台增加 Job 监控页与 API，支持按状态/类型/lane 查询历史与运行中作业，查看详情并停止待执行或运行中作业。

## 非目标

- 不合并 Run Outbox，不改变 Run 的准入、执行、事件和取消契约。
- 不删除现有领域状态表；它们仍是业务事实和断点恢复依据。
- 不把渠道长连接轮询、Sandbox 进程 supervison 改成一次性 Job。
- 不承诺强制中断正在执行的模型或外部 HTTP 调用；取消在安全等待点生效，超时后由租约恢复继续保持取消请求。
