# 远程工作区与管理端

SSH 和 HTTPS 档位复用文件工具、技能投射与产物登记。SSH 节点通过共享卷访问当前会话；HTTPS 网关与 worker 共用会话目录，供应商实例通过文件 API 同步当前会话的有界快照。Linux 文件与产物复制通过逐级目录句柄和不跟随链接的打开方式约束访问范围，文件内容从同一描述符读取。

- **SSH** 使用部署指定私钥和固定 known_hosts，调用远端 `nexus_sandbox.remote_runner`。远端使用已启用的断网 bwrap 档位。部署需显式设置 `trusted_ssh`，SSH 验收不声明远端 CPU、PID 和取消能力。
- **HTTPS** 按请求使用独立 Docker 容器或 E2B 兼容 VM。供应商模板执行前验证实际 CPU/内存分配，文件根独立，技能只读。供应商后台任务和技能依赖构建尚未提供。
- **持久生命周期** 网关私有目录保存请求 ID、实例 ID、状态、创建时间与策略摘要。命令和文件内容不进入日志。已登记请求不能重复执行，实例创建结果未知时按元数据发现并回收。回收任务抵御重复取消，失败记录保留到下一次重试。
- **文件传输** `transfer.py` 的归档只允许普通文件和目录，限制文件数、深度、单文件和总字节数。实例仅接收当前会话与技能，不接收宿主目录结构。快照完整校验后替换工作区，发布失败回滚。同步期间对同一会话的文件工具写入与其他同步串行。
- **输出采集** `provider_runner.py` 与本地执行器共用 `Sink`，在实例内读取时保留头尾。SDK 命令结果只包含控制输出，返回文件经带访问令牌请求头的文件 API 流式获取。
- **界面** 参考 WeKnora 的 `SandboxSettings.vue` 与 `SandboxConfigEditorDrawer.vue`。企业 owner/admin 查看档位和验收，并维护运行策略、供应商模板和加密凭据、验证连接及重试实例回收。
- **配置边界** 执行节点地址、SSH 主机身份、共享卷、cgroup 委派和 XFS 挂载由部署运维提供。供应商配置可在界面编辑，密钥加密保存在网关控制目录。网关凭据与加密主密钥不得挂入沙箱。
- **验收绑定** managed 档位先连接网关并保存节点/模板/代码/资源策略摘要，再在 worker 节点验收。执行时必须匹配当前摘要。Docker 网关将实际镜像 ID 纳入摘要；供应商使用模板 ID 和运维声明的不可变版本。修改模板构建时必须更新版本。

### 托管网关协议 v1

运维运行 `uv run uvicorn nexus_api.sandbox_gateway:app --workers 1` 并配置 HTTPS。网关读取 `[sandbox_gateway]` 的凭据和允许档位。每个状态目录由一个进程独占，重启恢复使用原目录。API 与网关通过部署配置的受信连接通信，不接受模型提供的端点。

- `GET /v1/profiles/{name}/capabilities` 返回策略摘要、供应商、文件传输方式与执行能力。
- `POST /v1/executions` 接受最多 1 MiB 的 JSON，包含请求 ID、远端档位、租户/会话标识、命令、虚拟工作目录、超时、输出上限、环境与标准输入、断网策略、资源限制和 `policy_digest`。摘要不匹配返回 409，重复 ID 返回 409。命令结果使用 `ExecResult`。
- `DELETE /v1/executions/{id}` 取消并等待实例回收。回收不能确认时返回错误。
- `GET /v1/executions/{id}` 返回生命周期状态。
- `GET /v1/profiles/{name}/executions` 列出未完成实例。`POST /v1/profiles/{name}/executions/{id}/cleanup` 重试已退出活动注册表的实例回收。
- `GET/PUT /v1/profiles/{name}/provider` 查询和更新供应商配置。响应只包含凭据存在标志；配置变更要求所有实例已回收。文件以部署 Fernet 密钥加密并绑定档位名。

上述网关接口均需 bearer 身份验证。平台 API 再按企业成员身份与 owner/admin 角色限制管理操作。真实服务验收、cgroup v2 及 XFS quota 验收需要具备相应凭据和权限的目标节点。

### 控制台配置注册

企业管理端的“沙箱引擎”沿用 WeKnora 的类型筛选、搜索卡片和分区编辑器，支持新增、编辑、删除 Local、SSH、Bubblewrap、Docker 和 HTTPS 托管档位。稳定标识与展示名称分离，智能体仍绑定稳定标识。当前企业 owner/admin 均可修改共享档位，无须额外的平台管理员身份。部署总开关、本地执行许可仍由 `nexus.toml` 管理。

API 在共享 `workspace_root/runtime/profiles.json` 保存配置覆盖和删除标记，使用跨进程文件锁、原子替换和全局修订号拒绝过期提交。部署档位可以编辑，默认档位和被任意智能体引用的档位禁止删除。API 与 worker 必须共享控制卷。配置统一复用部署参数验证器，不接受任意配置键。SSH 私钥、known_hosts 和网关令牌只保存节点文件引用，供应商 API Key 仍经现有网关接口加密保存。

部署的 `default_profile` 可引用控制台创建的稳定档位标识；默认档位在合并共享配置后校验。不存在或已删除的默认档位会使配置加载失败，不自动改选其他执行环境。

worker 以部署文件和注册文件的修改标识刷新配置。运行参数哈希作为配置版本，Docker 容器名称与验收指纹纳入版本。修改运行参数后旧策略与连接证明失效，暂停标记保留，需重新验证托管连接并执行隔离验收。名称或描述修改不改变运行版本。在途调用继续使用原管理器，新调用使用新配置。

管理 API 为 `GET/POST /tenants/{tenant}/admin/sandboxes`、`PUT /{name}/configuration` 与 `DELETE /{name}?revision=...`，写入携带读取时的 `revision`。保存后进入详情，可继续连接验证、供应商管理和实例回收。
