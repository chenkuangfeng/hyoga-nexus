# Runtime 设计

Native Engine 保持原有执行循环。模型适配在 `native/models/openai_compatible.py`，安全网络客户端在 `native/models/network.py`，由应用入口注入，不依赖 platform。

工作台的思考流单独规范化 OpenAI 兼容接口的 `reasoning_content`、Responses 的摘要和 Anthropic 提供的可显示思考文本。Run 使用 `reasoning.delta` 传输实时增量，以 `reasoning.completed` 保存完整快照；加密内容与签名不参与渲染。工具轮的 `message.completed` 带 `interim` 标记，正文及工具历史仍使用标准消息。

工作台创建的 Native Run 带有公开进展策略。主模型请求的 `ContextAssembler` 在系统提示词副本中合并内置进展指令，预算与重试使用同一请求视图。工作台无需配置智能体模板，标题、上下文摘要、IM、计划任务和委派走各自的现有路径。模型给出公开正文时仍按已有阶段性事件展示。

PinnedTransport 校验 URL 与每次请求的 origin，在发送前解析 DNS，拒绝任何非全局地址，随后连接经过校验的字面 IP，同时保留 Host 与 TLS SNI/证书域名检查，避免重新 DNS 解析绕过校验。禁止重定向和隐式环境代理。DNS 超时为 5 秒；模型/测试请求还有独立截止时间。部署可在 `configs/nexus.toml` 的 `[model_network].private_host_allowlist` 中显式允许指定主机私有地址与 HTTP，仅在可信私有模型部署时配置。

通过 httpx transport 注入假 HTTP 的既有 Provider 单元测试仍可执行；用户配置的真实请求由 API/worker 装配安全 transport。

完整参考实现迁移尚未完成，后续设计见 [总体架构](../../../docs/architecture.md)。当前实现不代表两个项目的完整等价迁移。

## Native 迁移批次

`engine/orchestrator.py` 的 `RunOrchestrator` 实现 `nexus_core.runtime.AgentRuntime` 端口（`capabilities()` 与 `run(RunRequest, RunContext)`），负责运行生命周期、预算、取消、事件持久化与回合循环；它把单回合工作委托给以下组件：`turn.py` 的 `TurnExecutor` 组装请求并收集模型流；`context/assembler.py` 的 `ContextAssembler` 负责压缩（在 turn.before 钩子之前）、回合视图（之后），并在 Run 开始时冻结工具定义；`completion.py` 的 `CompletionJudge` 把每个响应判定为 `JudgeDecision` 之一（执行工具、接受、接受截断、空响应重试、不完整工具调用、停滞、失败）；`dispatcher.py` 的 `ToolDispatcher` 处理一批工具结果：审批挂起、错误计数、工作检查点、终态与续写提示；`tools.py` 的 `execute_batch` 提供顺序执行与只读并发屏障；`recovery.py` 的 `resume_tools` 保留独立的恢复路径（结果映射与普通回合不同，合并会改变行为）。参数校验由工具网关完成，调度器不重复校验。`__init__.py` 导出 `CancellationToken`、`cancellable` 与 `RunOrchestrator`。

`context/working.py` 管理工作锚点和周期提醒，`compaction.py` 在配置启用时生成摘要并保留源记录；失败降级为有界历史片段。`hooks/` 提供可信注册与追加上下文/完成提示，不能扩大资源授权。模型模块按协议、文本工具解析、重试和路由分离，支持 Chat Completions、Responses、Anthropic Messages；流已输出后不重新拼接重试结果。协议测试目前使用 HTTP 夹具，尚未证明真实供应商兼容性。

配置由不可变 AgentVersion 快照注入。模型局部修复的验证和未验收范围以本模块文档与 Git 历史为准（原 OpenSpec 批次记录已删除，见提交 `2a9ee03`）。

## 模型失败、终态和用量

Chat Completions 将已有模型版本的空字符串思考强度视为使用服务商默认行为，请求中省略该字段。

向量适配器使用同一 HTTP 错误分类与拒绝正文上限。认证、请求拒绝、限流和传输失败以稳定错误码交给连接测试、调试及运行时调用方。

`models/errors.py` 使用受限结构化 code/type 和 HTTP 状态分类，不解析自由文本。公开异常只含稳定码；内部 ModelFault 保留 Retry-After、缓冲前是否已输出及禁止恢复标记，兼容 RuntimeFault 消费点而不修改 core。HTTPX 响应 hook 在 SDK 读取拒绝正文前限制为 64 KiB；结构化适配器也有独立读取上限。两种传输均释放响应，SDK 自身重试关闭。

`protocols/state.py` 管理单响应调用身份、参数、块闭合与终态，`structured.py` 只组织 HTTP、可见文本与结果交付。Responses 使用 item_id/回退 output_index 聚合，并以 call_id 关联工具结果；Anthropic 保留初始 input、要求工具块闭合，允许有效 stop reason 后 EOF。Chat 保持严格 finish_reason；DONE 哨兵不足以独立证明完成。结构化显式 failed/error、未知状态、缺终态、坏 JSON 均不得变成正常完成。

`engine/turn.py` 在模型结果收集后拒绝 content_filter，包括同时携带工具的响应；length 工具沿既有编排恢复路径不执行。文本工具包装器在过滤/截断时保留该原因，不从标签恢复调用；上游已经输出但尚在缓冲的失败也会阻止外层重试/切换。调用方通过 aclosing 及时关闭异步流。

