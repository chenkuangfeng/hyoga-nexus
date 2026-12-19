# 跨平台执行与工作区布局

## Windows 控制台宿主

配置注册在 Windows 使用 `msvcrt` 字节范围锁，在 POSIX 保留 `fcntl` 锁；并发写入继续以全局修订号拒绝过期提交。注册 JSON 以 UTF-8 读写，临时文件在 flush/fsync 并关闭后才进行原子替换，失败清理临时文件。该兼容性适用于控制台配置保存，不声明 Windows 原生隔离执行能力。

## local 跨平台执行

local 以 Worker 账号直接运行，可以用于生产；Docker 内 Worker 的 local 即在该容器内执行。Linux 使用 /bin/sh，Windows 使用 cmd.exe；Python 技能直接 argv 调用 Worker Python 或技能 venv，避免 shell 参数转义。继承 PATH 和平台必需变量，其他环境变量显式转发。local 不声明网络/CPU/内存/PID 隔离，对应配置字段不适用。超时、取消、有界输出、用户数据锁和文件工具配额保留。Windows 锁使用 msvcrt，文件读写采用路径校验与原子替换，不声明 Linux 描述符竞态防护。后台任务仅 POSIX local 支持。详见 README 的配置和部署边界。

## 公共工作区默认位置与目录布局

`workspace_root` 是所有执行后端共用的数据根，新部署默认 `data/workspaces`。默认 DTO、配置加载与修订检测统一调用 `default_workspace_root()`：显式路径优先；未配置且已有 `data/sandbox` 目录时沿用旧目录，否则采用新默认。即使两个目录并存，也不会自动放弃旧数据。选择过程不创建或移动目录；内部注册、验收、技能缓存与产物均跟随所选根。路径相对于进程工作目录解析。

根目录按 `runtime/`（`skill_envs/`、`staging/`、`locks/`、`policies/`、`profiles.json`、`quota_projects.json`、`acceptance[-<档位>].json`）、`artifacts/` 与 `tenants/<tenant>/agents/<agent>/users/<user>/{home,data,skills,sessions/<session>/{workspace,outputs}}` 三层顶层目录组织。空间、智能体、用户使用数据库持久化的稳定纯名称 `workspace_dir_name`（重名自动追加 `-2`/`-3`），会话使用 `<title>-<session_id>`（无有效标题时回退为 `session-<session_id>`），改名均不移动目录；容器名与锁标识仍基于 UUID 哈希生成。`skills/` 以只读挂载为 `/skills`，其下的 `skills/drafts/` 独立以读写挂载为 `/drafts`（并注入 `NEXUS_SKILL_DRAFTS_DIR`）供技能草稿直接编写与脚本调试。`HostFileStore`、`SandboxManager` 与各后端均按需懒创建目录，Run 结束后调用 `cleanup_empty()` 自动回收空会话目录与空的 `sessions/` 目录（保留持久 `skills/drafts/`）。
