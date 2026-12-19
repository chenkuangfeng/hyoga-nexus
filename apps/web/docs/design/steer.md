# 运行中追加消息与显示偏好

## 执行中追加消息

RunView.runtime_type 取自提交时的快照。Codex 在 running 且收到同一 Run 的 runtime.steer_ready 后显示“补充当前任务”，未就绪时发送新一轮。工作台按 directive_id 回放 input.queued、input.injected 和 input.failed，分别统计排队、已接收和未确认。接收仅表示当前 Turn 返回匹配回执。系统不会自动重发未确认指令。

Native 运行中发送的文字通过既有 steer 接口进入当前 Run，原子消费为独立用户消息，在完整工具批次后的轮边界交给模型继续执行。参考本地 Hermes `agent/agent_runtime_helpers.py::apply_pending_steer_to_tool_results`、`agent/turn_iteration_prep.py::_inject_steer_after_newest_tool_result` 与 `agent/prompt_builder.py::steer_user_row` 的 steer 机制；Hermes 另有 interrupt / queue 模式，本页延续当前 steer 交互。Nexus 使用既有 `user_steer` 来源和授权/幂等契约，无需改写工具结果或新增执行。

`nexusChatTranscript.ts` 保留各条用户消息，但同 Run 的消息只聚合为一个助手回答，放在最后一条补充输入之后，只绑定一份完整事件流。尚未持久化的补充消息同样位于当前 Run 回答之前；重新加载历史也遵循该规则。无事件时聚合正文和引用；不同 Run 的回答不会按文本合并。

对话页签使用 v-show 保留聊天滚动容器和消息子组件；轨迹、产物面板独立按当前页签挂载。离开对话后禁止自动滚动、读取隐藏布局或改写阅读跟随状态；返回已加载的对话后重新测量布局和距底部距离，让后台新增内容不会把原阅读位置跳到最新消息。新会话加载时不套用该返回逻辑，沿用原会话加载/滚动流程。此布局保留方式参考 WeKnora chat/index.vue 的 v-show 子页签。

### 会话启动反馈

进入已有会话或在欢迎页选择已发布智能体时发起后台预热。发送消息先回显用户气泡，再按提交状态和模型启动事件显示「正在发送」「正在准备回复」「正在等待模型回复」。收到记忆使用事件时即可渲染记忆行；出现正文或工具活动后继续由工具链展示进展。首轮模型请求的轨迹详情显示启动准备耗时及命中的缓存项。

### 对话显示偏好

个人设置→常规设置→对话显示提供简洁（默认）、完整、调试、隐藏，以及友好工具名称和完成后自动折叠（默认开启）。复用 `users.preferences.chat_display` 和认证偏好接口，账号维度持久化；账号切换丢弃在途保存结果。

界面继续沿用本地 WeKnora `frontend/src/views/settings/GeneralSettings.vue` 的设置行与 `frontend/src/views/chat/components/AgentStreamDisplay.vue` 的时间线缩进和步距。显示策略参考本地 Hermes `gateway/display_config.py`、`gateway/run_turn_progress.py`、`agent/display.py`、`hermes_cli/focus_view.py` 的 off/new/all/verbose、friendly_tool_labels；简洁模式聚合连续同名调用并标次数，失败和交互独立，隐藏模式仍保留失败、审批、提问、记忆审核和协作任务。调试详情只使用已授权的时间线字段，缺失参数不补查；完整请求与结果继续由轨迹提供。工具名复用 `toolUi.tools` 的翻译，原名保留在悬浮提示与调试详情。控制事件与无内容事件不生成空节点，无结果不展开空容器。工具链尾部展示正在调用的工具及它们通过 tool.progress 发布的最新进展。展开的思考、用户提问与审批内容由对话区域统一滚动。助手正文统一排在工具链和实时进度之后，新增工具继续插在正文前。追加消息气泡复用提交回执和持久用户消息的同一 ID，消息交错时按 Run 聚合唯一回答。共享 Markdown 保留流式语法稳定处理，已显示的末尾文字使用正常对比度。

轨迹详情的对话正文（含用户、系统和开发者角色）、记忆、压缩摘要及工具结果文本沿用 `documentPreviewMarkdown` 的安全 Markdown 渲染，和模型响应正文一致。`TrajectoryValue.markdown` 默认关闭，仅正文区域开启并递归应用到结构化结果中的文本；工具参数、工具定义的名称与参数结构保留字段原值，工具说明支持 Markdown，对象与数组保留层级。参考 WeKnora 聊天正文的 Markdown 层级，保留轨迹现有布局、净化和窄屏滚动约束。