`retry.py` 与 `routing.py` 仅恢复 timeout、rate_limited、provider_unavailable，HTTP 暂时集合为 408/429/500/502/503/504。认证、参数、额度、context 和未知显式失败不做传输重试。Retry-After 支持秒和 HTTP 日期；超过已有最大延迟直接禁止本次恢复，不提前重试。模型 timeout/Run 活跃预算包住整个请求与等待，取消可打断等待。部分流失败不会拼接另一个供应商，后续请求才可能使用备用节点。

`usage.py` 接受缺失/null 为未知零值，计数必须是 0..2**53-1 的 JSON 整数，拒绝布尔、字符串、负数、分数和越界。Responses/Chat 缺 total 时用 input+output，Anthropic 用 input+cache_read+cache_creation+output；有效显式 total 包括零值予以保留。累计输出快照覆盖而非累加，Anthropic 输入/缓存计数不会被输出尾块清零。零/缺用量时 Native 仍按既有方式估算预算；不能由计数零推断真实免费调用，也不宣称已观测失败尝试的真实供应商消耗。

模型请求前的输入预估按消息文本、工具参数和工具定义分别统计，使用每三个 UTF-8 字节约一个 token 的保守近似，并加入消息/调用协议开销；UTF-8 字节不再一比一扣 token 预算。收到供应商 usage 后以实际计数更新 Run 预算。零/缺 usage 的降级估值也使用相同文本 token 近似。

已确认的上游行为差异原记录于已删除的 OpenSpec 批次设计（见提交 `2a9ee03`）。完整模型签名/历史、供应商兼容参数、多模态和 cache 状态治理不在此局部修复的完成声明内。

## 行为补齐（native-engine-behaviour）

- 截断的最终文本由 `CompletionJudge` 判定为 `CONTINUE_TRUNCATED`，编排器追加续写提示并发出 `answer.continued`；续写计数在任一完整响应或工具回合后清零，超过 `max_continuations` 后接受截断答案（`answer.truncated`）。
- 最后一个允许回合（`progress.turns >= max_rounds`）：模型请求的工具定义为空，视图追加"工具已禁用"提示，发出 `turn.tools_disabled`；模型仍返回的工具调用不执行，记为未执行。
- 模型请求计数：编排器在 Run 开始时把 `AttemptCounter` 绑定到 `RetryModel`（`bind_attempts`）。每次真实请求（含传输重试）先调用 `begin_attempt`，计数写入 `progress.model_attempts` 并发出 `model.attempt`；超过 `max_model_attempts`（0 时为 `max_rounds * (model_retries + 1)`）则不发送并以 `budget_exhausted` 结束。
- 待办工具 `todo` 通过 `RunServices.run_state` 访问 `progress.state`（与进度同一对象）；工具权限仍由网关每次复核。
- Native 在完整工具交换后的请求边界消费运行中补充消息。首次使用补充消息的请求附带临时提示，请模型先确认关键内容，再在同一 Run 内继续调用工具或给出结果。确认文本经已有消息流写入，提示只存在于当次请求视图。
- 工具循环检测（提案 2026-11-06-tool-call-hardening C，`engine/tool_guardrails.py`）：`ToolDispatcher` 对每个结果计算签名（工具名、规范化参数、结果前 2000 字符），相同签名连续出现或周期 2–4 循环时在第 `tool_repeat_warn_at` 次及其后两次各追加一次提醒，第 `tool_repeat_stop_at` 次以 `tool_loop_detected` 结束 Run；同一工具连续失败第 `tool_repeat_warn_at` 次提醒、第 `tool_failure_stop_at` 次结束，该工具成功或其他副作用工具成功时清零。状态在 `progress.state['tool_guard']`，用户追加指令或带答复恢复时清零；阈值为 0 关闭。审批恢复路径不计入。`ToolDispatcher` 每轮开始调用网关 `begin_turn()`。

## Run 累计 Token 与上下文压缩

模型调用前按消息、工具参数、工具定义估算输入 token：文本约每三个 UTF-8 字节计一个 token，另计消息/调用 framing；供应商返回 usage 后以实际计数累计。`ExecutionBudget.max_tokens=0`（默认）表示不限制 Run 累计 Token；正值仍可作为显式成本上限。模型档案的 `context_window_k` 和智能体可选的 `context_window_k` 均以 K tokens 表示；运行准备时按较小值解析为 `max_context_tokens`（模型缺省 200K），Native 压缩和请求拟合共用该 token 上限。每次模型调用继续受 `max_output_tokens` 和最大回合、活跃时长、错误数及模型请求次数限制。

上下文摘要保存在平台的追加式 `context_summaries` 链中，包含来源 Run 和覆盖到的会话消息序号。按本地 Hermes `agent/context_compressor.py::_scan_window_handoffs/_generate_summary/_assemble_compressed` 与 `agent/conversation_compression.py` 的持久 handoff 流程续接：新 Run 重新校验历史授权后加载最新有效摘要及切点后的完整消息，保留近期成对的工具调用与结果；历史工具仅作为模型上下文，不重新执行。再次摘要显式传入 PREVIOUS SUMMARY 和 NEW TURNS，以 Hermes 的任务快照、目标、约束、完成动作、活动状态、阻塞、关键决定、错误修复、已解答问题、相关文件、关键上下文章节累积更新仍相关信息。摘要输出命中 length/max_tokens/max_output_tokens/incomplete 或超过含信封的 summary_max_chars 时不推进摘要链，避免把半截文本作为历史唯一来源。摘要链通过 Session 行锁串行推进，拒绝不前移的摘要；原始 Session 消息和工具追踪不删除。

