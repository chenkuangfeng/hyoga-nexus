# 智能体、运行配置与能力选择

## 智能体渠道与 MCP 连接

`/platform/agents/:agentId/channels` 的 IM/embed 标签替代旧集成页；旧链接保留智能体 ID 并迁移到新地址，未指定智能体时进入列表。页面读取服务端的 `can_maintain` 与 `ownership`，只向维护者提供渠道操作。共享的 `core/src/components/IMChannelPanel.vue` 通过 `core/src/api/enterprise-connections.ts` 调用 Nexus 渠道接口：个人微信受企业外部渠道策略限制，企业自建应用从具有 `org:manage` 的配置列表中按智能体、用途和启用状态筛选；没有可选配置时提示联系管理员。企微机器人和 QQ 尚未核验，保持不可创建。二维码内容由 TDesign 在本地编码，不发送给第三方二维码服务；关闭、身份变化和卸载均终止轮询，过期响应不能回写。

账户设置的 `mcp-endpoints` 页面替代旧 MCP 服务集成页，提供只读连接地址和依据 `tools:manage` 授权的创建、编辑、停用、删除、令牌轮换及吊销。知识库用可读名称选择，提交稳定 ID；空知识库范围遵循后端“全部可读库”的含义。工具选项与服务端只读工具白名单保持一致。创建或轮换返回的令牌只保存在当前弹窗内存中，关闭、离开设置、身份变化或卸载时清空；元数据列表不接收令牌字段。所有异步响应和确认操作均校验当前作用域。

当前 MCP endpoint 仍是企业资源，并非个人专属令牌；不支持个人令牌签发。embed 标签明确提示后端尚未接入，不创建虚假渠道。独立嵌入客户端保留，不能视作渠道后端已经完成。历史消息中的浏览器工具结果和任务展示继续保留。

### 企业智能体编辑器复用

完整 Nexus 编辑器、技能面板及表单纯函数位于 `core/src/components/agent-editor/`；头像、模型选项和推理档位辅助同属 core。工作台原辅助函数路径只做兼容转导，避免重复实现。页面各自拥有导航与目录，core 不导入应用；编辑器通过 `open-model-settings` 事件交回导航。`creationScope` 缺省为个人，企业创建走原管理接口。企业 DTO 和知识库候选在 `core/src/api/enterprise-agents.ts` 运行时校验。

编辑器使用请求代次隔离可见性、目标、企业及卸载，保存固定请求企业，写草稿后再次核对代次才发布。发布失败保留 draft ID；目录刷新不卸载编辑器。后台目录仅展示原 API 的可见企业记录，归档与角色使用授权沿用服务端契约。完整管理资源目录、独立恢复、部门/成员分配和真实 API 端到端验收尚未完成。

## 空间运行配置与智能体继承

「空间信息」的EnterpriseSpacePage运行配置tab由owner/admin维护本空间七项默认，直接编辑完整值，无平台层、硬上限或恢复继承按钮；保存时校验字段与版本，切换空间立即清空并作废旧请求。智能体编辑器提供五项预算覆盖与可选摘要模型，其中压缩触发比例使用整数百分比，留空继承空间默认。模型配置另提供“每回合工作记忆”开关：新建时读取个人 Native 默认值，开启时不写入该键，关闭时保存 `budgets.behavior.working_memory=false`；该开关不随“跟随空间运行配置”隐藏，空间运行配置不包含该字段。

布局参考本地 WeKnora `frontend/src/views/settings/TenantInfo.vue` 的信息行、`AgentEditorModal.vue` 的运行数字字段，沿用既有 Nexus TDesign tabs/表单与窄屏换行。没有跨应用导入；API 类型位于 core，六语言共享 runtimeSettings 消息补齐空间文案。

摘要模型为空时使用主模型。切换继承保留工具、技能、生成参数和资源绑定。

### Codex 基础指令与运行限制

个人与企业共用编辑器，沿用 WeKnora `frontend/src/views/agent/AgentEditorModal.vue` 的模式单选与条件展示。基础指令采用带说明的原生、自定义卡片，窄屏自动换行，保留跟随部署与精简选项。运行限制折叠展示，已有覆盖时展开。具体保存语义见 [Codex 规格](../../../../openspec/specs/codex-runtime-adapter/spec.md)。

### Codex 工具与技能选择

