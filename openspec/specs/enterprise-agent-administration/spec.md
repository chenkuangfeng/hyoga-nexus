# 企业智能体管理

## Requirements

### Requirement: 企业智能体管理复用完整编辑器
管理应用 SHALL 按当前企业服务端 `enterprise_agents:manage` 提供企业智能体列表、创建、编辑和归档入口。列表 SHALL 说明既有可见性过滤，不混入个人资源。两应用 SHALL 复用 core 完整编辑器，缺省个人创建保持原行为，企业创建 SHALL 使用既有管理接口。

智能体不再区分草稿与发布版本（已移除 `agent_versions`、`agent_draft_bindings`、`/publish` 端点与 `agents:publish` 权限）。智能体配置（`runtime_type`、`instructions`、`model_profile_id`、`budgets`）直接保存在 `agents` 表，资源绑定直接保存在 `agent_resource_bindings(agent_id, ...)`，状态仅限 `active` 与 `archived`。创建与编辑在同一事务内完成全部运行时策略、模型授权、凭据、绑定与范围校验并立即生效；会话、预热（`POST /tenants/{tenant_id}/agents/{agent_id}/prepare`）、工具审批与定时任务均直接引用 `agent_id`。

#### Scenario: 企业创建后再次保存走原地更新
- **WHEN** 管理员保存新创建的企业智能体后再次修改保存
- **THEN** 编辑器保留同一智能体记录并调用更新接口，不创建重复资源

#### Scenario: 切换企业时旧写入返回
- **WHEN** 企业或身份变化、权限失效或卸载后旧保存请求返回
- **THEN** 旧结果不得覆盖当前表单或触发成功提示

#### Scenario: 企业知识库绑定与归档
- **WHEN** 维护企业智能体
- **THEN** 候选仅展示有权读取的企业库，保留未列出的既有绑定并由服务端校验最终范围；归档前说明停止新运行、已有会话保留和恢复入口不可用

### Requirement: 工具中文展示与父子开关

工具管理和共享智能体编辑器 SHALL 在中文环境展示内置工具中文名称和描述，稳定工具标识 SHALL 保持。每组总开关 SHALL 位于工具子列表上方，切换后同步可维护子项；子项独立切换 SHALL 反馈部分启用及组状态。智能体开关 SHALL 同时保存组配置与绑定，部署门控、空间停用和基础执行能力 SHALL 不被绕过。

#### Scenario: 批量开关
- **WHEN** 用户打开或关闭分组总开关
- **THEN** 本组可维护工具的开关同步变化，其他组状态保留

#### Scenario: 批量失败与企业切换
- **WHEN** 企业工具批量维护部分失败或企业上下文变化
- **THEN** 停止后续旧请求，失败显示服务端实际状态并允许重试
