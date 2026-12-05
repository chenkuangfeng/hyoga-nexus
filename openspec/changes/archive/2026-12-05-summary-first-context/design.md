# 设计

## 参考源码
- Pi 800bd827：agent-session 的 prepareNextTurn → compaction → appendCompaction → buildSessionContext；压缩失败不发布检查点，溢出一次恢复。
- Codex 3ce8141：compact.rs / compact_remote_v2.rs，统一有效历史安装和来源保留；不引入原生加密状态。
- Deep Agents ad1559a：summarization.py / _overflow_clip.py，大结果外置恢复和有界重试。
- OpenCode 99d2442：compaction.ts / recent-text.ts，仅采用工作交接格式，不复制近期工具文本截断与后台预摘要。
- Gemini CLI 8ba1fdb：chatCompressionService.ts / toolOutputMaskingService.ts，材料优先、整体预算与最小回收思想；不复制二次检查成本。
- Claude Code：官方 how-claude-code-works / troubleshooting 确认连续填满保护，内部算法未公开；本项目采用可测试的三次连续快速填满门槛。

## 执行
工具批次后一次 prepare：装配 working/step/hint，按完整请求预算选择源历史的闭合交换，生成摘要，校验并以同一授权快照发布，重建最终请求；只验证的 fit 不再修改正文。正常触发和供应商恢复共用 prepare；溢出仅恢复一次。辅助上下文占用从源历史可用预算扣除，摘要消耗后重新核算 Run 累计余额。不通过摘要处理工作锚点、step provider、最终提示等宿主临时内容。

常规模型摘要失败保留既有源历史和检查点并抛出稳定原因；原显式 summarize_context=false 本地摘录保持。生产存储拒绝候选时不得采用该候选。辅助模型/主模型共用超时、取消、授权、尝试和用量约束。

## 来源
ModelMessage/ToolResult 追加 tool_output_id/output_complete；字段仅由网关填充，通过普通和审批恢复追加进入 messages.runtime_metadata，再由历史装配恢复。不改变供应商消息角色或发送额外结构。tool_outputs 表沿用；原始长度与保存长度不同须告知未保存部分。read_tool_output 仍限当前 Run。read_conversation 新增可选 message_id（sequence 兼容），在授权的当前会话历史消息上解析关联输出并分页；引用必须匹配来源 Run、租户、调用 operation_id。旧标记只作受同等校验的兼容定位，不自动相信任意工具正文。禁止借引用跨空间或跨未授权来源读取。

## 状态与兼容
现有 context_summaries 链和 context_compaction_states CAS/冷却继续使用，不新增表。native_run_states.progress 保存压缩后大小、回合、快速填满次数，三次在两回合内再次达到阈值时停止付费压缩并报告 context_compaction_thrashing；新用户纠正重置该计数。实际发送和轨迹基于同一 prepare 结果。

## 验证
专项覆盖多工具事实综合、未读批次、失败/过期不发布、输入无隐式裁剪、摘要用量后额度、超限一次恢复、反复填满、消息定位、历史外置正文分页、旧标记关联校验、权限/跨 Run 隔离和审批恢复来源字段。供应商质量需真实授权模型，合成测试不代替实测。

## 输出截断恢复

摘要目标长度与请求生成额度分开处理。第一次因 length/max_tokens/max_output_tokens/incomplete 结束时，第二次仍要求更简短的交接，但输出预留至少尝试增加到上次实际额度的两倍，受当前路由输出上限、Run 配置与模型窗口一半约束；相应减少摘要输入投影。缺少 done 协议终态不视为已证明命中输出额度，不盲目扩容。最多两次生成、完整性/来源/计费/取消规则不变。轨迹保存实际摘要输入、窗口、配置输出上限、模型输出上限、目标和协议完成状态，避免将摘要字符容量误认为请求输出额度。

## 短目标与首次生成余量

目标295/591是交接文本的软篇幅，不能据此把首次生成硬限额锁定为590/1182。首次生成增加有界基准余量 min(2048, window/4)，仍受配置/路由输出上限、窗口一半和Run剩余Token一半约束；与2×目标、长度恢复余量取较大值后应用上限。未使用的额度不计作实际用量。目标前历史序列化估算与可接受摘要空间写入轨迹，便于解释具体目标的由来；实际投影输入仍在容量内，源覆盖省略明确记录。
