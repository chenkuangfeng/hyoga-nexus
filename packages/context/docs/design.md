# 共享上下文设计

Platform 在短事务中读取获授权的来源，事务外收集外部记忆，提交前复核快照、租约、依赖和水位。Core 的 RequestContextAssembler 产出 RunContextSnapshot。Worker 调用 providers 收集受信插件块，engine.extend_snapshot 将其合并至基础快照，使用相同消息元组启动 Native 或 Codex。插件和步骤扩展不修改历史，空贡献不重复写账本。

| 模块 | 责任 |
| --- | --- |
| engine、providers、assembly | 快照扩展、受限并发收集、工作引用位置 |
| tokens、budgeting、planning | UTF-8 估算、输入输出额度、完整交换切点 |
| history、tool_history、tool_projection、tool_summaries | 可恢复历史与工具结果投影，保留失败和拒绝语义 |
| compaction、summary_text、feedback、trajectory | 摘要生成、来源覆盖、压缩反馈和轨迹 |

共享包不直接访问数据库。压缩使用调用方提供的模型、存储、取消令牌和进度，重试前复核当前来源。Native 的 ContextAssembler 控制每轮工作视图与冻结工具定义。外部 Runtime 保留自己的消息编码、会话恢复和内部执行循环。旧 Native 模块路径导出共享实现，便于已有调用迁移。

授权依据由平台在执行点复核。快照中的来源摘要用于核对内容与诊断，不能授予资源权限。外部记忆只复用匹配提供者代次的已转义片段，不因收集快照而注入本地完整记忆索引。

### 兼容性验证

固定样例和回退演练见 [上下文评估](../../../evals/context-performance/README.md)。回退时先排空执行中的任务，暂停跨 Runtime 切换和外部线程恢复，保留平台授权校验、会话消息、摘要链及线程确认记录。迁移前的 Native 规划器可读取同一平台写入的检查点。恢复当前版本时重新校验来源和同步位置，禁止重放旧 Turn。

## 估算与压缩收益

不可变消息按实例复用 Token 估算。压缩轨迹记录耗时、单次输入估算节省量 saved_estimate、摘要请求消耗 summary_tokens 和两者差值 net_estimate。摘要缺少用量时 summary_cost_estimated 为真。该差值不能换算为费用，下一主请求的压缩反馈按供应商实际输入判定，并保留已报告的读缓存量。
