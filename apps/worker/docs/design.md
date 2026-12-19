# Worker 设计

`native.py` 作为组合根装配模型、工具和持久化服务。StoredCredentialResolver 仅允许当前 Run 的主体解析所绑定模型的凭据，并复核空间和个人归属；非 encrypted 引用委托已有环境解析器。

模型客户端使用 Runtime 的 PinnedTransport，默认 HTTPS，禁用环境代理和重定向；仅对部署端明确允许的主机开放私有地址/HTTP。密文不可解析时转换为稳定 `model_credential_unavailable`，不把底层异常写入事件。

worker 启动时通过 platform 配置模块自动读取 `configs/nexus.toml`，无需加载 `.env`；配置错误在进入任务循环前由 CLI 报告，不包含连接秘密。

## 嵌入模式与监视循环

- `run_worker` 装信号后 `asyncio.run(run_async(...))`；`run_async` 在一个事件循环里领取并以协程并发执行 Run（信号量 = 有效并发数，有空位才领取，不持有无人执行的租约）；`--once` 与测试用同步的 `run_once` / `run_loop`。`_worker_loop()` 为线程局部事件循环，仅供后台作业线程使用。
- 同步数据库调用经 `nexus_platform.runs.dbexec.run_db`（专用线程池，未配置时为单线程）；`DurableRuntimeStore` 的纯数据库方法用 `@offloaded` 整体搬入线程池，`emit` 的临时事件不走线程。尚未搬离循环的有：模型客户端创建时的凭据解析（需要循环）与知识库工具里混合 `await` 的数据库读取，二者很短，循环滞后看门狗会报告它们造成的卡顿。
- Run 仍走 `outbox_records`；其余后台工作统一写入 `background_jobs`，由 `nexus_worker/background.py` 按 lane 领取。Run 与后台作业并发运行，不再以“当前没有 Run”为前提，因此持续对话不会饿死知识库、记忆或投递。
- `--role run|background|all` 选择 Run、统一后台调度器或两者。后台调度器按 `knowledge`、`wiki`、`graph`、`memory`、`maintenance`、`delivery`、`automation` 分别计数，每个 lane 独立受 `[background]` 并发上限约束；执行期间续租，进程退出或崩溃后由过期租约恢复。生产者周期扫描领域表补齐历史/漏投记录，触发点同时直接入队。
- 知识库文档版本完成向量写入后直接入队增强与 Wiki 合成；同一知识库没有待处理版本时，才由统一调度器触发一次 GraphRAG 构建。Wiki/FAQ 页面写入与 FAQ 变更进入各自索引作业。GraphRAG 整体构建受 `[knowledge].graph_build_timeout_seconds` 限制（缺省 7200 秒，0 关闭），单次对话与 Embedding 请求受 `graph_model_timeout_seconds` 限制（缺省 300 秒）；整体超时会在构建状态中记录明确原因并按任务退避重试。
- GraphRAG 抽取模型把输出预算耗在推理内容上时（`finish_reason=length`、正文为空、推理字符数大于零），worker 记录 `model_output_exhausted` 并提示更换非推理模型或降低思考强度。一次构建内首次模型调用失败后，后续分片立即失败；该确定性错误使构建直接失败，不以相同模型自动重试。
- 待执行作业可立即取消；运行中作业写取消请求并在安全点停止。知识库、GraphRAG、技能安装、记忆抽取与 Wiki/FAQ 索引会同步领域状态，避免生产者把已取消工作再次入队。取消不强制中断已经发出的模型或外部 HTTP 调用。
- 租户 owner/admin 通过 `/api/v1/tenants/{tenant_id}/admin/jobs` 查看历史与运行中作业并停止作业；管理端系统分组提供 `/jobs` 页面。
- Run 的监视循环（`native.py` 的 `monitor`）每 0.2 秒检查停止信号，并异步等待通道的取消信号（`wait_for_signal_async`，不占线程）；数据库租约续期与取消检查每 `lease_check_seconds` 一次，收到信号则立即检查。
- 停止：不再领取，置位 `stopped` 让各 Run 的监视取消令牌（Run 以 `cancelled` 收尾，与以往一致），最多等 `stop_timeout_seconds`，仍未结束的由租约到期回收。
- 执行开始时登记生产者租约与会话活动标记（`store.stream_start`），结束后释放（`stream_finish`）；临时事件 `message.delta` 在通道支持时只发布到通道。

## 上下文组合

`execute_native` 调用平台的 `ContextPreparationService.prepare_async`：短 DB 阶段使用数据库池，外部记忆等待使用独立线程，不持有 SQLAlchemy Session。外部同步 hook 的执行和排队共用四个容量令牌，超时后直到底层函数实际结束才释放，迟到结果不提交；snapshot/prefetch 共享八秒 deadline。外部记忆实现可用 `register(provider, generation="version")` 声明稳定版本以复用重启前快照，不指定时采用进程实例版本并安全重建。暂时暂停调用与撤销提供方权限分开，短暂故障不会让已有合法快照被误判为撤权。

内置处理器仍进程级共享，`ToolRegistry.fork()` 为每个 Run 创建独立注册映射，MCP 注册不修改共享 builtin 表；发给模型的 schema 深拷贝。初始目录授权支持一次批量操作，调用时再检查资源或 MCP 当前状态。MCP 使用服务绑定和当前 schema/风险指纹授权，不伪造普通工具 ResourceBindingRecord ID。

可信应用可通过 `execute_native(..., context_providers=registrations)`（同步 `run_once` 或 `run_async.execution_options` 同样支持）传入 ProviderRegistration。注册时明确 name、generation、lifetime、大小、超时与 system_allowed；会话/Run 资料按来源校验后复用，step 资料随模型 step 生成。应用停用实现时从组合入口移除该注册并调用 `unregister_plugin_generation`，其旧来源在下一请求失效；重新部署的 generation 必须显式一致才能复用。该入口不接受模型参数、上传路径或任意第三方代码。

