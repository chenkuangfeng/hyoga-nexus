# 设计

聊天页顶部仅显示靠左的三个标签，会话头部标题和快捷操作从该页移除。轨迹活动步骤由持久化会话消息及工具结果构成，不读取 RunEvent；独立模型请求记录用于把请求/响应快照和用量关联到具体助手消息或工具调用。Runtime 在请求发出前保存模型输入和工具目录快照，请求结束后按同一记录 ID 补写输出、供应商 usage、状态和 Run 累计 token；记录只允许从 running 转为一个终态。开始和结束写入都校验 Run 租约。API 先使用现有 Run 授权再读取记录。前端按消息步骤展示紧凑列表，选中活动后按五类详情约定展示；工具不附带关联请求列表。当前正在执行的 Run 通过轻量轮询读取新记录，完成后停止轮询。历史 Run 即使没有新表记录，仍显示持久化消息步骤，不从事件推测伪请求详情。

实现参考 DeepSeek Harness `packages/client/ui-trajectory/src/client/TrajectoryTable.tsx` 的两列事件/内容表、可键盘选择的记录行与点击检查器，以及 `trajectory-record.ts` 的类型化记录详情。Nexus 使用持久化消息/工具结果作为步骤，并以数据库模型请求快照补充对应请求信息，不将 RunEvent 直接投影为轨迹行；不复制参考项目的完整虚拟化时间轴。

活动行使用会话已持久化的 `MessageRecord` 呈现用户与助手文本，工具结果以 opaque call ID 与模型响应快照中的调用配对；Run 轮次用于展示，不用于调用归属，因恢复执行后轮次不会从 1 重新开始。消息接口仅返回 assistant 消息内的调用 ID，不额外暴露整份 `runtime_metadata`。模型请求 usage 仅在独立请求行列账，助手文本保留关联快照；顶部缓存命中卡片汇总 `usage.cache_read`，仅当输入用量有效时计算占比。模型请求计数仍按独立轨迹表记录计算。

模型请求快照中含 `<user_memory>` 内容时，额外展示记忆活动，覆盖 system 消息中的常驻画像以及 user 消息中的按需召回。这是本 Run 的模型上下文组成部分，不代表模型调用了 `read_memory` 工具；显式记忆工具仍作为普通工具活动显示。相同的记忆块在同一 Run 的多个模型请求中去重，列表仍以请求快照为依据，不读取 RunEvent。

列表按 Run 最近活动时间倒序排列。每个 Run 的折叠按钮展示最近活动时间、按首条活动时间确定的 Run 编号及已记录的主模型轮数，组内按时间正序排列输入、回复和步骤。轮次取自持久化轨迹记录，同轮重试复用轮次，历史无主模型快照时留空。沿用 DeepSeek Harness TrajectoryTable 的组标题和独立可选记录交互。未选中活动时列表铺满可用空间，选择单条消息或工具活动后，右侧按五类活动约定显示正文或单次工具结果；模型请求和助手仅有请求信息/响应信息两个标签。表格列固定为活动、内容、日期时间、Token；用户输入分组行和步骤行显示本地日期时间；数据行高 30px，字号适当增大；用单行省略控制长文本，列表固定在面板可用高度并在内部滚动，Token 列在数据可用时标明实际值或估算值，详情检查器继续提供完整正文。

## 工具反馈与成本优化

参考 Hermes run_agent.py 的分段执行，以及 tools/code_execution_tool.py、code_execution_rpc.py 的内部调用和只回传所需输出；不复制解释器、传输层。tool_batch 仅使用当前渐进目录里的 read_only + idempotent、无副作用且无需审批工具，最多十步。{$ref: "步骤ID#/JSON/Pointer"} 引用前序公共投影；return 对象投影最终输出，省略时返回最后一步。派生 call ID 唯一，内部执行完整网关授权和审计；禁止桥接递归、审批、等待和副作用，错误停止，不自动重放。中间结果不追加到模型历史，外置结果不能被旁路读取。

