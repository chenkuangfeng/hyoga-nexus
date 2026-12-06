# 验证记录

## 实施范围与参考映射

- Hermes `run_agent.py`、`agent/tool_executor.py`：安全分段、批次执行和结果顺序映射到既有 Native 调度；渐进 `tool_call` 解析真实调度声明，审批调用保持独占。
- Hermes `tools/tool_search.py`：搜索可携带命中 schema，工具块仍冻结。
- Hermes `tools/code_execution_tool.py`、`code_execution_rpc.py`：内部多调用和最终输出投影映射为有界只读声明式 `tool_batch`，不引入解释器或扩大权限。
- GenericAgent `agent_loop.py`：多工具、StepOutcome 继续/等待/终止；WeKnora `internal/agent/act.go`：调用审计与顺序边界；WeKnora `AgentStreamDisplay.vue`：活动层级与状态文本。

## 已通过

- `uv sync --locked --extra dev`、`pnpm install --frozen-lockfile`。
- 最终后端专项回归：372 项通过，覆盖模型协议、调度、审批、输出外置、取消、Native 事件基线、流水线及真实 worker。
- 追加验证：30 项通过，包含依赖工具逐步调用需三次模型请求、预先规划的只读流水线只需两次；后续模型只见最终投影，各步独立审计。
- 前端纯函数及六语言新增文案检查：6 项通过，覆盖共享请求、重试状态、缺少 ID、跨 Run 隔离、结果实际发送内容、协议总量与旧用量小计。
- 完整 `pnpm type-check`：core 682 项声明依赖、workspace 45 个严格工程/1415 项依赖、enterprise 5 个严格工程/426 项依赖全部通过。

## 回归边界

- 扩展 Native 回归发现两个历史断言失败：检查点应在首条 system 消息、续写消息应为历史最后一条。以已提交版本的 TurnExecutor 在内存中替换后，两项以相同原因失败，确认不是本次字段/策略变更引入；未修改原有测试或上下文策略。
- 完整前端 `pnpm test` 在 core 阶段 230 项通过、8 项失败，涉及智能体分组旧断言、部分组件测试、既有多语言键/术语及引用已不存在的 `apps/web/admin/src`。新增轨迹键在六语言中分别验证通过；不将全量结果描述为通过。
- 早期并行检查出现 SIGKILL；串行执行已完成完整类型检查。完整生产构建分别以默认参数、512 MB 和 640 MB 堆串行执行：512 MB 出现 V8 heap OOM，其他运行被 SIGKILL，640 MB 已到 rendering chunks；未获得完整生产产物，不能标为通过。
- 本记录中的模型和 API 均为明确模拟，真实供应商 Token、提示缓存命中、模型多调用质量与实际金额未验收，不能根据调用次数推断固定节费比例。

## 最终界面验证

- 真实组件浏览器命令：`NEXUS_TRAJECTORY_BROWSER=1 pnpm --filter @nexus-web/workspace exec node --test src/views/chat/components/ChatTrajectory.browser.test.mjs`，1 项通过；真实 Vue、TDesign 组件及工作台主题，未替换业务组件。验证请求独立列账、两工具共用后续请求、失败/进行中/未观察到发送、无结果、方向键/Home/End 与焦点、375px 无页面横向溢出、暗色主题和 reduced-motion。
- 补齐检查器标签的 tab/tabpanel 语义及方向键操作；修复统计请求次数缺失文案、暗色文字继承，并让窄屏表格在内部横向滚动以保留内容列。六语言新增键检查通过。
- 完整类型检查通过后，对最终更新的轨迹严格工程再次执行 `vue-tsc --project workspace/node_modules/.cache/nexus-types/25.json --noEmit`，通过。
- 暂存使用独立 index 和逐项变换，共享文件仅纳入本任务差异；预算错误详情等其他任务改动保持原状。

- `pnpm test:browser --max-failures=1` 已执行，首个失败为现有 `im-connections.spec.ts` 的「绑定智能体」抽屉断言，因 fail-fast 停止，其余 17 项未运行、企业应用未进入；未修改该任务的 IM 功能或用例。会话页专项另行执行。

