# 沙箱隔离与产物

公共工作区与执行后端解耦：新部署默认根目录为 `data/workspaces`；显式 `workspace_root` 优先，未配置且已有旧 `data/sandbox` 目录时沿用旧目录，不自动迁移数据。

管理端按 WeKnora 配置界面提供五类档位的增删改查，覆盖配置保存于共享控制卷，API 与 worker 依修订自动加载。全局启用仍由部署控制，共享配置由企业 owner/admin 及平台管理员维护，详见 [沙箱配置注册](remote.md#控制台配置注册)。

- **接缝**：`CommandExecutorPort`（命令执行）与 `FileStorePort`（文件读写与产物）。后端包括 `local`（Worker 当前环境直接执行）、`bwrap`、`docker`、`ssh`（可信部署）与 `managed`（HTTPS 托管接口）。local 在 Worker 当前 Linux、Windows 或 Docker 环境以服务账号直接执行，可用于生产，由部署 allow_local 与暂停/授权控制，不要求 bubblewrap 或隔离报告。SSH 节点共用文件卷；HTTPS 网关与 worker 共用会话目录，云实例通过有界文件 API 同步当前会话，隔离由执行节点提供。
- **用户数据与技能缓存**：工作区按 `runtime/`（技能环境、暂存区、跨进程锁、档位策略/注册/配额表、验收副本）、`artifacts/`（交付物归档）与 `tenants/<tenant>/agents/<agent>/users/<user>/` 三大顶层目录组织；空间、智能体、用户在数据库持久化稳定纯名称 `workspace_dir_name`（重名追加 `-2`/`-3`），会话持久化为 `<title>-<session_id>`（无有效标题时回退为 `session-<session_id>`），改名均不移动已有目录。技能正文、脚本、版本和授权仍由数据库作为事实源，私有技能与草稿按 `(tenant_id, agent_id, owner_user_id, name)` 严格隔离到所属智能体；Worker 通过轻量的 `SkillWorkspace`（独立于通用终端工具组与 `[sandbox].enabled`）读写 `tenants/<tenant>/agents/<agent>/users/<user>/skills/` 下的草稿镜像与只读哈希投射目录（`save_skill` 保存为 `ready` 版本时即自动投射并刷新会话技能索引；`load_skill` 只返回正文、可读资源清单与版本根标识，不在加载时投射技能目录，运行脚本时再按版本投射），而运行技能脚本与构建依赖仅依赖智能体选定的执行环境档位（`local`、`docker`、`bwrap`、`ssh` 或 `managed`）；持久数据位于同根 `data/`（临时文件在 `data/tmp/`），子进程 `HOME` 指向同根 `home/`，会话工作区与交付物在 `sessions/<session>/{workspace,outputs}` 并采用懒创建，Run 结束后自动回收空会话目录。多 Worker 部署需把 `workspace_root` 挂载为共享持久卷。私有技能草稿的 workspace 镜像可重建，显式保存仍经数据库扫描、版本及审批流程。
- **租约**：执行方持有租约，到期或任务结束后回收；超时与取消释放租约。
- **虚拟路径**：模型看到 `/workspace`（会话工作区）、`/outputs`（交付物）与 `/drafts`（当前用户在该智能体下的技能草稿区 `skills/drafts/`）等虚拟路径，宿主路径由后端映射，不泄露宿主结构；编写或修改技能草稿一律在 `/drafts/<name>/` 中进行，修改已有技能从已保存技能复制进入 `/drafts/<name>/`，`manage_skill`/`save_skill` 自动同步草稿改动并走扫描与审批流程。
- **文件写入**：临时文件加原子替换；不对并发写入做仲裁。
- **产物**：Run 结束时（不论成功、失败或取消）worker 把 `/outputs` 下的普通文件复制到 `<[sandbox].workspace_root>/artifacts/<tenant>/<artifact>` 并写入 `artifacts` 表（关联会话、Run 与发起人，记 `sha256`、大小、类型）；符号链接跳过，同会话同路径内容未变不重复登记，单文件 50 MB、每 Run 50 个且 200 MB、每空间 2 GB，超出的跳过并写入 `artifacts.registered` 事件的 `skipped`。接口 `/api/v1/tenants/{id}/artifacts`（列表、详情、下载、删除）：会话所有者看自己会话的，空间 owner / admin 看全空间的，其他人一律不存在；下载以附件、`application/octet-stream` 与 `nosniff` 返回并写审计，登记、下载、删除均有审计。列表支持 `q`（名称）、`extensions`、`latest`（每个文件只取最新版本并带 `version_count`）、`session_id`、`run_id` 并返回 `total`；`DELETE ?all_versions=true` 连同同会话同路径的所有版本一起删。前端 `/platform/artifacts` 复用 WeKnora 的产物库页面，经 `nexusArtifactAdapter` 适配：按产物 id 下载与预览，删除即删全部版本。聊天页在打开会话和每次 Run 结束后读取该会话的产物，按 `run_id` 在对应回复下显示「本次生成的文件」卡片（可预览的类型在抽屉里预览，其余仅下载，超过 4 个折叠）。API 与 worker 需共享该目录（单机或共享卷部署）。
- **档位验收**：真实 Docker 验收通过前对应档位不可用。企业管理端可查看档位验收，企业 owner/admin 与平台管理员可暂停档位及调整超时。SSH 与 HTTPS 网关支持前台任务，供应商实例使用独立文件根和有界输出采集，网关持久记录实例并恢复回收。企业 owner/admin 与平台管理员可配置加密供应商凭据、绑定连接策略并重试回收。bwrap 可选 cgroup v2 限额，Docker/bwrap 可选 XFS 项目配额。远程后台作业和跨 Run 结果回投未实现；产物登记、下载接口与产物库页面已实现（页面未在浏览器验证）。
- **门禁**：只有通过隔离验收的后端才能注册任意代码、shell、文件写入工具。验收项：CPU、内存、时间、输出大小限制；网络隔离；用户隔离；清理；崩溃后残留检查。local 为直接执行例外，只要求部署允许，不声明文件系统、网络与资源隔离；Windows 支持前台命令和技能。未通过时工具不出现在工具列表中，而不是返回错误。
- **部署环境**：远程档位需要已配置的 Linux 执行节点和共享工作区，具体入口见 [沙箱使用说明](../../README.md)。
- **执行类工具约束**：工具可按参数声明能否并行（deepseek `isConcurrencySafe`）；同一路径的写入串行化（WeKnora `file_mutation_queue.go`）；shell 类工具必须经过参数守卫。

## 参考实现

DeerFlow `sandbox/`（lease 租约、虚拟路径、原子写入、文件锁）；Hermes `tools/environments/`（多后端）；DeepSeek Harness（接缝）；FastGPT `agent-sandbox`（容器镜像，仅参考）；Octop `infra/backend/`（工作区后端可插拔：本地、Docker、PostgreSQL、对象存储，与控制面数据库分离）；octop-harness（`backends/docker_sandbox.py`、`backends/bwrap_shell.py` 目录隔离、`backends/local_shell.py` 虚拟路径转换、`backends/composite.py`、`backends/probe.py` 写读删连通探测、`security/ssrf.py` 出站请求 SSRF 防护）；octop-browser（`cdp/` 纯 asyncio CDP 客户端与进程管理、`dom/builder.py` 面向模型的分层 DOM、`profile.py` 会话持久化、`idle.py` 空闲回收、`mcp_server.py` 以 MCP 暴露浏览器操作）。

DeerFlow（`sandbox/`）；Hermes Agent（`tools/environments/`）；DeepSeek Harness（接缝设计）；FastGPT（`agent-sandbox`，仅参考）；Octop（`infra/backend/` 可插拔工作区后端：本地、Docker、PostgreSQL、对象存储，`resolver.py` 组合路由，与控制面数据库分离）；octop-harness（`backends/docker_sandbox.py`、`backends/bwrap_shell.py` 目录隔离、`backends/local_shell.py` 虚拟路径转换、`backends/composite.py`、`backends/probe.py` 写读删连通探测、`security/ssrf.py` 出站请求 SSRF 防护）；octop-browser（`cdp/` 纯 asyncio CDP 客户端与进程管理、`dom/builder.py` 面向模型的分层 DOM、`profile.py` 会话持久化、`idle.py` 空闲回收、`mcp_server.py` 以 MCP 暴露浏览器操作）。
