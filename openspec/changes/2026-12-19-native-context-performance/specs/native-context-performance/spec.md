## ADDED Requirements

### Requirement: 轨迹与缓存计量
Native 主请求 SHALL 按层统计估算值、准备及模型耗时与前缀变化。仅根据已报告的读缓存量和对应总输入统计命中率，缺失信息不得按零命中计入。

#### Scenario: 协议差异
- WHEN Chat、Responses 或 Anthropic 报告缓存
- THEN 前两者以总输入为分母，Anthropic 加入读和写缓存，旧轨迹仍可查看。

### Requirement: 增量读取与授权隔离
系统 SHALL 仅复用仍可见且未变的消息内容，不缓存权限决定。冷热路径必须保持相同顺序、摘要切点、完整工具交换与预算。

#### Scenario: 数据变化
- WHEN 消息回滚、来源撤权、分支或排队状态变化
- THEN 下一次读取遵循当前数据库与授权状态，不能重放旧操作。

### Requirement: 实验门禁
系统 SHALL 比较工具选择、资料位置与协议缓存边界。未验证时保留原默认值，压缩不得突破模型和运行预算。

#### Scenario: 运行中撤权
- WHEN 曾激活的工具不再允许使用
- THEN 各策略均移除失效定义并在调用时拒绝执行。
