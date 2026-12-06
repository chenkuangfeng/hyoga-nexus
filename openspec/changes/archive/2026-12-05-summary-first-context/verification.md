# 验收记录

## 实现映射
- Pi 的完整交换/检查点机制：ContextAssembler.prepare 统一装配后规划；planning 不再为仅含当前任务原文的前缀发摘要请求。
- Codex 的有效历史安装：辅助摘要发布通过后才返回新历史，最终 fit 只校验；保存候选被来源水位/基摘要拒绝时不采用。
- Deep Agents 的恢复引用：网关创建 tool_output_id/output_complete；普通、审批恢复、消息存储和准备加载贯通。历史入口按消息 ID/序号读取关联公开正文，调用、Run、租户和历史权限全部验证。
- OpenCode 的工作交接格式：目标约束、重要信息及来源、操作、未知失败、下一步和恢复引用；不复制后台摘要及近期文本截断。
- Gemini CLI 的完整预算/原始材料思想：摘要前不执行通用工具占位；临时宿主贡献计入预算但不放入历史摘要；摘要计费后重算剩余额度。
- Claude Code 官方 thrashing 语义：三次在两回合内重新达到阈值，在第四次付费整理前停止；具体算法是 Nexus 实现，不宣称是 Claude Code 源码。

## 检查
- 后端专项回归：305 passed。覆盖 summary-first、摘要策略/恢复/轨迹、工具历史兼容、上下文预算、Native 组件/黄金路径/执行/加固/行为/恢复、工具外置、循环守卫、失败诊断、历史会话读取、只读流水线、schema 与迁移。
- 最后调整轨迹固定开销和外置完整性后，受影响的六组专项再次验证：95 passed（与上述集合重叠，不合计为独立400项）。
- Web 错误说明：`corepack pnpm exec tsx --test core/src/utils/runFailure.test.ts`，4 passed。
- Web 定向类型检查：`corepack pnpm exec tsc --ignoreConfig --noEmit --strict --target ES2022 --moduleResolution bundler --module ESNext --skipLibCheck core/src/i18n/runtimeFailureMessages.ts` 通过。初次命令未加 --ignoreConfig 被当前 TypeScript 拒绝，修正后通过。
- Git 差异空白检查通过；未运行完整前端构建/浏览器测试，本次未修改组件或交互结构。

## 关键场景
- 三次工具调用分别返回中间位置的事实，执行中生成持久摘要，第四次主请求同时接收到三份事实并产生综合回答；原始工具消息不变。
- 首批未读结果高于软阈值但低于硬预算时不裁剪；不会仅总结用户问题造成反向增长。
- 模型摘要失败/无协议终态/候选过期不发布本地替代；取消和实际用量独立记录。
- step 附加内容计入总预算且不污染摘要输入；摘要消耗后累计余额不足明确失败。
- 压缩快速填满计数经 JSON 往返保持，在第四次请求前阻止再次付费；新用户方向重置。
- 新 Run 根据旧工具消息 ID 分页读取保存正文，旧正文标记兼容；直接旧 Run 句柄仍不可读。
- 伪造为另一调用的输出引用、撤销来源授权、不同会话均不能读到原文；缺失存储尾部明确告知。
- 宿主引用不可由工具处理器自报；审批恢复保留引用与完整性字段。

## 已知基线与限制
- `tests/test_context_assembly.py` 的9项既有失败：外部记忆 hook、常驻记忆装配/删除、逐请求记忆授权及来源策略等。使用 git archive 提取未修改 HEAD 的 packages/apps 源码，在独立 Python 进程导入后复跑，同样9 failed / 23 passed；未以本次重构掩盖或修复。
- `tests/test_publish_native_validation.py::test_publish_rejects_invalid_native_behavior[behavior1]` 既有失败，未修改 HEAD 源码同样复现；本次没有修改配置合法值策略。
- 未运行真实供应商质量/缓存/耗时验收。FakeModel 场景验证流程和来源，不证明任意模型摘要不会遗漏事实。
- 无新表和数据库迁移；复用既有JSON元数据、摘要链与执行状态。旧常规模型摘要失败后的本地降级已退出原生自动路径，显式关闭摘要的本地交接及旧检查点读取保持兼容。
- 外置存储仍有200000字符上限；其他会话及stateless MCP不扩展工具正文读取范围；原文读取以已有会话/来源权限为准。


## 输出截断恢复修正

用户在另一服务器报告：10K窗口、15K摘要配置，压缩前估算7337，摘要未完成。本地配置所指数据库无对应轨迹，不能确认远端finish_reason。源码确认首次截断后的缩短目标曾同时减少输出额度，因此修正为目标缩短、长度恢复额度扩大（受上限限制），相应压缩输入投影。