ModelRequest 追加默认开启的 parallel_tool_calls 字段，TurnExecutor 使用 NativePolicy.parallel_reads；Chat Completions/Responses 设置同名参数，Anthropic 使用 tool_choice.disable_parallel_tool_use。无工具请求不发送工具控制参数，execute_batch 继续处理实际并发与串行屏障。

模型请求是唯一列出供应商用量的活动，助手文本仍可查看关联快照但不重复列账。工具关联同一 Run 后续请求中 role=tool 且 tool_call_id 相同的消息，首次记录为首次发送尝试，按 running/completed/failed 区分，不声称失败请求已被模型读取。旧快照无 ID 显示未知，不按时间推测。结果 Token 估算来自实际发送快照，详情不再重复展示多轮携带结果；估算不是工具分项账单。

沿用 WeKnora AgentStreamDisplay.vue 的中间步骤层级与状态文本，在现有 TDesign 检查器内增加关系信息。前端提取纯函数验证关联、重试、共享请求与旧记录；不创建新页面和视觉体系。

渐进桥的 scheduling_target 仅从冻结授权目录解析真实调用的调度元数据，执行仍独立授权；只读调用也先检查参数守卫是否可能要求审批，有疑问即独占执行。响应快照额外保留协议归一化 total_tokens，旧记录只展示输入/输出小计，不推断缓存协议。

## 五类活动的详情约定

以选中活动类型直接决定详情结构：user/memory 渲染一个正文区域，不创建标签；tool 渲染调用内容和运行结果两个区域，不创建标签或后续请求列表；request/assistant 共用同一模型检查器，仅显示 request/response 两个标签，默认选中 request。请求标签保留该次请求快照、输入估算、实际输入/输出、缓存、单次总量及耗时；响应标签显示该次响应快照和错误。助手使用自己的直接关联请求，不使用同 Run 的最新请求。无关联快照的旧助手保留两个标签，请求明确缺失，响应展示保存的助手文本。

工具结果继续按 call id 与持久化结果一对一匹配；渐进 tool_call 的工具名和参数仅用于展示时展开，原调用 ID 和授权语义保持不变。发送关系只在内部用于结果 Token 估算，不向详情投影重复结果；表格内容列不再混入结果发送状态。输入/输出分区参考 WeKnora tool-results/McpToolResult.vue 的单次结果区域，保留既有 TDesign 按钮、tab/tabpanel 语义和键盘焦点切换。

## 可读请求与响应

模型请求唯一使用 request/response/definitions 三个标签，默认 request，顺序固定。纯展示投影按快照中对话及调用出现顺序生成 conversation/call/result 内容段，调用卡片包含对应结果，assistant 消息的工具调用即使无文本也单独显示；按相同请求中的 call id 关联结果工具名，无法关联时不猜测。响应仅投影 text 和 tool_calls 为返回结果/工具调用两块，错误码独立显示。工具定义在末尾标签仅展示工具名称列表和描述，不在请求消息内混入。

只读 TrajectoryValue 将对象呈现为字段列表、数组呈现为有序列表、标量/无效参数呈现原文，不 JSON.stringify 整个请求/响应或隐藏嵌套字段；真实对话文本仍按原文显示，工具内容中的对象/数组文本可解析为只读字段。不使用 v-html，不执行工具数据。助手仅显示 MessageRecord 的回复正文，移除基于文本匹配模型请求的展示关联。交互沿用现有 TDesign 标签按钮与键盘导航，字段分区参考 WeKnora tool-results/ResultRow.vue。

## 请求内工具配对展示

按保存的消息顺序投影对话与工具卡片，调用卡片位于原调用位置。只把后续结果按非空且唯一待配对的 call id 挂到调用卡片，允许并行调用逆序返回；同名工具不按名称配对。缺失、重复歧义 ID 和没有先前调用的结果保留独立结果卡片，无结果调用显示提示。框内分调用参数和返回结果两节。合并为只读展示，不调整发送消息、持久化、计量或 Runtime 策略。

## 本地工具历史策略对比（2026-12-04）

源码版本：Hermes `eb1b4c5b61`，WeKnora `e1f9a6166`；以下为源码行为核对，不代表当前部署的有效配置或供应商线上验收。