- 修复顶栏「产物」的独立文案并给整页用例补齐 Native 智能体/会话数据后，会话页专项仍未通过：首次页面初始化未能取得标签，随后用例在 browserContext.newPage 创建阶段超时（90 秒）；未得到整页通过证据。组件级真实浏览器验证独立通过。
- 构建和整页验收任务保持未完成，规格已同步当前实现，OpenSpec 变更保留在活动目录，不提前归档。

## 2026-12-02 五类详情简化验证

- 本次仅调整 Web 轨迹信息结构，不修改模型调用循环、权限、API 或持久化。用户/记忆无标签，仅正文；模型请求与助手仅请求信息/响应信息两个标签；工具仅单次调用内容/单次结果，内容列仅真实工具名。
- 单元与六语言文案检查 7 项通过，新增渐进 tool_call 展示还原与错误参数保真验证。
- 真实组件浏览器 1 项通过，覆盖五类详情、助手绑定自身的第 3 个请求（不误用第 1 个）、请求用量、失败响应、历史助手无快照、工具结果唯一、包装工具实际名称、参数、待执行状态，以及键盘、375px、暗色模式。
- 轨迹严格类型工程 `vue-tsc --project workspace/node_modules/.cache/nexus-types/25.json --noEmit` 与 `pnpm type-check:browser` 通过。
- `pnpm install --frozen-lockfile` 通过；生产构建转换 1011 个模块后，在 rendering chunks 阶段被 SIGKILL（退出码 137），未获得完整生产产物，仍保留前述完整验收未完成项。

- 本次 `pnpm test:browser --max-failures=1`：4 项通过，1 项在通用对话输入框用例 `page.waitForResponse` 阶段发生 `Page crashed`，其余 13 项未运行，企业应用未进入。未把该全量结果标为通过；五类详情真实组件浏览器用例已独立通过。

## 2026-12-03 可读请求与响应验证

- 模型请求使用请求信息、响应信息、工具定义三个标签；消息按保存顺序分为对话、工具调用、工具结果，响应分返回结果和工具调用，定义单独放在最后。对象与数组使用只读字段树，文本原样转义显示；助手只显示回复正文。未改变 Token 统计、API、持久化和模型调用行为。
- 依赖锁定安装通过；关联投影、可读分段与六语言文案单元测试 11 项通过。
- 真实 Vue / TDesign 组件浏览器测试 1 项通过，覆盖消息顺序、调用 ID 配对、工具定义分离、响应两块、结构化返回值、嵌套参数、空调用、失败响应、助手正文、键盘导航、375px、暗色和 reduced-motion。
- 浏览器用例类型检查通过。改动组件与辅助函数按工作台原有 strict 配置检查通过：专用配置位于 ignored 的 node_modules/.cache/nexus-types/trajectory-readonly.check.json，检查真实 SFC/源码，公共包使用已生成的真实声明，未使用替身或放松 TypeScript strict。完整项目引用检查曾因其他工程声明缺失报 TS6305，重建引用在 768 MB 堆上内存耗尽，不能声称本次全工程类型检查通过。
- 本次完整生产构建使用 640 MB Node 堆，转换 1015 个模块后在 rendering chunks 阶段 V8 heap OOM，退出码 134，未生成完整生产产物。
- 本次完整整页回归 4 项通过；通用「对话输入框正常初始化，打开命令面板可加载知识库」用例等待 chat-composer textarea 可见时超过 90 秒，13 项未运行，企业应用未进入。该失败发生在轨迹用例前；轨迹真实组件验证独立通过，不据此声称整页轨迹验收通过。
- 当前规格与模块文档已同步；完整构建、整页回归及归档任务继续保留未完成。

## 2026-12-04 工具定义展示简化验证

- 仅删除工具定义标签内的 schema 和额外属性展示，保留工具名称、描述及空列表提示；不变更快照、实际调用或 Token 统计。
- 真实组件浏览器测试 1 项通过，断言工具描述可见、参数描述与 properties 不显示，并继续覆盖三个标签、键盘和窄屏；git diff --check 通过。沿用上一轮记录的全量构建及整页回归限制，未将其标记通过。

## 2026-12-04 请求内调用与结果共框验证