计划更新只保存本次运行进度，不再生成或注入会话工作笔记。读取旧版 `[Session checkpoint;` 摘要时忽略其切点，从仍留库的原始授权消息重建。Nexus 的租户、来源权限与追加式存储边界保持不变，使用摘要链表达 Hermes 活动续接上下文，不复制 Hermes 的单用户会话轮转实现。

上下文视图超出单次输入预算时压缩较早轮次，保留系统指令、当前用户请求和最近完整工具交换。供应商仍报告上下文溢出时，额外强制压缩到更低目标，按 Token 预算裁剪旧工具结果，再拟合并重试一次；第二次溢出或无安全压缩空间则返回 `model_context_exceeded`。工具结果只在模型视图里裁剪，持久化执行记录保持完整并可通过受限句柄读取长输出。显式 Run 累计预算耗尽仍返回 `budget_exhausted`。字符预算是估算边界，不等价于任意供应商的真实 Context Window。

## 请求装配与提供方

`context/request.py` 使用 core 的纯 `RequestContextAssembler`，按位置、顺序、贡献名稳定排序。默认 v1 保留现有 system 与召回位置；v2 尾部资料布局保留为待真实模型评测的能力。上下文压缩、窗口拟合和跨 Run 工具回放规则没有因装配重构而调整。

`nexus_context.providers` 的 `ContextProviderRegistry` 只接受应用注册的异步实现，限制命名空间、角色、大小、超时和生命周期。普通 provider 只能提供 user/reference，system 权限由注册入口显式授予；step provider 不能修改 system 前缀。最多四个 provider 并发，组截止时间八秒；失败不暴露原始异常。session/run 贡献可通过 store 恢复，step 贡献在该 step 首次请求前生成，模型重试复用同一输入。工具始终由独立授权网关提供。

`HookRegistry` 保留原有追加消息和 done_prompts 行为，为接受的消息赋予 `context_source`，持久化时更新来源摘要。实际请求快照写入已有轨迹事务时同步记录 context.assembled，重试前重新授权。辅助摘要请求也复核来源，权限失败不能降级成绕过授权的摘要调用。

## 供应商提示缓存

动态工作锚点仅在当前轮有非空摘要、关键检查点或到期提醒时生成，不发送只有标题、轮次或空标签的消息。保留奇数轮近期摘要、四轮一次早期折叠和原有提醒优先级；纯空白内容视为空。锚点只临时装配到本次模型视图，不追加到会话源消息历史，避免跨轮累积。动态工作锚点默认追加在完整工具交换之后，并标注为运行参考资料；`working_memory_tail=False` 保留旧布局。缺省配置会使用新默认，已经发布且显式保存 False 的版本不原地修改，需经既有智能体编辑/发布流程启用。所有模型适配器按工具名排序，并递归稳定 schema 字典键的序列化，保留数组顺序和源对象。工具执行仍逐次授权，末轮撤下工具、上下文容量裁剪和错误恢复规则保持有效。

原生 Anthropic Messages 沿用 GenericAgent `llmcore.py` 的有限断点方式，在最后一个工具、非空 system 和最后两个消息块放置 `cache_control: {type: ephemeral}`，最多四个断点，采用供应商默认有效期。不使用参考实现的 persistent 类型、CLI 身份提示或伪造思考块。Chat Completions/Responses 不注入 Anthropic 专属字段，也不根据模型名猜测代理协议。原始消息、工具 Schema 及审计快照不写入这些 wire 专属标记。

实际缓存读写继续由供应商 usage 归一化并进入既有回合用量和轨迹。Chat/Responses 的 cache_read 是 input 的子集；Anthropic 的总输入需合计 input、cache_read、cache_creation。离线共同前缀字节数只衡量可复用结构，不能替代真实 cached_tokens、首字延迟或语义质量验收。

运行时参考块携带 `context_source`；确定性裁剪和模型摘要只将真正的用户/历史消息作为任务边界，尾部检查点、召回资料和工作锚点不能使最新用户请求被当作旧历史压缩。

## 模型一轮多工具与轨迹用量

ModelRequest.parallel_tool_calls 由现有 parallel_reads 设置控制，默认开启；Chat Completions 与 Responses 发送同名参数，Anthropic 使用 tool_choice.disable_parallel_tool_use。无工具请求不附加工具控制字段，末轮撤销工具保持有效。模型可一次生成多条调用，执行顺序、审批、按 key 串行和副作用屏障仍由 execute_batch 决定；关闭开关同时请求供应商限制单次调用数量。供应商是否支持此控制仍需真实接入验收。

工具结果批量写入历史后再请求模型，不在每个结果后强制插入一次模型请求。声明式流水线通过授权网关执行，见 [工具流水线](../../tools/docs/tool-pipelines.md)。模型响应轨迹快照记录 total_tokens，保留协议归一化总量，避免漏计 Anthropic 缓存输入或重复加算 OpenAI 缓存子集；缺少 usage 时不把预算估算填成实际总量。旧快照缺少该值，只能呈现已记录输入/输出小计。

`model.started`（含溢出恢复后的重试）与 `model.completed` 同时携带本次 Run 生效的 `max_context_tokens`，实际请求快照顶层保存同一值。工作台用它和请求输入估算显示上下文占用；窗口由平台按模型与智能体设置解析，Runtime 只记录，客户端不重复推导。

渐进 tool_call 包装通过网关可选 scheduling_target 返回真实工具的调度声明，不再把所有延迟只读工具一律串行。调度前也检查只读参数是否会要求审批，未知或异常分类退回独占。真实调用仍在执行点复核授权，结果保持模型声明顺序。