| 项目 | 后续模型请求如何携带工具历史 | 缩减策略 |
| --- | --- | --- |
| Native | `engine/orchestrator.py` 保存 assistant 调用；`engine/dispatcher.py` 追加 tool 结果；`context/assembler.py` 在每次请求前构建视图，`models/openai_compatible.py` 发送调用及 tool_call_id 配对结果 | 默认保留最近 6 组发起工具调用的 assistant 消息对应结果（不是用户轮数，也不是无工具的模型请求数）；更早结果在模型视图中替换为工具名及首行至多 160 字符的索引，调用参数仍保留。大输出由工具网关外置为预览与句柄；触及上下文/请求预算时再摘要或摘录，保存的来源消息不因视图裁剪而重写 |
| Hermes | `agent/turn_tool_round.py` 将 assistant 调用加入 messages；`agent/tool_executor.py` 将配对 tool 结果加入；`agent/turn_context.py:build_api_messages` 为每次请求构造历史的发送副本 | `tools/tool_result_storage.py` 对超大结果外置、返回预览与路径；`agent/context_compressor_prune.py` 支持重复结果去重、旧大结果及大参数裁剪，保护近期尾部，并用触发阈值/最小回收量/重新增长门槛减少频繁破坏缓存；`agent/turn_preflight.py` 接入预裁剪与压缩。压缩器也支持历史摘要，均受配置/预算约束 |
| WeKnora | `internal/agent/observe.go:appendToolResults` 向每轮消息添加 assistant 调用及 tool 结果；跨用户轮由 `internal/application/service/agent_history.go:LoadAgentHistory` 在预算内从数据库重建，支持摘要检查点 | `HistoryAsSent` 在未启用 retain_retrieval_history 时将早先用户轮的知识库/Wiki 检索结果替换为重新检索提示，保留调用配对；同轮不是每次工具循环都清空结果。`manageContextWindow` 超过窗口减输出预留的阈值后先摘要，仍超预算再裁剪工具结果。结果预算为窗口 20%，下限 8K、上限 32K Token，优先保留较新的内容；原 ToolResult 不被发送视图裁剪改写 |

工具调用历史（实际名称、参数、结果）与工具定义（可用工具的说明和参数 schema）是两件事；轨迹工具定义标签只显示名称与描述不代表请求省略 schema。Native 每次请求仍附带当轮允许的定义，最终禁用工具轮可为空。仅把界面框合并不会减少输入 Token。优化方向是按工具结果的长度、复用价值及实时性缩减上下文，并保持 call/result 协议配对；不能把重新发送历史等同于再次执行工具，也不能把缓存命中等同于零输入用量。

## 工具历史预算与去重实现

- WeKnora observe.go:trimToolResultsToBudget 的独立发送副本、旧结果优先缩减及保留调用配对；Hermes context_compressor_prune.py 的重复结果引用、近期尾部保护与避免低收益改写。当前轮数窗口继续作为旧结果年龄上限，小结果不因年龄增加更长的省略标记。
- 新的 context/tool_history.py 只改 ModelMessage.content，保持 role、tool_call_id、source_id 及调用参数。旧长结果采用有界首尾预览，保留末尾错误/外置句柄；不删除消息。最新发起工具调用的 assistant 及其对应结果不缩减。
- 预算拟合在 fit_token_budget 内、确定性整轮压缩之前执行，工具结果软预算为可用输入的 20%，上限 32768 估算 Token（不照搬 WeKnora 8K 下限，兼容小窗口）。超过软预算时目标为其 80%，只做至少节省 64 估算 Token 的裁剪，以降低频繁小改写。最新交换和消息协议开销可能使软预算无法满足，最终仍由既有完整输入拟合/错误机制保证上限。
- 去重只匹配工具名称、完整参数与结果正文完全一致的较长结果，且目标副本属于最新受保护交换并在最终视图中仍为完整正文；目标按 call ID 引用，至少节省 64 估算 Token。不合并执行，不跨主体/Run 建缓存，不移除最新结果。
- 保留现有新 Run 历史装配规则：较早工具追踪不作为普通会话消息直接回放，摘要按既有授权恢复。因而不额外添加 WeKnora 的跨轮知识库失效开关，也不照搬 Hermes 的原地持久化改写。
- 轨迹既有请求快照继续记录裁剪后的真实输入，实际用量仍取供应商 usage，字符估算只用于预算和离线验证。