专项检查：`uv run --locked pytest -q tests/test_summary_first_context.py tests/test_compaction_recovery.py tests/test_compaction_policy.py tests/test_compaction_trajectory.py`，72 passed。新增4种长度终态和配置上限用例；验证10K窗口、15K请求输出/摘要字符容量下二次生成增加额度且每次输入输出不超窗；受限额度两次未完成仍拒绝发布。没有调用远端真实模型，不能保证所有截断均由此修复。

轨迹补充实际摘要输入、配置输出上限、模型输出上限、实际生成额度、窗口、目标及协议结束标记。摘要字符容量仍不等于生成Token额度，最多两次生成和严格完整性校验保持。


## 首次短目标生成额度修正

用户补充摘要目标591、实际用量输入3364/输出1182，以及另一记录的295/590。591×2=1182，295是591减半向下取整，与旧的生成额度绑定目标/缩减重试逻辑一致；未取得远端finish_reason，不能仅凭用量相等证明长度截断。

修正首次余量为min(2048,window/4)，与两倍目标/长度恢复余量取大，再受配置和路由输出上限、window/2、剩余累计额度/2约束。目标仍要求简洁，不强迫生成更多正文。采用summary-first-v4算法指纹，避免沿用旧额度策略的失败冷却。新增summary_source_tokens、summary_text_room_tokens、summary_output_floor_tokens，帮助定位目标来源。

专项检查：`uv run --locked pytest -q tests/test_summary_first_context.py tests/test_compaction_policy.py tests/test_compaction_recovery.py tests/test_compaction_trajectory.py tests/test_context_budgeting.py`，87 passed。真实序列化材料分别构造1475和2955估算Token，得到295与591目标，首次实际预留均2048；10K/15K配置下长度重试2048→4096，配置较小的输出上限仍严格生效。未运行远端真实供应商验收，不保证所有摘要都不截断。

## 失败策略标签
模型摘要失败时旧默认strategy可能仍为bounded_excerpts，导致界面显示“历史摘录”，即使严格路径没有执行本地交接。默认策略现在按初始phase选择，只有真实fallback才改为摘录；不改历史记录。失败与取消轨迹用例同时断言phase=model、strategy=model_summary、status=failed。
验证：`uv run --locked pytest -q tests/test_compaction_trajectory.py`，15 passed。


## 独立生成预算简化（当前实现）

用户确认按Pi式职责拆分替代此前的软目标/硬额度耦合。删除来源20%目标、五个目标约束、目标乘2、2048基准与输出翻倍；不新增配置和迁移。现有触发/切点配置保持兼容。先构造提示与来源投影，再用配置、模型能力、窗口扣输入与安全余量、累计余额扣输入取最小值。字符容量仍检查，不转为Token目标。输入不超容量时不为任意输出预留裁剪；超容量时折半投影预算至可发送，明确长度恢复把上次输入预算减半，再用同一个输出公式。协议完整性、收益、授权与来源发布校验保持。

初次6组专项95 passed。补充模型/配置上限、累计余额和字符容量独立性后，16组回归297 passed（包含前述集合，不相加）：
`uv run --locked pytest -q tests/test_summary_first_context.py tests/test_summary_handoff.py tests/test_compaction_policy.py tests/test_compaction_recovery.py tests/test_compaction_trajectory.py tests/test_context_budgeting.py tests/test_native_engine_components.py tests/test_native_engine_golden.py tests/test_native_runtime.py tests/test_tool_output_spill.py tests/test_tool_call_hardening.py tests/test_native_parity.py tests/test_native_behaviour.py tests/test_native_hardening.py tests/test_tool_pipeline.py tests/test_run_failure_details.py`。

新轨迹无summary_target_tokens/summary_output_floor_tokens，辅助请求不再包含数值化Token目标。实际输入输出、投影覆盖、窗口、字符容量、结束原因仍保留；旧轨迹可继续展示。未修改Web组件，检查现有字段列表对缺失可选数字自动隐藏，因此未运行前端构建/浏览器测试。本次未运行远端真实模型验收，不宣称消除全部供应商截断或证明摘要事实完整。

## 完整摘要超限恢复验证

摘要/预算/恢复六组专项测试 102 passed；随后扩充两种输出大小验证超预算与无收益，4 passed（其中2条与前次重叠）；宿主恢复提示预算验证1 passed。运行时、工具链与失败详情十组回归197 passed。合计覆盖302个不同用例。新增验证确认：完整输出最多重生成一次、成功只保存一次、再次失败不保存、两次用量均计入、来源不变、宿主提示占用预先扣除，正文空间不限制生成额度。未进行真实远程模型质量评估。无新配置、数据表或迁移。

## 摘要供应商默认生成额度验证（2026-12-06）