Native 的预算抛出点携带受控诊断：`max_seconds` 为总活跃时间，`max_rounds` 为模型回合，`max_tokens` 为累计 Token，`max_errors` 为累计工具错误，`max_model_attempts` 为真实请求尝试；输入拟合和响应保护携带实际所需/已用与上限。总超时同样发出 `budget.exhausted` 事件；模型单次超时保持 `model_timeout` 并携带秒数。模型协议和重试层透传诊断，原始供应商异常仍不越界。重复/连续失败守卫在不改变 `tool_loop_detected` 的前提下区分重复次数与同一工具连续错误次数。

超时分类通过截止器的 `expired()` 确认：Run 截止器未到期时的内部 TimeoutError 归类 `runtime_timeout`，模型提前返回的超时不附加虚构的配置秒数。Worker 停机与监测失败由装配入口记录具体中断来源；无法确认租约状态的执行由既有回收流程处理，不重放有副作用的调用。

## 摘要优先的工具证据承接

`ContextAssembler.prepare` 在 turn.before 和 step provider 之后装配完整请求，统一处理阈值、累计输入预算与供应商超限恢复。先计算系统/工具/工作锚点/step/最终提示的总占用，再选择源历史的完整交换进行模型摘要，发布后重建同一发送视图。摘要消耗计入 Run 后重新计算可用余额；最终 `fit_request`/`fit_token_budget` 只验证，不执行第二套工具短摘要或历史摘录。硬预算不足明确失败；供应商超限最多一次规划恢复。`prepare` 还接受宿主 `system_hint`，只追加到发送视图的系统消息副本，不进入规范历史；模型在纯文本回复中用反引号点名可请求的场景工具时，编排器追加带 `runtime:tool_request` 来源的宿主上下文并继续同一 Run，下一轮由工具网关补入该已授权候选，终态判定和事件记录保持原路径。

切点沿用 Pi 800bd827 的完整交换思想：长任务可压缩较早闭合工具交换，保留当前用户原文、近期交换与未读批次。仅把任务原文移入摘要却又在近期重复它不能回收证据，因此不触发付费摘要。软阈值不是硬输入上限；仅有首批未读结果且仍能发送时保留原文，不为了满足软目标替换成工具元数据。旧 Hermes formatter 保留为独立兼容工具，不进入常规 Native 请求链，也不按工具轮数删消息。

Native 大结果在整请求预算判断后才外置并分页读取；`ModelMessage.tool_output_id/output_complete` 由网关、普通/审批恢复追加与平台消息元数据传递，供应商协议不发送这些宿主字段。摘要输入标注可能的预览/不完整与来源消息 ID；本次运行保留的完整原文作为摘要来源，历史遗留预览仍通过来源引用恢复。摘要交接采用目标约束、重要信息与来源、完成操作、未知矛盾失败、下一步和恢复引用。模型提示不构成事实无遗漏保证。

摘要采用严格发布：取消、授权失败、来源水位/基摘要过期、输出未完成、过长或无收益时保留旧检查点与源历史并报错，不把本地摘录作为模型摘要成功。显式 `summarize_context=false` 保留本地交接；低层旧 `compact(strict=False)` 保留显式兼容调用。已有降级检查点仍可授权恢复。工具原文、调用参数、来源和失败状态不改写；旧 `tool_result_window_rounds` 仍仅兼容构造输入。

`native_run_states.progress.context_compaction` 记录成功后的大小、回合及快速填满次数；三次在两回合内重新达到阈值时，在第四次付费整理前报 `context_compaction_thrashing`，新用户方向重置。算法是本项目的可测试实现，参考 Claude Code 公开的 thrashing 退出语义，非其未公开内部算法。取消、用量、租约、审批、来源授权和工具循环守卫保持独立。

SenseNova 官方 token.sensenova.cn 的 Chat Completions 请求按官方 API_CN.md 使用 max_tokens 传递输出预算；其他 Chat 端点继续使用 max_completion_tokens。仅精确匹配端点主机，不根据模型名选择协议，不同时发送两个字段；模型连接测试与正式请求共用此适配逻辑。该兼容映射不等同于真实连接验收，模型选项与上游拒绝原因仍需实际响应确认。三种协议在发送边界统一移除消息内容和工具调用参数中的 Unicode `Cf` 格式控制字符（保留 ZWNJ/ZWJ），规范历史、工具输出和轨迹快照仍保存原文；这避免供应商因零宽空格等不可见字符以 `invalid_request_error` 拒绝整次请求。供应商内容安全拒绝（SenseNova `code=18` 与 `Inappropriate input/output rejected for security reasons`）映射为 `model_content_rejected`，提示开始新会话或移除相关内容，不重试、不自动切换模型；供应商原文只进入服务端有界日志，不进入对外错误详情。

models/discovery.py 使用既有 provider_client 的受控传输获取 /models；Chat/Responses 使用 Bearer，Anthropic 使用版本头和 x-api-key。只提取去重排序的 ID，跳过控制字符、超长和反射 Key 的值；每页 1 MiB、最多 3 页/1000 个模型、总超时 15 秒。分页仅向同一端点传递 after_id，不跟随上游 URL；不调用生成模型、不保存凭据，404/405 显式报告不支持发现，其他失败沿用模型稳定错误码。

## 自动压缩配置与生成上限

上下文窗口是输入与输出共用的容量，最大生成 Token 是单次输出上限。空间运行配置提供压缩触发比例，智能体可以覆盖，取值为 1–100 的整数，默认 80。Native 使用完整请求估算判断触发时机，计入消息、工具调用与工具定义；供应商实际 usage 用于用量统计。