- 同一调用的参数与返回结果按 call id 合并为一张卡片，调用位置决定显示顺序；并行逆序返回正确配对，缺失/歧义 ID 和额外结果保持独立，无结果显示提示。不修改原始快照或 Runtime。
- 关联投影、分段和六语言测试 12 项通过；真实组件浏览器 1 项通过，验证历史工具卡片同时包含调用参数和返回结果、不再产生重复结果框，并继续覆盖标签、助手、工具定义、键盘、窄屏与主题。
- 改动组件与辅助函数的 TypeScript strict 检查通过（ignored 专用配置 trajectory-readonly.check.json，使用真实源码及公共包真实声明）。锁定依赖安装与 git diff --check 通过。
- 完整构建转换 1015 个模块，在 rendering chunks 阶段 V8 heap OOM（640 MB 堆），退出码 134。
- 整页定向命令 pnpm test:browser --grep '会话页顶部' --max-failures=1 未通过：对话标签按 ArrowRight 后，轨迹标签 aria-selected 未变为 true（workspace.spec.ts:320）；失败发生在打开轨迹详情之前，不能用组件验证代替整页通过。完整构建、整页回归及归档任务保持未完成。
- 已核对本地 Hermes eb1b4c5b61 与 WeKnora e1f9a6166 的历史装配、结果外置、裁剪、摘要及跨用户轮检索结果处理，源码路径及 Native 默认策略记录在设计文档。该对比为源码检查，不是供应商实际用量或当前部署配置验收。

## 2026-12-04 工具历史上下文优化验证

- 锁定依赖 uv sync --locked --extra dev 通过；uv build --package hyoga-nexus-runtimes 成功构建 sdist 与 wheel；git diff --check 通过。
- 最终专项命令：uv run --locked pytest tests/test_tool_history_context.py tests/test_tool_output_spill.py tests/test_native_engine_components.py tests/test_context_policy_config.py tests/test_context_summary_cut.py tests/test_context_placement.py tests/test_native_parity.py tests/test_native_behaviour.py -q，99 项通过。覆盖近期并行交换、未匹配/歧义 ID、预算首尾预览、低收益不裁剪、重复结果与不同工具/参数隔离、先去重保留独特结果、完整请求超限、避免不必要摘要。
- 最终协议/运行回归：uv run --locked pytest tests/test_native_hardening.py tests/test_native_engine_golden.py tests/test_parallel_tool_models.py tests/test_context_summary_cut.py tests/test_context_placement.py -q，41 项通过（与专项含重叠，不累计成去重总数）。
- 真实 SQLite worker 用例验证两次工具确实执行，旧结果仅在模型视图中转为引用，最新结果完整，实际 ModelRequest 与持久化轨迹请求快照一致，两个原始工具消息仍保存完整正文。测试使用 FakeModel，没有真实供应商请求。
- 初次扩大回归 126 项通过、11 项失败；使用 /tmp 下 git HEAD 的 context 源码覆盖导入路径复跑同组失败所在套件，修改前也为同样 11 项失败、23 项通过。失败集中于记忆注入/权限测试以及续写消息末尾顺序（工作区其他改动与环境保持原状）；不把扩大回归描述为全部通过，不修改这些其他任务文件。基线与本次日志分别为 /tmp/nexus-history-baseline.log 和 /tmp/nexus-history-regression.log。
- 离线样例（两个各 9000 ASCII 字符旧结果、一个短最新结果，输入限额 2000）输入估算从 6066 降至 389 Token，未删除消息，最新结果保持完整。该数值为本地估算与样例，不是线上计费用量或通用节费承诺。
- 本次只修改 Runtime 内部发送视图、模块文档和测试；未修改公开 API、数据库、供应商 usage 口径、授权或前端。已有前端完整构建与整页验收未完成项继续保留，变更不提前归档。

## 2026-12-04 取消工具历史轮数限制

- 删除按轮数/年龄裁剪的分支和上下文溢出恢复时的轮数覆盖，仅保留精确去重、Token 软预算、首尾预览和最新交换保护。
- 轮数设置从个人/全局默认、表单字段和文案中退役；旧已发布配置由不保存的兼容构造参数接收并忽略，读取旧个人/全局设置时过滤，不执行数据库改写。
- 现有用例的导入、参数和断言同步新接口；按用户明确要求，本次未运行测试、类型检查、依赖安装或构建，仅检查源码引用和 Git 差异。前一节的通过结果不适用于本次改动。