- 模型终态、摘要交接、压缩恢复、预算与轨迹七组专项：329 passed。
- 新增独立响应缓冲上限验证：3 passed（Chat/Responses/Messages非流式）。
- Native引擎、worker、工具结果、工具调用、协议并行与模型设置十二组回归：242 passed。
- 合计574个不同用例通过；git diff --check通过。HTTP使用MockTransport验证实际JSON，覆盖三协议、流式/非流式、文本工具包装及普通请求对照；另验证SenseNova摘要省略max_tokens而普通请求保留。默认模式允许正文超过兼容回退值的字符换算界限，但仍限制缓冲。摘要轨迹空上限与独立回退值、用量记录验证通过。
- 未调用真实远程模型；不能据此宣称供应商默认值足够完成任意摘要。无新设置、数据库表或迁移；主模型回答仍使用显式输出上限。

## 空间独立六项配置验证（2026-12-06）

- 上下文策略、预算、空间配置、迁移、摘要来源专项68 passed；随后扩展空间权限/退休字段拒绝与有数据迁移至17 passed，迁移保持发布版本不可变后的最终两条升级/回退/重复升级测试2 passed。
- 模型终态、Native worker/引擎、摘要轨迹、摘要模型、工具结果回归322 passed，最初三条依赖退休设置的工具用例已适配自动窗口预算，纳入补充专项118 passed。
- 子任务、工具链、Native保护与压缩持久化/迁移55 passed；智能体编辑API、Run事务与平台核心29 passed。各阶段有重叠，不累加为唯一用例总数。
- 前端空间CAS、权限撤销及迟到响应、智能体四项继承/摘要模型和导航专项8 passed；真实Vue/TDesign浏览器测试1 passed，验证六项完整保存、无继承/硬上限控件、空间切换及390px无水平溢出。均为Mock API，不替代真实部署验收。
- 扩展工作台表单测试24 passed、1 failed：既有memory switches用例假设默认memory_recall=true，而HEAD原实现与本次均为false，且该用例的记忆结构断言已过时。本次不修改记忆行为或掩盖失败。
- 全项目core vue-tsc尝试因进程内存不足SIGKILL，未完成完整类型检查/构建。对修改的智能体表单/组件、空间配置页、管理布局执行独立vue-tsc检查通过，git diff --check通过。未调用真实远程模型，未对工作区共享nexus.db执行迁移。
- 部署需执行alembic upgrade head并重启API/worker和更新Web。删除平台配置表及退休参数，没有旧运行/旧配置兼容路径；含退休参数的已发布智能体需重新保存发布并用于新会话。

工作台菜单补充清理：settingsRoute导航专项10 passed；完整管理应用Playwright用例“空间运行配置只提交六项默认值”1 passed（18.0s），确认完整defaults/expected_version请求、无平台API访问及窄屏布局。API为显式模拟，不代表真实服务部署验收。

## 发布配置投影缺陷修复

用户Windows ASGI报告NativePolicy拒绝empty_retries。空间策略、Run事务、智能体编辑与Native worker四组专项61 passed；新增回归从含退休字段的发布版本经真实FastAPI提交再由worker执行完成，校验当前字段保留、空间超时/重试所有权、原版本/哈希不变。三类非法现行配置返回invalid_configuration 422，不泄漏输入值，Run/消息/Outbox/事件计数不变。执行准备改用冻结快照，杜绝第二次从发布JSON构造。git diff --check通过，无新迁移或前端改动。

更正此前部署约束：含已删除键的不可变发布记录会按当前schema投影，不再要求仅因退休字段重新发布或新建会话；退休值不生效，不恢复旧算法。既有Run快照不修改。

## 企业模型窗口入口补齐

企业模型编辑表单专项5 passed，覆盖新模型200K默认、10K保存与连接测试、编辑回填、更新128K、非法值阻止调用及embedding/vision类型切换。管理员API专项1 passed（其余25条未运行），确认10K→128K生成新版本、旧版本不变、非整数拒绝、普通成员403。真实Vue/TDesign浏览器专项1 passed，验证输入框实际可见、10K请求值、重新编辑128K回填、原模型发现流程与375px布局；API为显式模拟。ModelEditorDialog修改范围vue-tsc检查与git diff --check通过，未运行完整构建、未调用真实模型。没有新增接口权限、后端字段或迁移。


## 按整请求预算延迟工具结果外置

上下文/Native/子任务/摘要恢复组合专项117 passed；工具加固、发现与只读流水线96项通过。新增工具预算投影用例独立10 passed，覆盖普通整批结果完整发送、旧历史摘要后当前结果不外置、最小未读批次超限后的分页与完成、无法恢复时保留原文并明确失败、外置幂等与伪造来源拒绝、worker租约失效、子任务委托、跨轮引用稳定、后续摘要恢复完整来源、摘要信封预检不浪费模型请求及200000字符宿主安全上限。真实worker与数据库路径使用脚本模型，未调用真实供应商。历史来源恢复夹具显式建立外置记录，不再依赖小结果提前外置。git diff --check通过；没有新增配置、表或迁移。