`compact_low_ratio` 新默认 0.2，表示 Nexus 整理后的有效输入窗口目标比例，并在触发点以下收敛；它不等于 Hermes 近期尾部保护比例。旧版本显式配置保持原值，缺失字段使用新默认。当前用户请求和工具调用配对继续保护；超大工具正文通过真实外置引用恢复，无法容纳时明确失败，不删除会话和工具执行原始记录。

正常调用与溢出恢复同时限制输入窗口和可选 Run 累计额度；发送时输出上限进一步取配置值、累计剩余额度和实际输入后的窗口剩余量的最小值，标准窗口预留 64 个估算 Token。窗口等于最大生成时可正常装配输入，输出额度随实际输入缩小。溢出后强制整理目标还会限制到当前输入的一半，避免仅重发相同请求。摘要辅助请求本身也受窗口限制，常规摘要无法容纳时明确失败；显式本地模式保留确定性交接。

## 压缩轨迹

`context/trajectory.py` 将整理操作作为 `context_compaction` 持久化；`ContextAssembler.compact` 在达到阈值或强制溢出恢复时先保存运行中记录，结束后保存前后发送视图估算 Token（包含工具定义）、阈值、目标、原因、策略、整理消息数及生成的摘要/摘录，失败记录稳定错误码。`fit_request` 为完整发送视图验证失败保存记录；纯 `fit_token_budget` 保持同步验证接口，不改写正文。未达到阈值且无需缩减时不产生虚构记录。

真正发送的辅助摘要请求另写 `context_summary`，以 `parent_record_id` 关联整理操作，保留分段请求、输出上限、响应、实际 usage 与规范化 total_tokens。辅助请求不推进主请求的装配 manifest。usage 缺失时实际总量为 null，0 与未知分开；估算仍用于既有 Run 累计预算。父操作 usage 为空，不重复增加消耗。摘要超窗口、预算不足、无旧交换或模型失败时保存明确失败原因；显式本地模式注明交接策略。旧运行不追补不存在的请求快照。

压缩轨迹生命周期同时发出持久化 `context.compaction.started` / `context.compaction.finished` 事件，以 operation_id 配对并包含 turn；开始事件含原因及阈值/目标，结束事件含状态、错误码和整理后的估算/消息数，不含历史正文。事件在对应轨迹状态写入之后保存并通过已有 SSE 通道投递，独立 store 使用生成的 UUID 配对。聊天可回放阶段，实际用量仍只记录在摘要请求中。

## 整理阶段与摘要弃用诊断

整理快照与开始/结束/阶段事件携带 phase=tool/model/history，分别表示无模型调用的工具整理、付费摘要阶段和本地历史摘录。工具阶段单独留账，model_called 标识是否实际尝试摘要请求；父操作不重复计费。摘要未缩小、合并后仍超过接受预算、输出安全长度超限分别记录 summary_not_smaller、summary_above_budget、summary_output_too_large。摘要结果、接受上限和受保护近期/固定内容的估算均保留；受保护部分已占满接受预算时直接记录 protected_context_above_budget，避免明知不可接受仍调用模型。有效返回但未采用的摘要请求标为已完成、accepted=false，实际消耗照常保存；失败/中止请求仍标失败。显式本地交接阶段标注策略，不将弃用摘要解释为工具失败；常规模型摘要失败不转入本地摘录。旧 model_context_exceeded 记录没有细分原因，不作反推。


### 来源可追踪的摘要交接

`context/summary_text.py` 负责历史的有界文本投影。旧摘要和新增历史分开标注；助手工具调用包含名称、参数和调用 ID，结果保留关联 ID。投影先清理已闭合思考块并脱敏常见明确凭据（私钥、Bearer、api_key/password 等），再对单条正文与参数保留头尾；整体超限时完整记录优先，覆盖首尾及均匀历史位置，并用空闲容量补充其他记录，显式标记省略。只清理助手思考块，用户正文不按思考标签清理。该规则不是任意秘密识别器，来源持久消息不改写。

`compaction.py` 不再计算数字化摘要篇幅目标。提示要求简洁交接、保留事实来源，字符容量只用于存储约束和输出验证。先构造完整有界来源投影及摘要指令，摘要请求设置 `use_provider_output_default=True`，Chat（含SenseNova）和Responses最终请求体不发送输出上限；Anthropic Messages按现有协议继续发送必需的 `max_tokens`，其兼容回退值独立计算为min（配置输出上限、摘要模型输出上限、模型窗口−实际摘要输入−安全余量、Run剩余累计额度−输入）；未设累计额度时忽略最后一项。正常材料保留完整投影，不为生成预留任意百分比。独立摘要模型窗口通过授权的 `SummaryModelLimits` 提供，未知时回退Run窗口。

来源投影超窗或超过累计余额时，输入投影预算从原大小折半到可装配，再由现有投影器记录完整/部分/省略范围；没有新输出目标或最低生成额度。输出清理脱敏后仍须通过协议完整性、字符容量、压缩收益和合并预算验证，不截断后保存。

显式关闭模型摘要的本地交接优先保留旧摘要和原始用户目标，再容纳带角色、工具关联、路径和错误的操作记录，不为空章节预留容量，显式说明未独立验证。模型视图仍为系统消息、用户角色历史交接和受保护的近期完整交换；工作记忆继续按既有规则装配。只有未省略来源投影、含真实用户依据且来源原文哈希一致的降级交接可保存独立检查点；其他降级内容仅用于当前 Run。成功摘要链仍保留。冷却、探测和来源快照校验由平台存储端口实现。


