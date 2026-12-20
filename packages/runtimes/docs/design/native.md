# Native 编排、进展与工具调用

工作台的思考流单独规范化 OpenAI 兼容接口的 `reasoning_content`、Responses 的摘要和 Anthropic 提供的可显示思考文本。Run 使用 `reasoning.delta` 传输实时增量，以 `reasoning.completed` 保存完整快照；加密内容与签名不参与渲染。工具轮的 `message.completed` 带 `interim` 标记，正文及工具历史仍使用标准消息。

工作台创建的 Native Run 带有公开进展策略。主模型请求的 `ContextAssembler` 在系统提示词副本中合并内置进展指令，预算与重试使用同一请求视图。工作台无需配置智能体模板，标题、上下文摘要、IM、计划任务和委派走各自的现有路径。模型给出公开正文时仍按已有阶段性事件展示。

## 组件职责

`engine/orchestrator.py` 的 `RunOrchestrator` 实现 `nexus_core.runtime.AgentRuntime` 端口（`capabilities()` 与 `run(RunRequest, RunContext)`），负责运行生命周期、预算、取消、事件持久化与回合循环；它把单回合工作委托给以下组件：`turn.py` 的 `TurnExecutor` 组装请求并收集模型流；`context/assembler.py` 的 `ContextAssembler` 负责压缩（在 turn.before 钩子之前）、回合视图（之后），并在 Run 开始时冻结工具定义；`completion.py` 的 `CompletionJudge` 把每个响应判定为 `JudgeDecision` 之一（执行工具、接受、接受截断、空响应重试、不完整工具调用、停滞、失败）；`dispatcher.py` 的 `ToolDispatcher` 处理一批工具结果：审批挂起、错误计数、工作检查点、终态与续写提示；`tools.py` 的 `execute_batch` 提供顺序执行与只读并发屏障；`recovery.py` 的 `resume_tools` 保留独立的恢复路径（结果映射与普通回合不同，合并会改变行为）。参数校验由工具网关完成，调度器不重复校验。`__init__.py` 导出 `CancellationToken`、`cancellable` 与 `RunOrchestrator`。

`context/working.py` 管理工作锚点和周期提醒，`compaction.py` 在配置启用时生成摘要并保留源记录；失败降级为有界历史片段。`hooks/` 提供可信注册与追加上下文/完成提示，不能扩大资源授权。模型模块按协议、文本工具解析、重试和路由分离，支持 Chat Completions、Responses、Anthropic Messages；流已输出后不重新拼接重试结果。协议测试目前使用 HTTP 夹具，尚未证明真实供应商兼容性。

## 回合行为

- 截断的最终文本由 `CompletionJudge` 判定为 `CONTINUE_TRUNCATED`，编排器追加续写提示并发出 `answer.continued`；续写计数在任一完整响应或工具回合后清零，超过 `max_continuations` 后接受截断答案（`answer.truncated`）。
- 最后一个允许回合（`progress.turns >= max_rounds`）：模型请求的工具定义为空，视图追加"工具已禁用"提示，发出 `turn.tools_disabled`；模型仍返回的工具调用不执行，记为未执行。
- 模型请求计数：编排器在 Run 开始时把 `AttemptCounter` 绑定到 `RetryModel`（`bind_attempts`）。每次真实请求（含传输重试）先调用 `begin_attempt`，计数写入 `progress.model_attempts` 并发出 `model.attempt`；超过 `max_model_attempts`（0 时为 `max_rounds * (model_retries + 1)`）则不发送并以 `budget_exhausted` 结束。
- 待办工具 `todo` 通过 `RunServices.run_state` 访问 `progress.state`（与进度同一对象）；工具权限仍由网关每次复核。
- Native 在完整工具交换后的请求边界消费运行中补充消息。首次使用补充消息的请求附带临时提示，请模型先确认关键内容，再在同一 Run 内继续调用工具或给出结果。确认文本经已有消息流写入，提示只存在于当次请求视图。
- 工具循环检测（`engine/tool_guardrails.py`）：`ToolDispatcher` 对每个结果计算签名（工具名、规范化参数、结果前 2000 字符），相同签名连续出现或周期 2–4 循环时在第 `tool_repeat_warn_at` 次及其后两次各追加一次提醒，第 `tool_repeat_stop_at` 次以 `tool_loop_detected` 结束 Run；同一工具连续失败第 `tool_repeat_warn_at` 次提醒、第 `tool_failure_stop_at` 次结束，该工具成功或其他副作用工具成功时清零。状态在 `progress.state['tool_guard']`，用户追加指令或带答复恢复时清零；阈值为 0 关闭。审批恢复路径不计入。`ToolDispatcher` 每轮开始调用网关 `begin_turn()`。