个人与企业编辑器沿用 WeKnora `frontend/src/views/agent/AgentEditorModal.vue` 的禁用卡片和原因提示。选择 Codex 时保留所有入口与卡片，按只读 MCP 白名单、技能执行方式、能力标识和工具依赖限制开关与批量操作。Codex 接管的沙箱依赖和 `run_skill` 不作为平台工具自动绑定。导航计数和预览仅包含兼容选择。

切换运行时保留草稿。基本信息列出冲突绑定，用户可明确移除后保存，或切回 Native。技能目录仅描述当前版本，已固定的旧版可解除绑定，禁止升级至不兼容版本。保存时服务端复核实际版本。

新建时仅 Native 预选用户偏好中的可用工具。切换运行时保留手动选择和已有绑定，加载目录不自动勾选技能。Codex 显示基础指令模式、MCP 配置、严格隔离及平台只读和逐次审批来源。只读访问关闭灰度写工具，保留冲突项供用户处理。

## 智能体能力与个人技能

公开工具开关统一切换当前可绑定能力，`skill` 开关聚合技能检索、加载与个人技能草稿创建、编辑、保存权限，历史部分授权在未主动切换前保持原状。技能绑定自动补齐读取依赖，脚本权限单独检查；历史已导入的系统 `skill-creator` 从目录与表单隐藏，同名空间技能仍只使用自身声明的依赖。Codex 通过服务端目录识别允许的平台回调。个人技能面板用目标智能体控制启用状态，用来源智能体定位草稿和历史版本。预览可选。保存使用已预览的摘要，未预览时自动取得摘要。

### 智能体公开工具目录

工作台个人智能体和企业编辑器共用 `NexusAgentEditorModal`。GET agent-tools 的 catalog_version 为 2 时，public_tools 提供公开名称、层级与动作，internal_operations 仅图片分析作为扩展卡片展示，不计入模型公开工具数，tools 保留原始授权项。公开入口开关只操作对应的可选子项，部分选择不自动补齐。新建时应用 default_tools，编辑时恢复实际绑定。Codex 展示平台接入入口 nexus.toolbox。企业工具目录按同一映射统一启停。智能体卡片 public_tool_count 表示配置入口数，运行时还受部署、场景和实时授权过滤。

### 智能体运行时表单

共享编辑器沿用 WeKnora `views/agent/AgentEditorModal.vue` 的强调行、左右分栏和窄屏纵排。基本信息使用 Native / Codex 分段选择，说明随选择更新。Codex 参数逐行展示，部署强制项锁定。切换时保留未保存的输入，保存 Native 时移除 Codex 覆盖。

## 个人 IM 连接与账号绑定

个人设置 `IMConnections.vue` 通过共享 `IMConnectionManager.vue` 展示企业机器人和我的机器人，从有使用权的已发布智能体中选择目标；`AgentChannels.vue` 通过 `IMChannelPanel.vue` 提供同样的个人接入入口。平台凭据仅保留在表单内存，切换账号、智能体与卸载时清空；微信过期重绑、一次性认领码和飞书回调地址分别显示。界面参考固定版本 WeKnora `frontend/src/components/IMChannelPanel.vue` 的卡片和配置反馈，适配 Nexus 本人权限、文字私聊与现有 TDesign 面板。配置边界见 [IM 接入说明](../../../../packages/connectors/docs/setup.md)。

IM 新建平台按个人（微信、QQ、Telegram）与企业（企业微信、钉钉、飞书、Lark、Slack、Mattermost、云之家）互斥展示；旧连接编辑保留已选平台以兼容历史。企业页说明列出接入渠道及员工绑定流程；个人 IM 的企业机器人、我的机器人区域使用普通段落说明。智能体选择、占位、分组说明和筛选补齐六语言，删除编辑密钥信息框，密钥不回显和空白保留规则不变。四步抽屉继续沿用 WeKnora 固定版本的 `IMChannelPanel.vue`；从普通新增入口必须显式选择智能体，已有筛选或智能体页面可带入选择。

个人 IM 账号绑定沿用 WeKnora `IMChannelPanel.vue` 的平台图标和渠道卡片，将本人绑定操作独立成卡片底部操作区。Nexus 特有的认领流程使用 `IMAccountBindingDialog.vue`：展示机器人与目标智能体、可选择复制的绑定码、按用户语言格式化的有效期和编号私聊步骤，普通文字说明隐私与成功条件。复制复用公共 clipboard 工具并在弹窗内反馈；父组件负责领取中加载、重复操作保护和账号/租户切换后的旧响应隔离。弹窗宽度随视口收缩，使用语义色适配深浅主题；关闭即清除页面中的绑定码。绑定 API 与验证方式保持不变。