### 交换规划、预算与恢复

`context/planning.py` 为模型摘要和最终请求拟合选择同一原子交换边界；正常和溢出请求使用同一个摘要规划器，不调用 Hermes 通用工具回收规则。长任务中可压缩较早已闭合工具交换，当前真实用户请求原文、近期完整交换、未读工具批次仍保留；尾随用户纠正不视为工具结果已读。

运行时仅使用一套自动策略：计划输入空间为模型窗口减去min（普通输出上限，窗口20%），达到该空间的生效百分比时尝试压缩；近期保留目标为输入空间20%，仅在原子工具交换边界切分，并始终保护当前问题、未消费工具批次。该目标不是摘要正文长度。固定宿主上下文从可用空间扣除。无64K保底、窗口分段比例、绝对触发值或版本分支。摘要各次尝试共用空间配置的model_timeout_seconds，并受Run剩余时长约束；最多两次生成。

Native 工具结果先完整保存公开正文到 messages（独立宿主安全上限 200000 字符，超限明确不完整），不按单条/整批字符阈值提前外置。ContextAssembler.prepare 计算系统、工具定义、宿主附加消息、历史与完整工具批次的总输入预算；先摘要可压缩的旧交换，能装下的当前结果保持完整。若最小受保护批次自身已超硬预算，或摘要预检发现其不给摘要信封留空间，才先投影这批结果再规划摘要；最终请求仍超预算则按可节省 Token 的工具结果从大到小外置。读取器返回的分页不再次外置。无可读引用或无法节省空间则明确失败。投影在同一个执行器跨轮复用，后续摘要恢复内存中的原文来源，避免反复整理预览。core.native.tool_context 仅继续给分页提供窗口相关容量（至多4000字符），其旧字符阈值不参与 Native 大小分类。没有新增用户配置。

摘要最多两次外层生成尝试：独立摘要模型可切换到已授权主模型。明确长度截断时，将上次来源输入投影预算减半以腾出空间，再按相同剩余空间公式计算必需协议的兼容回退值；不续接残缺文本，不计算目标减半/输出翻倍或2048下限。完整结果因 `summary_above_budget` 或 `summary_not_smaller` 被拒绝时，严格自动路径在相同两次上限内使用原来源重新生成更简洁的交接。提示说明扣除受保护消息、宿主恢复提示、安全标记及消息开销后的真实正文空间；该空间仅约束可接受正文，不作为生成额度。没有正文空间时调用前失败，第二次仍失败则保留原历史且不发布。其他网络重试不减少材料。传输重试仍服从独立次数、共享超时和Run请求上限。所有实际请求计入model_attempts，usage或输入加输出估算单独留账；主模型计数器在摘要后恢复。取消、权限和源快照失败直接传播，宿主安全标记仍重新附加。

`compaction_verdict` 只等待下一次主模型请求；有实际输入才反馈是否低于触发阈值，无 usage 明确为 unknown。协议层通过 `ModelChunk.input_tokens_total` 统一包含缓存的真实输入，跨供应商路由后不会混淆 Anthropic 额外缓存和 OpenAI 输入子集。整理轨迹保留来源记录数、完整/部分/省略投影数、请求次数、摘要模型窗口、历史投影估算、可接受摘要空间、实际输入、配置输出额度、供应商默认策略及必需协议兼容回退额度、结束原因、协议完成状态和检查点保存状态。质量评估入口见 `evals/context-performance/compaction_quality.py`；离线投影指标不能代表模型回答质量。

新摘要记录不再保存 `summary_target_tokens` 与 `summary_output_floor_tokens`，也不在请求中携带 `Target approximately N tokens`；旧轨迹字段继续兼容展示。近期保留由自动策略决定，不提供比例设置。无新配置、表或迁移。

摘要省略生成上限时，Chat/Responses和文本工具包装使用独立128000字符缓冲边界；结构化响应另保留128000协议信封空间，摘要存储字符容量继续独立验证。取消、超时与请求次数护栏保持。累计Token预算在调用前检查余额并在调用后按实际usage计费；供应商默认模式不保证单请求实际生成用量不超过剩余额度。轨迹 `summary_output_tokens` 与摘要子请求 `max_output_tokens` 为null，`summary_output_policy=provider_default_or_required`，兼容回退另存 `summary_required_output_fallback_tokens` / `required_output_token_fallback`，不可误读为Chat/Responses已发送上限。

## 模型限流弹性、跨 Run 冷却与延迟续跑

模型调用采用三层限流治理，保持 `core -> runtimes -> worker` 单向依赖、不引入模块级可变全局状态：

