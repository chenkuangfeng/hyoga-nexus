# 执行档位、后台命令与技能输入

## 后台命令

`SandboxSession.exec_async` 把命令交给一个独立会话里的 shell（`setsid`），状态写在 `/workspace/.jobs/<id>/`：`out`（输出）、`rc`（退出码，124 表示超时）、`pid`、`started`、`cancelled`。读状态直接读宿主目录里的这些文件，不需要再进容器。shell 自己是进程组组长，里面的看门狗到点写 124 并杀整组，命令结束时 shell 写退出码后也杀整组，所以命令留下的后台进程不会比作业活得更久；`job_cancel` 对 `pid` 所在进程组发 SIGKILL。每个会话最多同时 4 个，Run 结束时 `close_jobs` 取消仍在跑的作业。

## 容器参数

非 root（服务进程为 root 时用 65534），`--cap-drop ALL`，`no-new-privileges`，只读根文件系统，`/tmp` 为 tmpfs，默认 `--network none`，`--cpus`、`--memory` 与同值 `--memory-swap`、`--pids-limit`，`--pull never`，只挂载本会话的两个目录，不传服务进程环境变量。

## bwrap 后端

`--unshare-all --cap-drop ALL --die-with-parent --new-session --remount-ro /`，环境只含显式 `--setenv` 的变量（启动 bwrap 时父进程环境已只剩 `PATH`；不用 `--clearenv`，bwrap 0.4.0 不认识它），网络仅在 `network = "bridge"` 时 `--share-net`；服务进程为 root 时以 65534 运行。资源限制用外层 shell 的 `ulimit`（`-v` 地址空间按 `memory_mb`、`-f` 单文件按配额、`-c 0`、`-n 1024`）。与 docker 后端的差异：默认没有进程数与 CPU 配额；配置 `cgroup_root` 后启用整棵命令树的 CPU、PID 和内存硬限额、`image`/`cpus`/`pids` 不生效、不支持后台命令（隔离环境随启动它的 shell 结束，`exec_async` 返回 `sandbox_background_unsupported`）、解释器与库就是宿主的。进程回收验收只验证命令结束后的清理。

## 档位

`[sandbox.profiles.<名字>]` 定义命名档位，类型为 `local`、`docker`、`bwrap`、`ssh`、`managed`；`default_profile` 在未声明档位时缺省为 `docker`；档位只能由运维在部署配置里定义，智能体设置 `sandbox_profile` 只能选名字，已发布的智能体版本固定其档位。每个档位解析为一个 `SandboxSettings`，后端、管理器和验收都按档位工作：每个档位有自己的 `SandboxManager`，docker 容器名在非 `default` 档位时带档位名，容器带 `nexus.sandbox.profile` 标签，空闲与孤儿回收只处理本档位；验收报告为 `acceptance.json`（旧的 `default` 档位）或 `acceptance-<档位>.json`，指纹含档位的类型、镜像与限制。`--sandbox-check` 默认检查全部隔离档位，`--profile` 只检查一个。

不适用于某类型的键直接报错（bwrap 的 `pids` 和 `cpus` 需要同时配置 `cgroup_root`），避免静默无效；`docker run` 的加固（非 root、只读根、`cap-drop ALL`、`no-new-privileges`）不可配置，也不支持透传任意 `docker run` 参数；`env_passthrough` 显式转发宿主变量，名字像凭据（含 `KEY`、`TOKEN`、`SECRET`、`PASSW`、`AUTH` 等）、沙箱自己设置的名字（`PATH`、`HOME`……）和 `NEXUS_` 前缀的名字被拒绝。`local` 档位由 `allow_local` 控制，不要求开发认证、Linux、bubblewrap 或隔离报告；全局关闭与暂停仍优先。旧的扁平键等同一个名为 `default` 的档位；没有任何沙箱配置时默认启用 `docker` 与 `local` 两个档位，总开关与 `allow_local` 缺省为 `true`；Docker 需隔离验收，Local 不需隔离验收。显式自定义档位不补入缺省档位。可用性原因码：`sandbox_disabled`、`sandbox_not_accepted`、`sandbox_local_not_allowed`、`sandbox_profile_unknown`。

`bwrap` 的 `network = "bridge"` 使用 `--share-net` 共享 Worker 网络；local 始终使用 Worker 当前网络，不提供 `network` 配置。出站边界由部署环境决定。

## 技能与标准输入

技能脚本由 `run_skill` 运行（见 `packages/skills`）。沙箱将授权技能按 `<技能>@<内容哈希前 12 位>` 写到用户 `skills/`（无用户上下文时放在会话目录）；Worker 从数据库读取版本，目录是可重建缓存且由隔离环境只读挂载为 `/skills`。用户持久数据目录 `workspace/data` 在文件工具与终端中可直接读写编辑，并在隔离环境中同时挂载为 `/data`（`$NEXUS_DATA_DIR`），允许技能和任务在 `data` 下按需组织自定义子目录；无运行标识时 `/data/tmp` 暴露为 `TMPDIR`（有运行标识时使用 `tmp/runs/<execution_id>`），`/outputs` 仍是当前 Run 交付目录。`local` 在 Worker 环境直接运行，目录按用户组织但不构成进程访问隔离；bwrap/Docker 通过挂载约束可见范围。所有环境变量由调用方设置，不采纳模型提供的宿主路径。技能的超时有单独上限：`run_skill` 用档位的 `skill_timeout_seconds`（默认 120）与 `skill_timeout_max_seconds`（600），不受 `exec_timeout_max_seconds` 限制。共享 workspace 卷上的同一用户执行按锁串行化。
