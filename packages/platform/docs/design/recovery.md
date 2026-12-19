# 压缩恢复与工作检查点

## 压缩续接与工作检查点

`ExecutionPreparer` 重建“有效自动摘要＋切点后的完整授权历史”，以 `runtime:compaction_summary` 标明摘要来源。旧版 Session checkpoint 摘要不能保证覆盖全部历史，因此忽略其切点，从保留的源消息重建；后续自动摘要可重新推进。会话历史不再读取旧工作笔记。自动摘要仍按已有 Session 行锁追加，来源授权及工具执行时授权不变。此逻辑对照本地 Hermes `agent/conversation_compression.py` 的持久续接和 `agent/context_compressor.py` 的历史 handoff 恢复。

### 上下文压缩恢复与检查点

`runs/compaction.py` 维护 `context_compaction_states`，按 Session 与模型/策略哈希隔离，使用版本 CAS 和过期租约限制同时探测；失败冷却从 30 秒递增，最高 900 秒，结构性无收益独立计数。取消、过期源快照不增加故障次数；真实用量连续无效会短暂退避。状态不存凭据或上游错误正文。

`context_summaries.summary_metadata` 保存生成方式、输入覆盖、来源和策略版本。降级检查点不 supersede 成功摘要；`effective_summary` 保留最后有效模型链，`effective_handoff` 选最远的检查点。准备历史时记录基版本到 `ExecutionContext.handoff_id`，读时复核全部覆盖来源；保存锁定 Session，校验水位、基版本、来源归属和授权，拒绝截断。降级还要求投影完整、真实用户依据、全部来源持久且哈希与原文一致；经过工具内容裁剪的投影不能伪装完整原文检查点。后续模型摘要可在相同降级切点生成成功版本。

读取工具复用 `read_conversation`，支持 `session_id=current`，当前会话可读取工具结果但不执行。其他会话仍限本人的用户/助手消息；每次按当前 Run 来源权限过滤，并把返回来源加入依赖清单。单消息按 `offset` 分页，显式返回 `next_offset`，防止长消息尾部无法回查。新迁移为 `a7d3e5f80912`，升级旧数据的元数据默认为空；不重写原消息和已有成功摘要。

### 摘要优先请求与外置来源恢复

`messages.runtime_metadata` 增加可选 `tool_output_id` 与 `output_complete`，由宿主网关结果写入；旧行缺失字段保持兼容，不需要数据库迁移。`tool_outputs` 仍以 Run 和 invocation 归属保存公开正文，最多 200000 字符，`size_chars` 是原始长度，实际保存长度不足须明确提示；不声称保存工具内部未公开数据。

`read_conversation` 接受 sequence 或 message_id，当前会话中选定的工具消息可回读对应外置正文，offset 作用于正文，返回 next_offset；不会展开邻近结果。先验证消息所属会话/空间/所有者和历史来源权限，再验证 output 与来源 Run、tenant、调用 operation_id 匹配。旧正文标记仅兼容定位，不能授权；错误引用不返回外部正文。`read_tool_output` 仍仅访问当前 Run。其他会话和 stateless MCP 阅读范围不扩大。每次原文回读记录审计和来源依赖。

摘要继续使用 context_summaries 追加链、through_sequence、watermark 与 CAS 单探测；原生自动摘要发布失败不采用候选，也不生成替代性的降级检查点。已有降级记录兼容读取。native_run_states.progress 保存压缩后大小与快速填满计数，无新事实表或索引服务。轨迹校验失败标明 budget_validation，辅助用量仍独立留账。

## 压缩轨迹与事件

轨迹存储复用 `RunTrajectoryRecord` 的 purpose 与 JSON 快照，支持 assistant、context_summary、context_compaction。`start_trajectory_record` 仅允许这三类写入，辅助操作不改变主请求的 context_manifest。摘要请求通过 parent_record_id 关联父操作，读写权限、Run 归属和 worker 租约沿用现有接口。已有 `/runs/{run_id}/trajectory` 返回三类记录，父操作 usage 为空、run_total_tokens 是同一累计账本快照，客户端必须区分操作数和模型请求数。

`context.compaction.started` 与 `context.compaction.finished` 作为普通持久 RunEvent 使用已有授权、sequence 和 SSE 续读机制；operation_id 对应压缩轨迹 id（没有轨迹端口的独立 runtime 使用 UUID）。事件不携带历史正文，不改变 Run 状态或摘要用量。

上下文整理的 JSON 快照/事件包含 phase、model_called 与摘要接受诊断；phase 变更通过同一 Run 的持久事件回放。数据仍使用现有 JSON 与 purpose，不改变调用记录原文和读权限；有效返回但未被采用的摘要请求保存 accepted=false 和 discard_reason，实际用量保持独立累计。
