### ADDED Requirements

#### Requirement: 个人对话显示偏好
用户 SHALL 在个人设置→常规设置→对话显示选择 new/all/verbose/off 四种模式及 friendly_tool_labels、auto_collapse。默认 new/true/true。偏好 SHALL 按账号服务端持久化，部分更新保留其他字段，非法值和未知字段拒绝。

#### Scenario: 会话使用个人偏好
工具过程选项 SHALL 只在个人设置中显示。运行期间工具链底部 SHALL 展示实际正在运行的工具及可用的公开进展，隐藏模式下保持工具细节隐藏。展开的交互正文和公开进展 SHALL 自然换行并完整显示。

#### Requirement: 可读且紧凑的时间线
简洁模式 SHALL 合并连续同名普通调用并显示次数；失败、审批和提问 SHALL 始终保留，不跨这些节点合并。完整模式显示所有调用，调试模式追加可用的原始调用信息，隐藏模式保留必要交互和错误。控制事件和空内容 SHALL 不产生空白节点。完成折叠 SHALL 遵循偏好，错误和交互不因自动折叠而隐藏。友好名称 SHALL 使用现有翻译，英文原名保留用于诊断；原始事件和轨迹 SHALL 不变。
