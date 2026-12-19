# 请求装配、预算与提示缓存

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
