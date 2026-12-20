## MODIFIED Requirements

### Requirement: 命名档位与执行授权

部署 SHALL 提供 local、bwrap、Docker、SSH 和 HTTPS 托管执行档位。智能体通过档位名称选择执行环境。全局启用、档位状态、验收和工具授权 SHALL 共同决定执行工具是否可用。local SHALL 在部署允许时于 Worker 当前 Linux、Windows 或容器环境直接执行，可用于生产，不要求 bubblewrap、开发认证或隔离报告。SSH SHALL 仅在部署显式授权可信执行且通过对应验收时启用。

#### Scenario: 远程档位通过验收

- **WHEN** 启用的 SSH 或 HTTPS 托管档位通过验收且智能体选择了该档位
- **THEN** 命令在经过身份验证的远端执行，文件工具和产物登记使用同一空间和用户的授权业务目录，产物单独按会话登记

#### Scenario: 档位暂停

- **WHEN** 企业 owner/admin 暂停档位
- **THEN** 新 Run 不获得依赖此档位的执行工具

### Requirement: 供应商执行的文件与输出有界

供应商实例 SHALL 仅接收本轮获授权的用户业务文件、当前会话输出及只读技能，通过供应商文件 API 传输，不挂载完整平台卷。快照 SHALL 校验普通文件/目录、路径、条目数、单文件和总字节数。命令输出 SHALL 在实例内采集期间限制缓冲。快照发布失败 SHALL 回滚，中断发布 SHALL 在恢复时回滚到已提交版本。

#### Scenario: 命令超时
- **WHEN** 托管命令超过墙钟时限
- **THEN** 系统结束命令进程组，返回截断标志并同步已经生成的普通文件

## ADDED Requirements

### Requirement: 共享业务目录写入与隔离
沙箱 MUST 按空间和用户串行化直接写入，校验配额与租约，限制模型命令仅访问获授权路径。

#### Scenario: 两个 Worker 和失租回写
- **WHEN** Native 与 Codex 在不同会话同时写入，旧远端任务失租后提交快照
- **THEN** 同时只有一个有效写者，过期提交、版本冲突与超额写入不覆盖已提交文件

#### Scenario: 非受控执行
- **WHEN** 命令可能越界读取用户根、其他会话、技能缓存或 CLI 状态
- **THEN** 拒绝该执行路径，不以 cwd 代替隔离，不退回未受控宿主命令

#### Scenario: 用户工作目录与受管子目录
- **WHEN** Native 或 Codex 从用户 workspace 启动并使用 workspace/home 作为 HOME
- **THEN** 按授权读写 project 和自定义目录。文件工具、命令和远程同步均禁止通过父目录替换篡改正式技能、敏感 HOME 配置或越权访问会话、草稿和技能数据
