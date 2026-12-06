# 空间独立运行配置

### Requirement: 空间七项默认
空间owner/admin SHALL独立读取和CAS保存完整七项默认：max_rounds、max_tokens、max_output_tokens、max_seconds、compaction_threshold_percent、model_timeout_seconds、model_retries。新空间SHALL初始化独立默认，其他空间及平台身份SHALL NOT影响或绕过本空间权限。系统SHALL NOT提供平台运行配置接口、表、菜单、硬上限或企业继承层。

#### Scenario: 保存与隔离
- WHEN 当前空间管理员提交合法完整配置与匹配版本
- THEN 只更新本空间版本和审计；旧版本返回409，未知/缺失/非有限/类型错误字段拒绝（历史存量缺少比例时读取为 80），外空间与普通成员访问拒绝

### Requirement: 五项智能体覆盖与冻结
智能体SHALL仅覆盖前五项预算，超时和重试SHALL由空间统一管理。Run提交SHALL冻结生效配置与runtime_space_policy_version，已有Run及幂等重放不重新解析。个人偏好SHALL NOT复制受管运行字段。模型窗口SHALL仅来自模型配置。

#### Scenario: 修改空间默认
- WHEN Run提交后空间默认更新
- THEN 已有Run沿用快照，新Run按空间默认和智能体五项覆盖解析；不应用平台上限

### Requirement: 精简配置界面
空间信息运行配置tab SHALL直接编辑七项默认，智能体默认跟随空间并可覆盖五项、可选择摘要模型。界面SHALL保留加载/无权限/保存错误/冲突、切换空间及卸载的异步隔离，SHALL NOT出现平台继承或工具长度参数。

#### Scenario: 空间切换或撤销权限
- WHEN 请求尚未完成时切换空间或当前角色变成无权角色
- THEN 清除原配置，忽略迟到响应，不允许旧保存结果污染新空间

### Requirement: 分钟配置与可解释运行失败
界面 MUST 以分钟配置 Run 活跃执行时长，未设置时默认 10 分钟，内部使用秒字段；各运行字段 MUST 说明用途和计数语义。

#### Scenario: 输入 10 分钟
- WHEN 管理员将默认值设为 10 分钟
- THEN 保存为 600 秒，再次打开显示 10 分钟，旧的 120 秒显式值显示 2 分钟

#### Scenario: Run 活跃时长耗尽
- WHEN 总活跃执行时长达到预算
- THEN 错误码保持 budget_exhausted，错误说明指出活跃时长耗尽并展示实际用时与上限，而非只显示错误码

#### Scenario: 中断与历史回放
- WHEN Worker 关闭、租约失效或心跳监测失败造成中断
- THEN 运行记录与终态事件保存受控的具体中断原因，实时和历史聊天展示相同可读说明，且不回显原始异常

#### Scenario: 内部操作提前超时
- WHEN 某个内部操作超时但 Run 活跃截止器尚未到期，或模型供应商提前报告超时
- THEN 不虚报 Run 时间预算耗尽，也不编造已经等待到配置上限；保留受控分类和排查指引

#### Scenario: 在生成任何助手消息前失败
- WHEN 最新或历史 Run 只有用户消息，没有助手输出便已失败
- THEN 会话仍显示一次失败原因，位于该 Run 最后一条用户消息之后，不借用其他 Run 的诊断

### Requirement: 发布JSON的当前执行投影
新Run SHALL只投影五项可覆盖预算、memory/generation和NativePolicy当前声明的可编辑字段，然后应用空间七项默认；不得将整份发布JSON作为构造参数转发。已删除字段SHALL不进入快照、不选择旧算法；原发布记录与哈希保持不可变。草稿写入仍拒绝退休字段。现行字段值非法或配置对象结构错误SHALL返回受控invalid_configuration(422)，不回显异常值，不产生部分Run/消息/Outbox/事件。

#### Scenario: 已发布版本含empty_retries
- WHEN 原会话固定的发布版本包含empty_retries等已删除字段
- THEN 新请求按当前契约投影后成功提交和执行，保留有效功能设置及空间所有权，不要求仅因已删除字段重新发布

#### Scenario: 已发布现行字段损坏
- WHEN enabled_tools类型非法或max_rounds不是有效数值
- THEN API返回受控422并回滚提交，不抛未处理TypeError或泄漏原始值

### Requirement: 上下文压缩触发比例

系统 SHALL 允许空间管理员配置 1–100 的整数百分比，默认 80。智能体 SHALL 可单独覆盖或继承。新 Run SHALL 冻结实际比例，旧快照缺省 SHALL 使用 80。Native SHALL 按预留输出后的计划输入窗口乘以该比例判断压缩，并继续执行请求预算限制。

#### Scenario: 智能体覆盖空间比例

- WHEN 空间配置 80%，智能体配置 70%，窗口为 128000 且最大生成上限为 20000
- THEN 新 Run 的比例阈值为 75600 个估算输入 Token，清除覆盖后提交的新 Run 使用 86400。
