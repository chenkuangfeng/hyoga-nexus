# 设计草案

## 1. 公开目录与操作权限

以 `packages/core/src/nexus_core/native/policy.py` 的 BUILTIN_TOOL_NAMES 及 `packages/tools/src/nexus_tools/compact.py` 为迁移基线。下表覆盖全部 38 个操作，每个旧名只有一个迁移去向。保留细粒度权限、风险、审计和参数校验，用户按工具或技能管理，操作权限在对应详情中维护。

| 原编号 | 旧操作 | 迁移去向 |
| --- | --- | --- |
| 02 | read_file、read_tool_output | read_file 按路径或输出句柄读取 |
| 01 | write_file、edit_file、ask_user、web_search、web_fetch | 同名基础入口 |
| 03 | bash、job_start、job_wait、job_cancel | shell 的 run、start、wait、cancel |
| 04 | list_files、search_files | 有权限的 shell 或只读 read_file 检索 |
| 05、06 | load_skill、read_skill_file、search_skills、run_skill | skill 的 load、read、search、run |
| 08 | todo、save_checkpoint | Runtime 状态与检查点服务 |
| 09 | manage_skill、save_skill、rollback_skill | skill-creator |
| 10 | search_knowledge、list_documents、read_document、find_chunks、document_outline、query_knowledge_graph | knowledge |
| 11 | read_memory、search_memory、propose_memory_draft、consolidate_memory | memory |
| 12 | search_conversations、read_conversation | conversation-history |
| 13 | schedule_list、schedule_manage | schedule |
| 14 | analyze_image | 原生视觉或已授权的内部视觉服务 |
| 15 | delegate_task | 独立的按需委派扩展 |

07 的 tool_search、tool_describe、tool_call、tool_batch 属于旧桥接协议，不在 38 项内。移除新运行的常驻桥接定义，禁止通过旧桥直接执行隐藏操作。

## 2. 调用与授权

- 平台以公开目录、授权操作集合和运行时支持情况生成同一份有效能力视图。模型请求、编辑器、工具箱各按取用目的呈现。目录不发送未授权资源名称、正文或凭据。
- Native 的 skill 支持 search、load、read、run。旧 name、path、query 参数可无歧义推断时继续接受。执行必须明确指定 run。加载授权版本后，仅给出该技能可用的动作及参数约束，按本轮预算裁剪。加载动作不扩大授权。
- run 只接受两类目标。一类为已发布技能版本中的脚本相对路径，另一类为平台登记的系统技能动作。两类目标互斥。平台以受信来源、技能 ID、版本和动作匹配固定处理器，禁止任意函数名、服务地址或宿主命令。个人技能冒用同名、伪造 frontmatter、路径穿越均拒绝。纯文本技能只需加载。
- 示例为 `{"action":"run","name":"knowledge","operation":"search","args":{"query":"报销"}}`。宿主解析已加载版本和用户范围，校验动作参数、资源权限、审批及配额。结果返回原有引用和来源依赖。模型不能指定身份覆盖调用者。
- Codex 只读查询复用受限 MCP。写入和脚本复用验证过的动态回调，逐次审批并核对摘要。CLI 本身的能力由适配器单列。未支持的动作给出原因，不自动转交 shell 或切换运行时。
- 每次执行重新检查主体、租户、智能体、组开关、技能授权、操作许可、目标资源和部署状态。权限取交集。审批绑定版本、动作、规范参数和目标，变更后失效。危险操作禁止记忆放行。外部副作用有幂等号和回执，结果未知时不自动重放。审计记录公开入口、实际动作、版本、决策及结果，敏感内容脱敏。
- 终端已有的文件读取范围不能因检索而扩大。沙箱不注入平台访问令牌。对无法由终端策略保证的限制，禁用相应终端能力并展示原因。脚本禁用时不可借技能调度器回退到终端。

## 3. 界面与 API

现有 `apps/api/src/nexus_api/http/agent_editor.py` 的 GET /agent-tools 路由直接输出 builtin_catalog。拟提供版本化目录响应，将公开工具、可用操作、技能依赖、扩展、运行时来源、禁用原因和实际授权分别表达。新客户端读写公开标识与受限子操作，后端始终复核。旧客户端通过兼容读写层处理，不能因缺字段覆盖未编辑的授权。

工具箱 NexusToolboxTools、NexusToolboxSkills 和工作台、企业端共用的 NexusAgentEditorModal 使用相同数据。高级设置仅展现操作范围与风险。区分已启用、缺权限、环境不可用、运行时不支持、待审批。新增技能时显示依赖差异，允许取消。保留「我的技能」来源与目标、草稿预览、历史、归档和共享审核。运行轨迹按轮显示实际模型工具和触发的内部动作，区分可配置数、可用数和实际发送数。

## 4. 迁移、验证与回退

1. 预检旧绑定、空间禁用名单、用户默认、行为阈值、技能 tools 声明、老别名和在途审批。以旧配置导出可回滚快照，报告未知名、冲突、缺失版本与潜在扩权。不得静默丢弃或自动开放缺失权限。
2. 先发布兼容读取和受信系统技能，再按空间灰度目录与写入。映射幂等，保留来源、版本和操作子集。例如仅有知识检索权限的用户迁移后不能读取全文。已有技能包只在解析时转换依赖，不改不可变内容。未就绪时维持旧路径或明确阻断该项。
3. 新运行固定目录协议和版本摘要。原运行按原协议恢复，仍要复核撤权。0、2500、自定义阈值均测试新运行和恢复。新协议移除旧桥入口，不从请求中的任意旧名恢复权限。
4. 核对迁移前后的权限差集、实际发出的模型请求、审批记录和浏览器交互。出现扩权或重复副作用即停止灰度，回退目录和绑定映射，保留新增技能版本、草稿、操作回执和审计。回退不得恢复已撤销的权限。