## 取消轮数裁剪

移除 trim_tool_history 的年龄裁剪分支及 view/溢出恢复的轮数覆盖参数，预算足够的旧独特结果持续保留。NativePolicy 将旧 tool_result_window_rounds 作为不保存、不生效的 InitVar 接收，以兼容已发布版本和旧快照；默认值、表单和全局策略不再展示该字段，读取旧个人/全局设置时过滤退役项。仅按用户要求更新代码及规格，不运行测试、类型检查或构建。

## Hermes 压缩配置（2026-12-05）

参考本地 Hermes eb1b4c5b61 的 context_compressor.py:_effective_input_window/_effective_threshold_percent/_compute_threshold_tokens 和 config_defaults.py:compression。W 为有效窗口，O 为最大输出，B=W−O；B≤0 时回退 W。默认 compact_high_ratio=0.5，W<512000 时有效比例至少 0.75；T=max(int(B×比例),64000)，保底绑定时使用 85% 保护，最终 T 必须小于 B；compact_threshold_tokens=0 表示不设绝对上限，正值进一步限制 T。30K/15K 默认 T=12750，128K/8K 默认 T=90000。

已有 compact_low_ratio 保留为 Nexus 整理后的输入窗口目标比例，新默认 0.2（不伪装为 Hermes lean 的近期尾部比例）；目标在实际触发阈值以下收敛，防止旧显式比例 1.0/0.6 等组合失去间隔。旧已发布值不改写，仅缺省值采用新默认。新增绝对阈值走现有个人/企业运行设置、校验和字段目录，不新增环境变量配置。

阈值判断包含模型视图、工具定义和消息/调用开销；传入旧摘要算法的可用值扣除冻结定义开销，达到阈值即尝试整理。对最新完整交换大于软目标的情况允许接受实际变小且低于触发上限的摘要，避免无效摘要重试；必要内容仍超限时沿用确定性摘录与明确失败。

正常请求与供应商溢出重试共用输入额度计算：有效输入窗口和剩余 Run 输入额度取较小值，保留至少一个输出 Token 和有界安全余量。TurnExecutor 将本次输出限制在配置上限、剩余累计额度与 W−实际输入−安全余量之内；标准窗口使用 64 Token 余量，小窗口按比例缩小。摘要辅助请求也须放入自身可用输入/输出预算，不能把旧超长结果无界发送。

不照搬 Hermes 对上游自由文本的错误解析、原地会话改写或 usage 估计锚点；本次继续使用 Nexus 已有本地估算和供应商实际用量计费。明确此兼容范围，不声称完整复制 Hermes 压缩器。

## 压缩观测

对照 WeKnora frontend/src/views/chat/components/AgentStreamDisplay.vue 的 context_compacted 卡片与 compactionSummaryText（前后 Token、降级与可展开摘要）；Nexus 沿用现有轨迹表格和键盘可选详情。复用 RunTrajectoryRecord.purpose 字符串及 JSON 快照：context_compaction 表示整理操作，context_summary 表示真实摘要请求，assistant 保持旧行为；不改表结构。辅助操作不更新主请求 context_manifest。父操作在执行前持久化，完成后记录 tokens_before/tokens_after（包含定义的发送视图估算）、trigger/target、reason（threshold/provider_overflow/input_budget）、strategy、omitted_messages、degraded_reason 与摘要/摘录。确定性输入拟合也写入操作记录；失败及未缩小情况可识别。摘要请求通过 parent_record_id 关联，保存消息/输出上限及实际 usage；无 usage 时只标估算，仍沿用现有累计记账，父记录不重复累计。独立记录的请求数和缓存分母排除父操作。授权/租约沿用现有 store，读取沿用原 Run 授权与归属；不从未授权 event payload 拼接记录，不为旧运行伪造缺失轨迹。

