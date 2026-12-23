# Native 工具、反馈与模型说明

## 工具反馈与程序化调用

搜索支持 include_schema 直接返回命中 schema。渐进目录存在安全只读工具时额外提供 tool_batch，最多十步、前序公共结果引用及最终字段投影；逐步授权和审计，不执行任意代码或绕过输出外置。详见 [工具反馈与只读流水线](../tool-pipelines.md)。

`read_conversation` 可用 `session_id=current` 回查当前会话的授权原文和工具结果，来源仍加入当前 Run 的上下文授权依赖，不能重放工具。其他会话继续遵守本人、同空间和来源授权约束。`offset` 仅作用于指定消息序号，工具文本明确提供 `next_offset`，单页和单条长度限制保持。

Native 普通和审批恢复先保存完整公开结果；请求装配需要外置时，平台验证活跃 Run/worker 租约、成员、消息归属、内容和工具调用来源，幂等写入 tool_outputs，并仅更新 messages 的 tool_output_id/output_complete 元数据，不改写正文。tool_invocations 仍保存调用状态与至多4000字符的执行摘录，不是完整结果仓库。子任务通过父 Run 的完成调用和公开输出前缀验证来源，不将子任务消息混入父会话。不信任处理器自报引用；读取工具结果不再次外置。超过宿主保存上限明确不完整，未绑定读取器的超预算正文明确失败。`read_conversation` 可用 message_id（摘要中的 source_id）替代 sequence；当前会话选中工具消息时，通过平台验证其关联调用后读取外置保存正文，offset/next_offset 分页。其他 Run 的直接 read_tool_output 仍拒绝；其他会话不扩展工具正文范围。

## Native 公开工具

Native 主会话与委派子智能体统一使用 `public.py`，目录由 `nexus_core.native.public_tools` 维护，不保留旧多版本网关切换分支。六组基础能力包括 read、write/edit、shell、grep/glob、plan、skill。按需候选为 web_search、web_fetch、ask_user、task、memory、history、knowledge、schedule，MCP 扩展另计。独立首轮问候省略工具和技能目录。

| 入口 | 参数 |
| --- | --- |
| read | mode 选择 file、output、skill_file 或 draft。技能文件使用 root 和相对 path |
| shell | mode 选择 run、start、wait、cancel 或 skill_script。脚本使用 root、path、args 和 stdin |
| skill | action 按授权提供 search、load、create、edit 或 save；版本句柄在本次运行内解析 |
| memory、history、knowledge | action 枚举仅含已授权操作 |
| schedule | mode 为 list 或 manage。后者保留 action 指定具体管理操作 |

模型声明按轮重算（子智能体采用 `stable` 首轮提供已委派范围的全部可用公开工具）。网关在并发调度、审批、执行前将调用解析为原始操作并独立校验。系统提示词另附一段不含 schema 的“可请求场景工具”清单（名称与用途）；用户请求未命中场景信号时，模型可在回复中用反引号点名清单中的工具，下一轮补入该已授权候选，普通正文和未授权名称不触发。计划只维护本次 Run 的 todo 状态。具备 `manage_skill` 权限时，`skill` 公开 `create(name, description, instructions)` 与 `edit(name)`，统一走草稿校验并在创建或打开主文档时按需附带写作指引；仅在 `manage_skill` 和 `save_skill` 均可用时公开 `save(name)`，按 write 策略提交个人版本。草稿目录通过 `manage_skill` 服务同步，路径权限与工作区独立。长期 MCP 端点仅使用只读动作映射，不公开技能创作动作。

## 模型工具说明

默认 Native 公开协议在每轮授权过滤后生成英文说明。工具描述说明用途，参数字段解释输入，`action` 或 `mode` 列出当前可用操作和对应的必填参数。文件写入与编辑通过路径区分工作区和技能草稿。模型适配器直接发送这些定义，执行时仍由网关解析并校验原始操作。图像分析沿用原协议的可见范围，第三方工具保留提供方说明。
