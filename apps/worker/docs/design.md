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

local 执行档位使用 Worker 当前操作系统环境直接执行，支持 Linux、Windows 与容器部署，不要求 bubblewrap 或隔离报告。部署许可、暂停、工具授权和审批仍有效；Python 技能使用 argv 与 Worker/技能 venv 解释器。Windows 当前不提供后台作业，管理端据实际平台返回能力。

## 会话删除重试

后台维护及串行 worker 循环扫描持久 `deleting` 会话。有效执行尚未结束时等待取消收尾；过期执行不重放，产物和会话目录清理失败后重试。模型关闭与后台命令停止先于执行终态，保证存活执行完成收尾后才删除文件。详见 [平台会话删除](../../../packages/platform/docs/session-deletion.md)。

## 专题导航

- [上下文装配、模型路由与工具结果](design/assembly.md)
- [IM 连接与等待输入](design/channels.md)
- [Codex 轨迹、受控技能与智能体配置](design/codex.md)
