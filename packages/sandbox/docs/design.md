# 沙箱设计

模型只看到两个虚拟根：`/workspace`（可读写）和 `/outputs`（交付物）。文件工具的宿主路径由后端映射；local 命令在当前环境直接执行，技能变量和命令输出可包含真实路径。

| 模块 | 职责 |
| --- | --- |
| `settings` | 读取 `[sandbox]`；非法值只报键名，不回显值 |
| `paths` | 虚拟路径解析：拒绝 `..`、NUL、其他根；按真实路径判断符号链接是否越界 |
| `files` | `HostFileStore`：宿主目录上的文件读、分页读、原子写、唯一匹配编辑、搜索、配额、产物收集（`output_files()` 给出 `/outputs` 下普通文件的宿主路径，供平台在 Run 结束时登记，符号链接不收） |
| `backends/docker` | 每个（租户，会话）一个容器；`docker exec` 执行；`timeout` 带进程组；取消时按命令标记杀进程组 |
| `backends/bwrap` | 每条命令一个 bubblewrap 隔离环境：宿主 `/usr` 等只读、仅 `/workspace` 与 `/outputs` 可写、独立 user/pid/ipc/uts/cgroup/net 命名空间；不依赖守护进程与镜像 |
| `backends/local` | Worker 当前 Linux、Windows 或 Docker 环境直接执行；部署允许后可用于生产，不依赖 bwrap 与隔离报告 |
| `backends/output` | 输出按头 70% 加尾 30% 保留 |
| `session` | `SandboxSession`：把文件存储与执行器合成工具使用的 `SandboxSessionPort`（契约在 `nexus_core.sandbox`） |
| `manager` | 租约：目录、容器名、空闲与孤儿回收 |
| `acceptance` | 隔离验收：按后端执行真实探测，报告按后端、镜像与限制的指纹失效 |

## 验收项

connectivity、user、network、time_limit、output_limit、memory_limit、process_limit、tenant_isolation、path_escape、environment、cancellation、cleanup_and_residue。无隔离的 `LocalExecutor` 不参与隔离验收，local 可用性仅检查部署许可与暂停/全局状态。

**bwrap 档位的验收差异**：没有长驻容器，且每条命令是独立的 PID 命名空间，所以 `process_limit`、`cancellation`、`cleanup_and_residue` 三项改为从宿主进程表按标记进程（`sleep <本次随机秒数>`）检查。`process_limit` 不再要求“被限制在 pids 以内”（bwrap 没有进程数限制，真正的限制需要 cgroup），而是验证 fork 出 `pids × 2` 个进程后，它们随 jail 一起结束；取消与后台进程同理。这是有意放宽的准入条件，进程数仍只靠命令超时和 jail 销毁兜底。

## 已知限制

- Linux 文件内容读取和写入通过目录描述符锚定路径，拒绝链接竞态与特殊文件。
- 验收报告按档位保存在平台数据库表 `sandbox_acceptance`（每档位一行，重新验收时覆盖），API 与各 worker 共读，所以分机部署也一致；有效条件是行的 `fingerprint`（后端、镜像、限制的哈希）等于当前配置。`nexus_sandbox` 只依赖存储端口 `ReportStore`，数据库实现在平台包（`nexus_platform/runs/sandbox_acceptance.py`）。每次验收仍在 `<workspace_root>/runtime/` 下写一份 `acceptance[-<档位>].json` 副本供运维查看；表里没有该档位的行时（升级前做过的验收）退回读这份文件，有行则以行为准。数据库读取失败按未验收处理。
- 配额以目录总大小估算，每次写入遍历一次工作区。

## 专题导航

- [沙箱隔离与产物](design/isolation.md)
- [执行档位、后台命令与技能输入](design/execution.md)
- [依赖环境构建（技能安装）](design/dependencies.md)
- [远程工作区与管理端](design/remote.md)
- [跨平台执行与工作区布局](design/local.md)
