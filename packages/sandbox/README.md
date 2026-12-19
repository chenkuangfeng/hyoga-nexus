# nexus_sandbox

沙箱后端、租约与隔离验收，供 `sandbox` 工具组使用。见[沙箱规格](../../openspec/specs/sandbox-runtime/spec.md)。

## 使用

1. 缺省启用沙箱并预置 `docker` / `local`，默认选 Docker。可在 `configs/nexus.toml` 的 `[sandbox]` 覆盖（见 `configs/nexus.example.toml`）；显式 `enabled = false` 仍关闭，显式档位列表不自动补入默认项。
2. 确保镜像已在本机（沙箱从不自动拉取），且包含 `sh`、`timeout`、`python3`。
3. 运行 `uv run python -m nexus_worker --sandbox-check`，对隔离后端全部通过后写入验收报告（平台数据库的 `sandbox_acceptance` 表，并在 `workspace_root` 下留一份 JSON 副本；未配置数据库时只写文件）。 worker 启动时会对未通过验收的档位打警告（只读，不自动验收）。
4. 在智能体编辑器里打开「沙箱」工具组并勾选需要的工具。隔离后端要求验收；local 要求部署允许，所有后端均受智能体开关与授权控制。

`local` 在 Worker 当前环境以服务账号直接执行，可用于 Linux、Windows 和 Docker 容器部署，不依赖 Docker 守护进程或 bubblewrap，也不要求隔离验收或开发认证。全局启用、`allow_local = true`、档位暂停、智能体开关、授权和审批仍然有效；`bwrap` 保持为独立隔离档位。部署开关由运维提供，因为它决定整个 Worker 的宿主执行许可，不能由普通智能体修改。

Linux/Docker 命令使用 `/bin/sh`，Windows 使用 `cmd.exe /d /s /c`。local 继承 Worker 的 PATH 和 Windows 必要系统变量，其余变量按 `env_passthrough` 显式转发；Python 技能默认使用 Worker 的 Python，已构建依赖时使用技能 venv 的解释器。技能参数通过 argv 原样传入，支持带空格的路径。命令可用 `$NEXUS_WORKSPACE_DIR`、`$NEXUS_OUTPUT_DIR`（Windows 为 `%NEXUS_WORKSPACE_DIR%`、`%NEXUS_OUTPUT_DIR%`）定位目录；技能环境变量同样指向真实目录；文件工具继续使用 `/workspace` 和 `/outputs` 虚拟路径。local 不提供文件系统、网络、CPU、内存或 PID 隔离，这些边界由 Worker 部署环境控制；local 不接受这些隔离后端专属参数。从旧版 local 升级时，带依赖技能需在 local 档位重新安装（环境指纹现在包含 Worker Python 与平台）。原有 local 配置中的 `network`、`memory_mb`、`cgroup_root`、`cpus`、`pids` 需移除，若仍需要这些限制则改用 bwrap/Docker。

local 保留超时、取消和有界输出。Linux/Docker 支持原有后台作业；Windows 当前支持前台命令和技能，后台作业返回 `sandbox_background_unsupported`。Windows 文件工具采用路径检查和原子替换，不声明 Linux 目录描述符方式的链接竞态防护。真实 Windows 节点验证仍需在目标系统执行。

Native Run 按空间 → 智能体 → 用户在 `<workspace_root>/tenants/<tenant>/agents/<agent>/users/<user>/` 组织持久目录：`home/` 作为隔离的子进程 `HOME`，`skills/` 保存从数据库按内容哈希投射的只读技能版本与可重建草稿镜像，`data/` 是该用户在此智能体下共享的数据区（`data/tmp/` 为临时目录）。多 Worker 部署必须将 `workspace_root` 配置为 API/worker 共享的持久卷；技能数据库仍是事实源，工作区缓存不代表授权。

## 工作区根目录

local 与 Docker/bwrap 等后端共用 `[sandbox].workspace_root`，新部署默认 `data/workspaces`，相对于 API/Worker 启动目录解析。顶层收敛为 `runtime/`、`artifacts/` 与 `tenants/`；会话文件按需懒创建在 `<根>/tenants/<tenant>/agents/<agent>/users/<user>/sessions/<session>/{workspace,outputs}`，无文件写入的纯对话 Run 结束后会自动清理空会话目录。部署中建议显式填写所有进程可访问的绝对路径。

显式配置的路径保持不变；未配置且已有 `data/sandbox` 目录时继续使用旧目录（即使 `data/workspaces` 同时存在），保留会话数据、技能环境、控制注册与产物位置，不自动搬迁。已有部署切换根目录前，应由运维迁移数据并同步 API/Worker 配置；不要直接用新样例覆盖原路径。配置节点 `[sandbox]` 和控制文件名保持兼容，不影响 local 的直接执行语义。

## 模块

见 [设计](docs/design.md)。

远程节点、E2B 与 CubeSandbox 适配器、Linux 资源限额及控制台配置见[执行节点部署与验收](docs/deployment.md)。
