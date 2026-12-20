# 跨平台执行与工作区布局

## Windows 控制台宿主

配置注册在 Windows 使用 `msvcrt` 字节范围锁，在 POSIX 保留 `fcntl` 锁；并发写入继续以全局修订号拒绝过期提交。注册 JSON 以 UTF-8 读写，临时文件在 flush/fsync 并关闭后才进行原子替换，失败清理临时文件。该兼容性适用于控制台配置保存，不声明 Windows 原生隔离执行能力。

## local 跨平台执行

local 以 Worker 账号直接运行，可以用于生产；Docker 内 Worker 的 local 即在该容器内执行。Linux 使用 /bin/sh，Windows 使用 cmd.exe；Python 技能直接 argv 调用 Worker Python 或技能 venv，避免 shell 参数转义。继承 PATH 和平台必需变量，其他环境变量显式转发。local 不声明网络/CPU/内存/PID 隔离，对应配置字段不适用。超时、取消、有界输出、用户数据锁和文件工具配额保留。Windows 锁使用 msvcrt，文件读写采用路径校验与原子替换，不声明 Linux 描述符竞态防护。后台任务仅 POSIX local 支持。详见 README 的配置和部署边界。

## 公共工作区默认位置与目录布局

所有后端默认使用 `data/workspaces`，显式 `[sandbox].workspace_root` 优先。API 与 Worker 必须使用相同的根目录。

用户根为 `tenants/<tenant>/users/<user>/`。`runtime/.codex/` 保存 CLI 状态。Native 与 Codex 共用 `workspace/`，支持 `project/` 和自定义目录。受管子目录包括 `home/`、`data/`、`skills/`、`tmp/` 和 `sessions/<session>/outputs/`。系统技能缓存在 `runtime/skills/`，空间技能缓存在 `tenants/<tenant>/skills/`，私有技能保存在所属用户的 `skills/`。平台执行端按授权创建 `runtime/skill_views/<execution_id>/` 临时视图，脚本数据与临时文件分别使用 `data/skills/<skill_id>/` 和 `data/tmp/<execution_id>/`。
