# 沙箱档位

## Requirements

### Requirement: 命名档位与执行授权

部署 SHALL 提供 local、bwrap、Docker、SSH 和 HTTPS 托管执行档位。智能体通过档位名称选择执行环境。全局启用、档位状态、验收和工具授权 SHALL 共同决定执行工具是否可用。local SHALL 在部署允许时于 Worker 当前 Linux、Windows 或容器环境直接执行，可用于生产，不要求 bubblewrap、开发认证或隔离报告。SSH SHALL 仅在部署显式授权可信执行且通过对应验收时启用。

#### Scenario: 远程档位通过验收

- **WHEN** 启用的 SSH 或 HTTPS 托管档位通过验收且智能体选择了该档位
- **THEN** 命令在经过身份验证的远端执行，文件工具和产物登记使用同一个租户和会话工作区

#### Scenario: 档位暂停

- **WHEN** 企业 owner/admin 暂停档位
- **THEN** 新 Run 不获得依赖此档位的执行工具

### Requirement: 企业管理端展示配置和验收

企业管理端 SHALL 按后端和名称筛选已配置档位。企业管理员 SHALL 能查看运行策略、可用性与最近的验收项目。企业 owner/admin SHALL 能调整超时和暂停状态。返回的详情 SHALL 排除连接凭据。

#### Scenario: 企业空间管理员打开配置

- **WHEN** 当前空间的 owner 或 admin 打开已配置档位
- **THEN** 系统展示后端能力与最近报告，企业 owner/admin 与平台管理员可以保存策略

### Requirement: 供应商执行的文件与输出有界

供应商实例 SHALL 仅接收当前会话文件和只读技能，通过供应商文件 API 传输，不挂载完整平台卷。快照 SHALL 校验普通文件/目录、路径、条目数、单文件和总字节数。命令输出 SHALL 在实例内采集期间限制缓冲。快照发布失败 SHALL 回滚，中断发布 SHALL 在恢复时回滚到已提交版本。

#### Scenario: 命令超时
- **WHEN** 托管命令超过墙钟时限
- **THEN** 系统结束命令进程组，返回截断标志并同步已经生成的普通文件

### Requirement: 持久回收与验收绑定

网关 SHALL 持久保存请求身份和实例生命周期。重复请求 SHALL 不重放命令。创建结果未知时 SHALL 按请求元数据发现实例，清理失败 SHALL 保留并重试。managed 档位 SHALL 先验证连接，验收绑定节点、模板版本、资源及适配器代码摘要。摘要变化后 SHALL 拒绝旧绑定执行。

#### Scenario: 实例遗留
- **WHEN** 网关重启时发现未结束请求
- **THEN** 系统恢复实例回收，企业 owner/admin 与平台管理员可以查看状态并重试回收

### Requirement: 供应商配置与主机资源

企业 owner/admin SHALL 能编辑托管网关的供应商模板和密钥，密钥加密保存，接口只返回存在标志。存在未回收实例时 SHALL 拒绝更换供应商。Linux bwrap SHALL 可接入已委派的 cgroup v2 CPU/内存/PID 限额，Docker/bwrap SHALL 可接入 XFS 字节和 inode 项目硬配额。已配置控制器不可用时 SHALL 拒绝执行。

#### Scenario: 管理员更换模板
- **WHEN** 全部实例已回收且企业 owner/admin 保存新供应商配置
- **THEN** 密钥加密保存，已有连接摘要失效，后续执行需要重新验证连接和隔离验收

### Requirement: 可视化沙箱引擎配置

平台 MUST 提供按 WeKnora 布局组织的类型筛选、搜索卡片与分区编辑器，支持企业 owner/admin 与平台管理员新增、编辑、删除五类共享档位。普通成员与非成员 MUST 拒绝访问。写入 MUST 校验配置修订与部署参数，默认档位及被智能体引用的档位 MUST 禁止删除。凭据 MUST 使用节点文件引用或现有网关加密配置流程。

#### Scenario: 保存并加载配置
- **WHEN** 企业 owner/admin 保存合法配置
- **THEN** 配置持久化至共享注册文件，API 与 worker 自动读取，新调用使用更新参数，运行参数变化使旧连接证明和验收失效，展示信息变化保持运行版本。

#### Scenario: 过期提交与引用保护
- **WHEN** 管理员提交旧修订或删除被引用的档位
- **THEN** 系统拒绝操作并保留现有配置。

#### Scenario: 部署默认档位引用控制台配置
- **WHEN** 部署的默认档位标识指向控制台创建的档位
- **THEN** 系统合并共享注册后解析默认档位，引用缺失时拒绝加载而不切换执行环境。

### Requirement: 缺省本地引擎

没有显式沙箱配置时，系统 SHALL 启用沙箱和本地执行许可，预置 docker/local 并默认选择 docker。显式关闭、档位覆盖和删除标记 SHALL 优先，Docker SHALL 继续要求验收，Local SHALL 仅要求部署许可并直接使用 Worker 环境，智能体工具组 SHALL 继续按原有授权开启。

#### Scenario: 首次部署
- **WHEN** 部署尚未配置沙箱
- **THEN** 企业管理员看到 Docker 与 Local 配置，Docker 等待验收，Local 在开发认证下可用

### Requirement: 保存反馈可见

沙箱配置编辑器 SHALL 在固定底部展示未满足的保存条件和请求失败原因，区分权限、修订冲突、参数校验及服务故障；失败 SHALL 保留草稿。

#### Scenario: 保存失败后重试
- **WHEN** 用户提交失败
- **THEN** 错误在保存按钮附近可见，已输入参数保留，修正后可再次提交

### Requirement: Windows 注册保存兼容

沙箱配置注册 SHALL 在 Windows 使用原生跨进程锁，无须 fcntl，并在临时文件关闭后原子替换。JSON SHALL 以 UTF-8 读取，写入异常 SHALL 释放锁并清理临时文件，修订冲突保护 SHALL 保持。

#### Scenario: Windows API 保存
- **WHEN** Windows 宿主的管理员保存合法配置
- **THEN** 配置可持久化并重新读取，不因 POSIX 文件锁依赖失败

### Requirement: local 平台能力

local SHALL 使用 Worker 当前账号、网络和文件系统权限，Linux/容器调用 /bin/sh，Windows 调用 cmd.exe。技能参数 SHALL 直接通过 argv 传递，Python SHALL 使用 Worker 解释器或对应技能 venv。local SHALL 保留超时、取消、有界输出和文件工具路径/配额检查，不声明网络、CPU、内存、PID 隔离。local SHALL 拒绝隔离专属配置字段。Windows 后台任务 SHALL 明确返回不支持，不复用 POSIX setsid 协议。

#### Scenario: Windows 前台技能
- **WHEN** 已获授权的技能包含空格、引号和 shell 特殊字符参数
- **THEN** Windows local 将参数原样传给解释器，且不依赖 /bin/sh 或 bubblewrap

### Requirement: 公共工作区根目录命名

新部署未配置 workspace_root 时 SHALL 使用 data/workspaces，所有执行后端共享同一根目录规则。显式配置 SHALL 优先；未配置且旧 data/sandbox 目录存在时 SHALL 沿用原目录，不自动移动、复制或切换数据。默认对象、配置加载与修订检测 SHALL 一致。

#### Scenario: 已有旧目录
- **WHEN** 未配置工作区且 data/sandbox 已存在
- **THEN** API 和 Worker 继续使用原数据及注册文件，即使新目录同时存在