## 聊天压缩状态事件

CompactionTrace 在持久化操作开始/结束后分别发出可回放的 context.compaction.started/context.compaction.finished，携带 operation_id、turn 以及非敏感状态/估算，不携带正文。操作标识优先使用轨迹 id，独立 store 无轨迹能力时使用进程内生成的 UUID。前端从当前 Run 的有序去重事件维护未结束操作集合；完整回放恢复状态，匹配结束事件撤销，后续 model.started 或 Run 离开活跃状态清理遗留提示。聊天复用轻量状态组件，role=status、aria-atomic，文字「正在整理上下文…」与装饰性 spinner；不替换回答、不改写历史消息、不显示百分比。完成后恢复既有回复流程；失败/取消沿用原错误和终态呈现。

## Hermes 文本工具 Phase-1

依据 context_compressor.py 的 _prune_old_tool_results、_prune_boundary、_walk_tail_budget、_dedupe_tool_results、_pressure_demote_tail、_spared_pending_tool_round 和工具结果 formatter 等价迁移，默认 lean tail 预算按 2.5%窗口、10K/25K、50%阈值和20%窗口保护计算。执行四步中的适用文本步骤：按完整结果内容去重（不再以工具名/参数作为去重条件）；200字符以上旧结果改成确定性一行工具摘要；按 token 尾部保留与8条消息底线/3条压力保留回收；尚未读取的完整并行工具组（含调用参数）在有效输入20%以内时保护，超大组允许压力回收。参数/调用ID/来源字段及存储原文不变，歧义配对在 Nexus 中保持 fail-closed，不猜测归属。ModelMessage 当前只承载文本，没有 Hermes 图片/思考/网关多模态 sidecar，不复制不存在的数据通道；技能正文保留近期引用，降级明确重载标记。保留用户先前取消按轮数裁剪的要求，不引入 lean tail 后续的6轮历史规则或完整 lean 会话重写。工具 formatter 复用适用 Hermes 源码，Nexus 特有工具走通用一行摘要，保留失败/拒绝与原文记录提示。

每次达到压力阈值先真正应用文本工具整理并单独记录，再重算；足够回收即不发付费摘要。摘要应接收整理后的历史，避免原文再次膨胀。工具整理只更新 Run 的模型历史副本，跨 Run 持久原文不改；最终请求拟合共用同一工具规则。轨迹 phase 字段标记 tool/model/history，开始与阶段切换事件传递 phase，聊天显示对应阶段；模型失败后的摘录切换到 history 并记录 fallback_reason。新摘要弃用原因区分 summary_not_smaller、summary_above_budget、summary_output_too_large 等，快照含生成后 Token、接受上限、保护近期量；旧 model_context_exceeded 文案明确原因不详，不能断言工具失败。

Native 的渐进 tool_call 仅为 formatter 解析真实名称/参数，canonical 调用不变；load_skill 采用 Hermes skill_view 的近期保护与重载标记，重载指令映射回真实 load_skill。原文外置指针只保留合法 UUID，通过实际 read_tool_output 恢复，不引入不存在的 session_search。Nexus 缺少 display_kind，未读检测越过紧邻工具批次的用户纠正/参考块，它们不代表助手已读取结果；不改变用户边界。摘要预算预检发现固定/近期量已达到接受上限时，直接本地摘录并标明未调用模型。


## 轨迹正文 Markdown

请求中的全部对话角色、独立用户消息、记忆和压缩摘要，以及工具结果的文本采用现有 documentPreviewMarkdown 安全渲染，延续模型响应正文和助手正文的呈现。TrajectoryValue 增加默认关闭的 markdown 展示属性，开启时递归渲染自然语言字符串；对象和数组保留结构，调用参数不启用该属性；工具定义的名称和参数结构保留原样，说明文本支持 Markdown。复用 WeKnora 聊天 Markdown 的富文本层级，继续通过现有净化器处理不可信 HTML；不修改快照、原文或 API。