local 执行档位使用 Worker 当前操作系统环境直接执行，支持 Linux、Windows 与容器部署，不要求 bubblewrap 或隔离报告。部署许可、暂停、工具授权和审批仍有效；Python 技能使用 argv 与 Worker/技能 venv 解释器。Windows 当前不提供后台作业，管理端据实际平台返回能力。

## 会话删除重试

后台维护及串行 worker 循环扫描持久 `deleting` 会话。有效执行尚未结束时等待取消收尾；过期执行不重放，产物和会话目录清理失败后重试。模型关闭与后台命令停止先于执行终态，保证存活执行完成收尾后才删除文件。详见 [平台会话删除](../../../packages/platform/docs/session-deletion.md)。

IM 任务在既有微信管理协程中装配企微机器人、钉钉和 QQ 连接管理器；数据库租约保护单个连接，失租取消心跳和读写。空闲任务恢复未完成 Inbox，逐条领取回复并复核当前授权；等待通知与最终结果分别回投，未知发送结果不重放。协议与限制见 [连接器设计](../../../packages/connectors/docs/design.md)。

IM 等待输入由公共平台服务渲染问题/编号选项；worker 沿用纯文本回投与原投递账本，不保留进程内等待器。入站回答重新激活原 Run 的执行 Outbox，新的 worker 从持久检查点继续，再用最新回复上下文发送最终结果。此逻辑与具体机器人平台无关，平台 native 按钮不是必要条件。

等待输入提示应结束当前流式消息。企微使用随已消费输入数量变化、在同一阶段保持稳定的 stream_key；钉钉卡片在问题阶段 finalize，恢复后使用新卡片；其他可编辑渠道也在回答后新建回复段，避免编辑已经完成的问题。

Native 主任务和子任务网关均延迟工具结果外置：先保存公开原文，由运行时请求装配根据整请求预算判断；子任务 ChildStore 将必要外置委托给父 Run 的持久调用账本，子任务消息仍只在内存。现有分页工具和授权边界保持，普通结果不额外生成读取调用。

`model_routing.py` 维护进程级 `CooldownRegistry`，由 `run_async` 注入主模型、备用模型、子代理与上下文压缩摘要模型，并由 GraphRAG 对话和 Embedding 客户端取得同一实例；路由键优先使用 `profile:{model_profile_id}`，读取模型 Profile `options` 中的可选 `max_concurrency` 与 `min_request_interval_ms` 作为并发和请求节奏上限。Profile 未设置并发上限时使用 `[model].max_concurrency` 部署默认值（`0` 表示不设静态上限，缺省值）。因此前台 Run 与后台 GraphRAG 构建共享限流冷却、静态并发限制与 AIMD 恢复状态；后台作业线程与 worker 事件循环共同访问线程安全的注册表。该状态不跨 worker 进程。

### 会话上下文和 Runtime 切换

Worker 将平台快照和已获授权的插件贡献一并传入选定执行器。Codex 在读取绑定或复制分支文件前复核租约及上下文权限，在绑定事务和发送 Turn 前再次校验。准备时已撤权的来源不参与重建，准备完成后发生撤权则停止本次执行。已排队请求的 Runtime 与智能体当前配置不一致时禁止自动切换。新请求可通过智能体配置在 Native 和 Codex 间切换，沿用平台授权的会话历史。

### Codex 轨迹装配

Worker 向转换桥传入当前运行的存储、回合、模型窗口与已有用量，向适配器提供桥接记录数。直连工具快照使用平台投影的命令、文件变更结构和本次授权的 MCP 入口。只读模式省略文件修改工具。快照用于检查，不参与授权，也不包含模型或 MCP 的鉴权请求头。

### Codex 受控技能

Worker 为每个 Run 启动带短期随机凭据的回环 HTTP 服务。CLI 的 `nexus.toolbox` 只暴露 search、load 和 call。工具先按绑定、组开关和部署条件过滤，调用通过原操作网关复核。定时任务管理、记忆草稿和导入使用逐次审批。旧版运行继续使用原有端点和回调。长期 MCP 白名单保持只读。

`codex_mount.py` 为完整终端试点建立独立 Linux 挂载和进程命名空间。Worker 校验文件哈希并在挂载外完成快照后原子发布。CLI 在 /skills 中读取只读版本，脚本进程仍由 CLI 启动。网络由 CLI 沙箱限制，禁止终端提权。外层挂载不负责单条命令的白名单。运行退出后清理临时目录。不可用时禁止回退平台脚本代理。

`skill.import` 只读指定工作区相对目录。通过目录描述符、nofollow 和文件数量、大小限制拒绝链接与越界，扫描后提交独立的个人草稿审批。导入获准且有保存权限时自动提交同一份个人技能，复核导入文件摘要、授权和基线。标准模式不再追加保存审批。未授权保存时保留草稿。配置见[部署说明](../../../configs/README.md)。

非默认指令模式使用 CLI 的 `include_permissions_instructions=false`、`include_environment_context=false`、`include_collaboration_mode_instructions=false`，不改动沙箱或审批策略。仅在旧协议精简模式下提示以保存回执判断成功。覆盖项计入线程策略摘要，变更后从平台授权历史重建。

### Codex 智能体覆盖

启动前调用 `effective_codex` 对运行快照再次校验并合并部署默认值。技能写授权使用原始部署策略，命令联网状态参与线程复用校验。启用开关、认证、CLI 路径和租户授权仅由部署配置控制。
