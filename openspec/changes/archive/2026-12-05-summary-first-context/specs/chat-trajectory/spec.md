## MODIFIED Requirements

### Requirement: 摘要优先的工具证据承接
模型请求 SHALL 不按工具轮数删除历史。常规自动摘要 SHALL 在通用工具占位替换之前读取所覆盖交换的正文，保留配对与来源；近期结果过大时依赖真实外置引用或明确失败，不以元数据代替唯一证据。最终拟合 SHALL 仅验证完整发送视图。

#### Scenario: 工具结果撑满输入
- WHEN 请求到达阈值
- THEN 使用统一规划器产生摘要并记录真实辅助用量；不存在先工具短摘要后跳过模型摘要的常规路径。

### Requirement: 压缩轨迹阶段诊断
轨迹 SHALL 兼容旧 tool/model/history 阶段。新自动压缩记录 model 阶段，显式本地交接记录 history，最终验证失败记录 budget_validation，不虚构工具整理成功或模型用量。摘要失败与连续填满 SHALL 使用稳定错误分类，不解释为工具执行失败。

#### Scenario: 最终预算验证失败
- WHEN 完整请求仍超过发送预算
- THEN 轨迹记录 budget_validation 失败，不再修改工具正文或虚构摘要用量。
