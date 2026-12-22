## MODIFIED Requirements

### Requirement: 精简技能目录提示词
Native 系统提示词中的技能目录段 SHALL 采用无参数冗余的触发规则与可用技能列表（智能体显式绑定技能优先于个人私有技能），不重复公开工具的参数调用语法。

#### Scenario: 渲染可用技能索引
- **WHEN** Native 运行存在已授权的可用技能
- **THEN** 输出 `## Skills` 触发与优先级原则及 `### Available skills` 列表（开启搜索且可用技能超过 5 项时内联前 5 项）；仅在列表实际发生截断且开启搜索时注明已展示数量并提示通过 skill 工具的 search 动作查询其余可见技能，完整列出时不附加部分列表提示；无可用技能时不注入该块。

### Requirement: 公开工具外置与历史回查提示对齐
启用 v2 公开工具协议时，宿主生成的外置结果预览与压缩摘要回查指引 MUST 使用当前模型可见的公开工具名与动作参数。

#### Scenario: 外置工具结果与摘要回查
- **WHEN** v2 公开工具运行发生超预算输出外置或生成历史压缩摘要且具备对应读取权限
- **THEN** 外置标记提示调用 `read(mode="output", handle=..., offset=0)`，摘要信封提示调用 `history(action="read", session_id="current", message_id=...)`；读取器自身输出不再次外置。