## 模型一轮多工具与轨迹用量

ModelRequest.parallel_tool_calls 由现有 parallel_reads 设置控制，默认开启；Chat Completions 与 Responses 发送同名参数，Anthropic 使用 tool_choice.disable_parallel_tool_use。无工具请求不附加工具控制字段，末轮撤销工具保持有效。模型可一次生成多条调用，执行顺序、审批、按 key 串行和副作用屏障仍由 execute_batch 决定；关闭开关同时请求供应商限制单次调用数量。供应商是否支持此控制仍需真实接入验收。

工具结果批量写入历史后再请求模型，不在每个结果后强制插入一次模型请求。声明式流水线通过授权网关执行，见 [工具流水线](../../../tools/docs/tool-pipelines.md)。模型响应轨迹快照记录 total_tokens，保留协议归一化总量，避免漏计 Anthropic 缓存输入或重复加算 OpenAI 缓存子集；缺少 usage 时不把预算估算填成实际总量。旧快照缺少该值，只能呈现已记录输入/输出小计。

`model.started`（含溢出恢复后的重试）与 `model.completed` 同时携带本次 Run 生效的 `max_context_tokens`，实际请求快照顶层保存同一值。工作台用它和请求输入估算显示上下文占用；窗口由平台按模型与智能体设置解析，Runtime 只记录，客户端不重复推导。

渐进 tool_call 包装通过网关可选 scheduling_target 返回真实工具的调度声明，不再把所有延迟只读工具一律串行。调度前也检查只读参数是否会要求审批，未知或异常分类退回独占。真实调用仍在执行点复核授权，结果保持模型声明顺序。

Native 的预算抛出点携带受控诊断：`max_seconds` 为总活跃时间，`max_rounds` 为模型回合，`max_tokens` 为累计 Token，`max_errors` 为累计工具错误，`max_model_attempts` 为真实请求尝试；输入拟合和响应保护携带实际所需/已用与上限。总超时同样发出 `budget.exhausted` 事件；模型单次超时保持 `model_timeout` 并携带秒数。模型协议和重试层透传诊断，原始供应商异常仍不越界。重复/连续失败守卫在不改变 `tool_loop_detected` 的前提下区分重复次数与同一工具连续错误次数。

超时分类通过截止器的 `expired()` 确认：Run 截止器未到期时的内部 TimeoutError 归类 `runtime_timeout`，模型提前返回的超时不附加虚构的配置秒数。Worker 停机与监测失败由装配入口记录具体中断来源；无法确认租约状态的执行由既有回收流程处理，不重放有副作用的调用。

## 受控技能脚本

Native 按每轮投影计入工具预算，受控脚本使用 shell 的 skill_script 模式。Codex 的 strict 和 read_only 模式不提供平台脚本。两种提示词模式均通过 Run 级 MCP 的 `run_skill` 执行已授权的平台技能脚本，平台技能不挂载到 Codex 终端，详见 [Worker 设计](../../../../apps/worker/docs/design.md)。

## 请求诊断

主请求和溢出重试在授权轨迹 request_snapshot.diagnostics 中记录发送视图分层估算、工具选择、组装和分层计算耗时。首次请求的 context_preparation 包含授权、历史、目录耗时与正文复用条数。response_snapshot 保存首次可见文本和模型总耗时，纯工具响应首字耗时为空。时间单位为毫秒，组装可能包含压缩等待。

同一执行实例内按工具定义、消息顺序比较相邻请求，记录首个变化层与相同消息数。合并在系统消息中的目录按块拆分估算，取整差额归系统层。逻辑前缀只用于诊断，实际命中以供应商计量为准。