- **节点冷却与自适应并发（`models/cooldown.py`）**：进程内通过依赖注入共享 `CooldownRegistry`（容量上限 1024）。收到 `model_rate_limited` 时记录单调不缩短的冷却截止时间，并将该路由键的 AIMD 并发上限收敛至 1（串行试探防惊群）；成功响应后清除冷却并按 `1 -> 2 -> 4 -> 解除` 逐步放开。支持可选静态并发上限与最小请求间隔平滑，等待均可取消且不泄漏槽位。
- **切流优先与退避解耦（`models/routing.py`、`models/retry.py`、`engine/turn.py`）**：`RoutedModel` 在未产生输出前遇 429 或其他带 `Retry-After` 的可重试故障时，仅冷却受影响节点并立即切换未冷却、未饱和的备用节点，粘性回归主节点前同样避让冷却中主节点。`RetryModel` 在 `model_retries > 0` 时对 `model_rate_limited` 启用更宽的重试次数/等待上限与对称 Jitter（有供应商 `Retry-After` 时严格不缩短），单次 `model_timeout_seconds` 下沉到每次真实上游请求，不计入退避等待时长（退避仍受 Run `max_seconds` 与取消令牌约束）；发出脱敏的 `model.routed` / `model.retrying` 事件。未显式配置 `max_model_attempts` 时，`AttemptCounter` 为限流重试提供有界按需补偿，每次真实请求仍先执行 `begin_attempt`。
- **Embedding 限流恢复（`models/embedding_retry.py`）**：`RetryEmbedder` 对幂等 Embedding 请求使用相同的重试预算、限流专用退避、`Retry-After` 上限和共享冷却。冷却期内不发送真实请求；成功清除冷却；重试耗尽后保留稳定 `RuntimeFault`。只有知识索引与 GraphRAG 构建使用该包装；交互查询和模型设置页连接测试直接使用底层客户端，以便快速降级或返回结果。
- **Run 级持久化延迟续跑（`engine/orchestrator.py`）**：持久化存储（`supports_rate_limit_deferral = True`）上内存重试耗尽且本回合未产生输出时，若未超 `rate_limit_max_deferrals` 且 `Retry-After` 不超 `rate_limit_max_defer_seconds`，编排器回退本回合计数、持久化进度、发出 `run.rate_limit_deferred` 并返回 `RuntimeOutcome('queued', defer_seconds=...)`；取消信号优先中止，不再延迟。

## Codex `app-server` 运行时适配器

经核对官方 Python 包与 `codex-cli` 的 `app-server` JSON-RPC 2.0 协议，高层封装未完整暴露反向审批请求、提权拦截、细粒度 `item/*` 通知及 `-32001` 过载退避所需的底层双向通道。按总体架构第 2.3 节前提，`adapters/codex/` 直接封装 `codex app-server --listen stdio://` 换行分隔双向 JSON-RPC 2.0 协议，并实现 `AgentRuntime` 端口：

- **三态能力矩阵（`capabilities/`、`adapters/codex/probe.py`）**：`RuntimeCapabilityMatrix` 维护 12 项能力的 `supported | unsupported | unverified` 状态。`probe_codex_cli_sync` / `probe_codex_runtime` 执行 `--version`（门槛 `>= 0.125.0`）与一次性 `initialize` 握手探测；可用时 `text_stream`、`approvals`、`cancel`、`conversation_resume`、`native_shell`、`native_file_write`（及配置了 MCP 桥时的 `tool_bridge` / `mcp` / `skills`）为 `supported`，`network_control` 为 `unverified`，`steer` 仅对 Linux 上已验证的 codex-cli 0.167.2 和 0.178.0 开放，离线 `execution_resume` 保持 `unsupported`。
- **协议客户端与进程隔离（`adapters/codex/client.py`）**：`AsyncCodexAppServerClient` 以 `start_new_session=True` 派生独立进程组，仅透传最小系统环境白名单与显式 `CODEX_HOME` / 临时凭据变量；并发分流客户端请求响应、服务端通知队列与服务端反向审批请求；对 `-32001` 过载错误执行指数退避 + Jitter 重试，共用请求截止时间。线程管理和过载重试不计入模型尝试；关闭时按 `stdin EOF -> SIGTERM -> SIGKILL` 回收进程组，并对 stderr 尾部执行 Bearer / `sk-` / `nxr_` 与注入密钥脱敏。
- **协议断开**：等待 RPC 时断流与事件流 EOF 共用诊断。客户端在主动终止前最多等待 250 ms 收集自然退出状态与 stderr 分类，未知原因不猜测。仅保留阶段、可用的退出码和配置、权限、磁盘空间、协议行过长等固定分类。Windows 优先解析 npm 包内或提升到同级的原生可执行文件，避免批处理转义破坏 TOML 参数。
- **会话线程生命周期与事件投影（`adapters/codex/adapter.py`、`projector.py`）**：启动子进程前先通过 `CodexSessionBindingPort.load()` 准备 `CODEX_HOME` rollout 文件；按绑定状态依次执行 `thread/fork`（完整尾部会话分支）、`thread/resume`（同会话续聊，只有明确缺失才重建，成功替换后发出 `runtime.thread_restarted`）或 `thread/start`（新会话及回退/截断分支在首轮用户输入中附上授权历史种子）。流式通知映射为 `reasoning.delta/completed`、`message.delta/completed`、`tool.started/progress/completed/failed`、`usage.updated` 及 Turn 级 `RunTrajectoryRecord`；`turn/completed` 的 `completed / interrupted / failed` 与子进程异常退出分别收敛至平台统一终态。
- **在线审批桥与活跃计时暂停（`adapters/codex/approvals.py`）**：拦截 `item/commandExecution/requestApproval` 与 `item/fileChange/requestApproval`；命令先经参数守卫扫描（`CRITICAL` 直接回复 `decline` 并记录 `tool.guard_finding`，`HIGH` 强制人工审批且不可会话记住），再按 `tool_access`（`read_only` 拒绝写操作、`standard` / `strict` 走审批）复核平台 `ActionGrant` 或挂起等待用户决策。等待人工审批期间 `_ActiveClock` 暂停累计 `max_seconds` 活跃预算；向 Codex 始终只回复单次 `accept` 或 `decline`（不发送 `acceptForSession`），由平台逐次查库保证撤销会话授权立即生效。`item/permissions/requestApproval` 固定回复空权限拒绝提权。
- **用量投影（`adapters/codex/usage.py`）**：新建线程以零为基线，恢复与分支使用 Turn 开始前同线程旧 Turn 的累计通知。按累计差值更新输入、缓存、输出、推理及总量，同一累计值去重。提交 Turn 记一次尝试，后续用量增量反映额外调用。缺基线或计数回退时保留已确认下界并发出 `runtime.usage_incomplete`，存在累计 Token 上限时中断。旧协议只有 last 时仅兼容单次取值，无法精确区分多次等量调用。流式通知到达前无法预防超额。
- **流式缓冲（`adapters/codex/buffer.py`）**：RPC 响应直接完成等待任务，通知和审批按接收顺序消费。文本、推理、工具增量仅合并尚未消费且非文本参数完全相同的相邻批次，合并窗口分别为 40、80、150 毫秒，单批合并上限为 64 KiB 原始行字节。首字无主动等待。默认容纳 2048 批或 32 MiB 原始行，另为控制消息保留 32 批和 1 MiB。超限触发 `codex_buffer_overflow` 中断。轨迹记录缓冲字节、批次数高水位和合并数，这些指标不代表进程 RSS。

