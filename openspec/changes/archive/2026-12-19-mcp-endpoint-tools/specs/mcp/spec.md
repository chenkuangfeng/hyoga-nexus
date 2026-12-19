## ADDED Requirements

### Requirement: 长期端点统一只读入口
长期端点 SHALL 支持 knowledge、web_search、web_fetch、skill、memory、history，保留旧白名单名称，Run 令牌维持原协议。

#### Scenario: 发现与调用
- **WHEN** 客户端发现并调用统一入口
- **THEN** 只返回已发布工具，校验只读动作和参数，再按原主体和知识库范围调度，拒绝写入与未授权旧名。