## 2026-12-05 Hermes 压缩配置与预算

- 本地源码：Hermes eb1b4c5b61 的 context_compressor.py/config_defaults.py；对照 WeKnora e1f9a6166 的 const.go/compaction/settings.go。Hermes 30K/15K 的默认阈值为 12750，WeKnora 同配置为 10904（严格超过才触发）。
- `uv run --locked pytest tests/test_context_budgeting.py tests/test_context_policy_config.py tests/test_native_engine_components.py tests/test_tool_history_context.py tests/test_global_runtime_settings.py tests/test_context_summary_cut.py -q`：94 passed。覆盖数值边界、绝对阈值、真实摘要调用、超长摘要输入不发送、输出/窗口相等、旧配置和溢出恢复。
- `uv run --locked pytest tests/test_compaction_policy.py tests/test_context_placement.py -q`：15 passed。配置摘要模型的原 2K fixture 含约 2.3K 归档，已改为 4K 窗口，确保辅助请求自身合法且仍超过自动阈值。
- 前端 runtimeInheritance.test.ts：3 passed，新增绝对阈值的显式值保留与跟随全局清除验证。localeKeyAudit.test.ts：16 passed、1 failed；失败是 zh-CN/zh-TW 原有 toolGroupSwitch.executionUnavailable 与 toolLoading.desc/label 额外键。临时恢复 HEAD 的 runtimeSettingsMessages.ts 后复跑得到相同失败（/tmp/nexus-hermes-locale-baseline.log），已恢复本次文件。新增文案的语法编译检查通过。
- `git diff --check` 通过。无结构布局改动，未重复完整前端生产构建或浏览器全量回归；原变更的未完成构建/整页验收仍保留，不归档。
- 保留 Nexus 现有估算和近期交换保护；未引入 Hermes usage 锚点、lean 尾部算法或厂商自由文本错误解析。

环境未安装 `openspec` CLI，严格校验命令未能执行；提案、设计、delta/current 规格和任务记录已同步。

## 2026-12-05 压缩轨迹

- 参考 WeKnora e1f9a6166 的 compactor.go（TokensBefore/TokensAfter/Degraded）与 frontend/src/views/chat/components/AgentStreamDisplay.vue（context_compacted/compactionSummaryText），复用 Nexus 既有持久化轨迹与详情，保留估算和实际账单的区别。UI 技能搜索 status timeline details 命中状态反馈与上下文状态公告，应用于整理状态和详情。
- 后端专项：`uv run --locked pytest tests/test_compaction_trajectory.py tests/test_context_budgeting.py tests/test_compaction_policy.py tests/test_context_policy_config.py tests/test_native_engine_components.py tests/test_tool_history_context.py tests/test_global_runtime_settings.py tests/test_context_summary_cut.py -q`，112 passed。新增 10 项覆盖父子快照、实际 66 Token 只累计一次、实际 0 与未知区分、摘要失败/取消、超窗不发请求、摘录、阈值以下无虚构记录、拟合失败与跨空间拒绝读取，以及持久 API DTO。随后资源释放的 finally 调整后重跑新增用例：10 passed。
- 初次 run_events 联跑 31 个相关用例中 embedded_worker 用例出现 SQLite OperationalError 导致 heartbeat 中断；单独与新测试重跑该用例：9 passed（新增测试当时为 8 项），未改变其测试或生产 heartbeat 逻辑。
- 前端 trajectoryCompaction/trajectoryPresentation/trajectoryRelations/trajectoryLocales：14 passed。真实 Vue/TDesign 浏览器用例通过：压缩前后/阈值/降级文本、父子跳转、分段请求与响应、66 Token、计数排除父操作、键盘 Enter、375px 无页面溢出及暗色。截图 /tmp/nexus-compaction-mobile.png；当前浏览器环境缺少中文字体，中文内容以 DOM 文本断言核验。
- 专项 vue-tsc：临时继承 workspace/tsconfig.json，仅 include ChatTrajectory.vue 和 trajectoryCompaction.ts（依赖闭包一同检查），通过；临时配置已删除。未重复完整生产构建或原整页验收，不提前归档本变更。
- `git diff --check` 通过。结构复用现有表，无迁移；旧轨迹缺失压缩记录不伪造回填。OpenSpec CLI 仍未安装，按仓库约定更新同一变更和当前规格。