#### Codex 上下文投影

有快照时仅将标记为 instructions 的系统块拼入 developerInstructions。目录、插件和记忆参考在每轮用户输入中独立提供，最后一项是无来源标记的最新用户请求。新线程按共享窗口预留输出，以完整用户轮次为单位从近到远选取授权历史，保留工具关联与摘要来源。当前请求与参考本身超窗会在启动前失败。旧调用没有快照时沿用系统消息。估算只覆盖本次提交内容，续聊线程的实际占用由 Codex 报告。

Codex 的 contextCompaction 项按 ID 写入独立的 context_compaction 轨迹和共享开始、结束事件。重复通知去重，结束前缺少完成通知按中断关闭。该操作不触发 Native 摘要生成，也不写入平台摘要链。压缩前后 Token 数缺失时留空。model.completed 与响应快照的 context_input_tokens 取最后一次模型调用报告的输入数量，包含缓存。未收到报告或压缩后尚无新报告时为空。

Codex 带用量通知的进度检查点包含已确认调用次数、线程累计值、当前 Turn 已知消耗和不完整标志。平台在同一事务保存进度与用量事件，响应轨迹保存最终检查点。恢复时迟到的较小旧基线不会覆盖新位置。压缩后计数回退、混合通知无法去重、字段不合法或完成时完全缺报均按不完整处理。无法确认用量时消耗字段为空，强制累计预算下终止执行。检查点用于核对计量，不允许重放执行中的 Turn。

### Codex 平台模型协议转换

使用平台凭据时，Responses 仍走 CLI 直连。Chat Completions 和 Anthropic Messages 由 Worker 创建 Native 模型适配器，使用相同的模型地址策略、参数、凭据租约和错误分类。`adapters/codex/bridge.py` 为单个 Run 绑定 IPv4 回环随机端口，CLI 只获得一次运行有效的随机 Bearer 令牌。每次请求复核上下文授权，不接受客户端选择的供应商、模型或预算。监听器不提供工具执行接口。断开请求取消上游流，退出时关闭监听和模型客户端。

仅转换完整文本历史、函数调用、文本自定义工具、可展示的推理摘要与用量。工具结果按 call_id 回填，工具执行与审批由既有 Codex 链路处理。用量经 response.completed 返回 CLI，平台只按原有线程计量路径入账。请求体上限 16 MiB，不支持图片输入、previous_response_id、服务端压缩或供应商托管搜索，未转换的工具类型不向上游声明。模型仍需支持对应协议的工具调用。上游鉴权失败、网络策略拒绝及截断不会切换供应商。

### Codex 模型调用轨迹

转换桥在授权后按请求写入转换后的消息、工具定义和自定义工具标记。每个请求保留完整回复、结构化调用、单次用量和从运行已有用量起算的累计值。完成记录后才发送 SSE 完成事件，避免下一次调用与写入竞争。失败和断开保留已接收的部分输出。适配器仅在已准备请求、尚无桥接记录且运行失败或中断时补写失败记录。

Responses 直连和文件登录按 Turn 写入平台可见的开发者指令、实际下发的历史种子、参考数据和当前输入。回复按顺序合并阶段消息与最终文本，工具调用沿用平台调用标识。恢复线程时由 CLI 管理的历史和内部提示不可见。完整正文位于 `text`，兼容字段 `content` 最多保留 4000 字符。轨迹沿用平台来源授权复核。

### Codex 指令和反向调用

新建、恢复和分支共用基础指令参数。策略摘要改变时冷启动。严格模式核验 CLI 的技能路径，拒绝会话、项目授权根以外的技能及链接逃逸。新运行通过 Worker 的 `nexus` 服务注册单个 `toolbox`。Chat Completions 与 Anthropic Messages 接收 `mcp__nexus__toolbox`，回传只还原实际声明过的名称。旧线程的命名空间保留解析能力。

基础指令被覆盖时，`project_input` 在预算计算前检查首轮独立问候，仅对明确的问候词按宿主键省略 `skills:catalog`、`knowledge:catalog`、`memory:resident`。带任务的问候、已有会话或含压缩摘要的请求保持完整资料。角色、插件贡献和用户原文保持不变，转换桥不按文本内容删除消息。

## 受控技能脚本

Native 按每轮投影计入工具预算，受控脚本使用 shell 的 skill_script 模式。Codex 的 strict 和 read_only 模式不提供平台脚本。完整终端仅在授权试点通过原生 Shell 读取并运行已投射脚本。MCP 不代理执行，详见 [Worker 设计](../../../apps/worker/docs/design.md)。
