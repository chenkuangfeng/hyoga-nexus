# 设计

聊天页顶部仅显示靠左的三个标签，会话头部标题和快捷操作从该页移除。轨迹活动步骤由持久化会话消息及工具结果构成，不读取 RunEvent；独立模型请求记录用于把请求/响应快照和用量关联到具体助手消息或工具调用。Runtime 在请求发出前保存模型输入和工具目录快照，请求结束后按同一记录 ID 补写输出、供应商 usage、状态和 Run 累计 token；记录只允许从 running 转为一个终态。开始和结束写入都校验 Run 租约。API 先使用现有 Run 授权再读取记录。前端按消息步骤展示紧凑列表，选中活动后按五类详情约定展示；工具不附带关联请求列表。当前正在执行的 Run 通过轻量轮询读取新记录，完成后停止轮询。历史 Run 即使没有新表记录，仍显示持久化消息步骤，不从事件推测伪请求详情。

实现参考 DeepSeek Harness `packages/client/ui-trajectory/src/client/TrajectoryTable.tsx` 的两列事件/内容表、可键盘选择的记录行与点击检查器，以及 `trajectory-record.ts` 的类型化记录详情。Nexus 使用持久化消息/工具结果作为步骤，并以数据库模型请求快照补充对应请求信息，不将 RunEvent 直接投影为轨迹行；不复制参考项目的完整虚拟化时间轴。

活动行使用会话已持久化的 `MessageRecord` 呈现用户与助手文本，工具结果以 opaque call ID 与模型响应快照中的调用配对；Run 轮次用于展示，不用于调用归属，因恢复执行后轮次不会从 1 重新开始。消息接口仅返回 assistant 消息内的调用 ID，不额外暴露整份 `runtime_metadata`。模型请求 usage 仅在独立请求行列账，助手文本保留关联快照；顶部缓存命中卡片汇总 `usage.cache_read`，仅当输入用量有效时计算占比。模型请求计数仍按独立轨迹表记录计算。

模型请求快照中含 `<user_memory>` 内容时，额外展示记忆活动，覆盖 system 消息中的常驻画像以及 user 消息中的按需召回。这是本 Run 的模型上下文组成部分，不代表模型调用了 `read_memory` 工具；显式记忆工具仍作为普通工具活动显示。相同的记忆块在同一 Run 的多个模型请求中去重，列表仍以请求快照为依据，不读取 RunEvent。

列表先按会话中 Run 的最近活动时间倒序分组，但不显示独立的 Run ID 数据行；Run 边界通过用户输入行上的 1px 中性色细线标出。每条用户输入作为可折叠活动分组标题，子活动使用缩进和中性层级线；用户输入分组按时间倒序展示，每个分组内的活动按时间正序展示。未选中活动时列表铺满可用空间，选择单条消息或工具活动后，右侧按五类活动约定显示正文或单次工具结果；模型请求和助手仅有请求信息/响应信息两个标签。表格列固定为活动、内容、日期时间、Token；用户输入分组行和步骤行显示本地日期时间；数据行高 30px，字号适当增大；用单行省略控制长文本，列表固定在面板可用高度并在内部滚动，Token 列在数据可用时标明实际值或估算值，详情检查器继续提供完整正文。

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

模型请求唯一使用 request/response/definitions 三个标签，默认 request，顺序固定。纯展示投影按快照消息顺序生成 conversation/call/result 内容段，assistant 消息的工具调用即使无文本也单独显示；按相同请求中的 call id 关联结果工具名，无法关联时不猜测。响应仅投影 text 和 tool_calls 为返回结果/工具调用两块，错误码独立显示。工具定义在末尾标签展示名称、说明和参数 schema 的字段树，不在请求消息内混入。

只读 TrajectoryValue 将对象呈现为字段列表、数组呈现为有序列表、标量/无效参数呈现原文，不 JSON.stringify 整个请求/响应或隐藏嵌套字段；真实对话文本仍按原文显示，工具内容中的对象/数组文本可解析为只读字段。不使用 v-html，不执行工具数据。助手仅显示 MessageRecord 的回复正文，移除基于文本匹配模型请求的展示关联。交互沿用现有 TDesign 标签按钮与键盘导航，字段分区参考 WeKnora tool-results/ResultRow.vue。