## 2026-12-05 聊天整理状态

- 生命周期使用已授权的持久事件，配对 operation_id；对照 WeKnora AgentStreamDisplay.vue 与 compaction/compactor.go 的整理阶段，沿用现有聊天事件回放。继续使用 UI 技能的状态反馈、上下文公告和减少动画约束。
- `uv run --locked pytest tests/test_compaction_trajectory.py tests/test_context_budgeting.py tests/test_native_engine_components.py -q`：56 passed；覆盖开始/结束事件、稳定标识、失败配对、真实持久事件重读与摘要用量。`tests/test_compaction_policy.py tests/test_context_placement.py`：15 passed。
- Native 状态规则与聊天占位检查联跑：14 passed、3 failed；新增整理状态的回放、重复事件、错配结束、失败、取消、终态、后续模型请求及跨 Run 隔离通过。3 项失败均为原有 nexusChatPlaceholders（suggestedQuestions/旧卡片与 composer 占位）约束；临时恢复 HEAD 的 NexusChatPage.vue 复跑占位检查仍 3 passed/3 failed（/tmp/nexus-chat-placeholders-baseline.log），已恢复本次代码，不修改无关占位行为。
- 真实 Vue 浏览器专项 ContextCompactionStatus.browser.test.mjs：1 passed。基于同一 Native reducer 验证隐藏/显示、文字、回放恢复、结束撤下、取消撤下、ARIA 状态、375px 无页面溢出、暗色、reduced-motion 与无 pageerror。
- 临时专项 vue-tsc（ContextCompactionStatus.vue 与 nativeRunState.ts 的依赖闭包）通过，临时配置已删除。`git diff --check` 通过。未运行全量构建或无关回归。
- 本次新增状态从更新后的事件开始生效，未给旧运行伪造开始事件；既有未完成整页验收项保留，不提前归档。

## 2026-12-05 Hermes 文本工具 Phase-1 与阶段区分

- 阅读并映射 Hermes eb1b4c5b61 的 context_compressor.py（_prune_old_tool_results/_dedupe_tool_results/_prune_boundary/_walk_tail_budget/_pressure_demote_tail/_spared_pending_tool_round/formatter）、context_compressor_tail.py 的技能安全标记和 config_defaults.py 默认 lean 预算。纯 formatter 直接复制为本地无依赖辅助模块。未引入被用户取消的轮数裁剪，不声称复制整个 Hermes 压缩器或不存在的多模态通道。
- 从本地源码 AST 提取实际 Hermes 方法，接入相同 Native 文本估算器做算法差分（/tmp/nexus-hermes-tool-reference.py）：窗口 15K/30K/128K、1/3/7/12/50 轮、180/300/3000/30000 字符和重复/独特结果，共 120 组输出一致。该审计覆盖有效文本配对，不将 Native 歧义配对保留、技能加载器和 artifact 适配伪称上游原样行为。
- 后端专项 `tests/test_tool_history_context.py tests/test_tool_output_spill.py tests/test_compaction_trajectory.py tests/test_compaction_policy.py tests/test_context_budgeting.py tests/test_native_engine_components.py tests/test_context_placement.py tests/test_context_summary_cut.py tests/test_global_runtime_settings.py`：120 passed。其后补充尾部用户纠正保护并重跑工具专项：18 passed（其中 1 项新增）。覆盖工具本地整理、无无效付费摘要、超大最新结果、内容去重、调用原文/持久记录、技能重载和 artifact 指针、阶段与明确摘要拒绝原因/诊断、有效但未采用请求仍计实际用量、固定内容超预算时零摘要调用。
- 前端 Native 状态、trajectoryCompaction 与 trajectoryLocales：16 passed。两个真实 Vue 浏览器专项：2 passed，验证工具/模型/历史聊天阶段切换、回放/取消、轨迹阶段与无额外模型消耗说明、弃用摘要的接受预算、父子请求和统计、窄屏/键盘/减少动画。
- 专项 vue-tsc（ChatTrajectory.vue、ContextCompactionStatus.vue 与 nativeRunState.ts 依赖闭包）通过；临时配置已删除。`git diff --check` 通过。未重复完整生产构建和无关回归，原变更的未完成整页验收项保留，不提前归档。
- 旧 model_context_exceeded 无法追溯具体拒绝分支，文案标为旧原因未细分；新记录区分未缩小/超过接受预算/输出过长/保护区已满，模型调用由 model_called 和独立摘要请求共同证明。

## 2026-12-05 页签返回时保留聊天位置

- 局部缺陷修复：原 v-if 卸载聊天线程导致 scrollTop 丢失；改用 v-show，轨迹/产物改为独立条件挂载。隐藏时屏蔽 scrollToBottom/handleScroll/measureLayout，返回已加载聊天时先暂停跟随、DOM 更新后重算，避免后台新内容把用户拉到最新消息；loading 时不干预新会话加载。
- 参考 WeKnora chat/index.vue 的 v-show 子页签与原滚动跟随逻辑，沿用当前布局与控件，无新增设计系统。
- 定向 Chromium 验证：SFC 完整模板编译无错误；提取生产文件的三个滚动函数和 activeTab watcher，在真实 Vue v-show 容器上运行。验证中段720px离开/返回、产物切换480px、隐藏期间布局/自动滚动回调、原底部2400px在后台增长后仍保持位置、同一DOM节点和无 pageerror，通过。该检查是滚动行为专项，不等同于完整聊天页/真实后端 E2E。
- 未运行全量测试、完整构建或新增镜像单元测试：影响限于本地页面生命周期与滚动，按仓库低风险修复规则选择专项浏览器检查；`git diff --check` 通过。临时浏览器脚本已移出工作区。


## 2026-12-06 轨迹 Markdown 正文

- 用户/系统/开发者对话、用户活动、记忆、压缩摘要和工具结果文本接入已有安全 Markdown；模型文本响应和摘要请求响应统一走支持结构化值的正文组件，JSON 对象/数组保留层级。工具说明支持 Markdown，调用参数不解释 Markdown。
- `ChatTrajectory.browser.test.mjs` 的真实 Vue/TDesign 浏览器用例通过，覆盖原有轨迹流程、请求/响应、工具结果、模型摘要与整理摘要的标题，以及列表、表格、代码块、参数原文、危险脚本和链接过滤、375px 布局。命令：在 apps/web 以 `GOMEMLIMIT=128MiB GOMAXPROCS=2 NEXUS_TRAJECTORY_BROWSER=1 NEXUS_E2E_CHROMIUM_PATH=/tmp/nexus-chat-display-chromium NODE_OPTIONS='--max-old-space-size=384 --max-semi-space-size=4' node node_modules/tsx/dist/cli.mjs --test workspace/src/views/chat/components/ChatTrajectory.browser.test.mjs` 运行；浏览器路径是本机单进程 Chromium 包装器，使用真实组件与既有 fixture。
- 补齐该独立 fixture 的 highlight.js、DOMPurify 与 KaTeX 预打包；Go 内存与并发限制避免本机优化器被 OOM 终止。
- 对本次两个 Vue 组件执行 `vue-tsc --noEmit` 专项检查通过，临时配置为被忽略的 `apps/web/node_modules/.cache/trajectory-markdown-check.json`，依赖优先复用已生成声明并回退实际源码。`git diff --check` 通过。未运行完整生产构建与全量测试。
- 仅完成本次 Markdown 子任务；原变更的完整构建/整页回归待办仍保留，不提前归档原变更。

## 2026-12-06 按 Run 折叠轨迹

- 真实 Vue/TDesign 组件的 Chromium 专项用例通过。覆盖同一 Run 内首条输入和追加消息独立成行、单条正文检查、键盘折叠、主请求轮次及摘要排除、窄屏。未执行完整构建和整页回归。

## Run 编号与模型轮数

- 轨迹组件浏览器测试通过。覆盖主模型轮次 1、2、6 的记录按三轮计，摘要或整理活动不抬高标题轮数，单次请求仍可查看实际轮次。
