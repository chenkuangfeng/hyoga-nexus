# 五档投研编排、技能矩阵与事后结算闭环

本文对应 [观澜总体设计](../design.md) 的智能体集成、技能资产与治理闭环专题，覆盖路线图 10.3、10.4 与 10.5。

## 1. 领域工具面设计（8 个正交工具）

遵循 Native `PublicGateway` 高内聚动作投影原则，避免海量细碎函数挤占上下文，阶段一注册两个默认关闭的工具组：

- **`guanlan` 组（只读投研与计算，`read_only=True, idempotent=True`）**：支持同回合 `parallel_reads` 并发调用，并同步向外部 Runtime `toolbox` 开放：
  1. `guanlan_market`（`resolve` 证券消歧 | `quote` 实时/快照含港股 `lot_size` | `bars` 10年日线/周月线/按需分钟线 | `calendar` 两地交易日历 | `constituents` 历史指数/行业成分股）
  2. `guanlan_fundamentals`（`statements` PIT 三大表含币种与准则 | `metrics` 核心比率与估值倍数 | `earnings` 业绩预告快报与东财/经济通 `etnet` 港股盈利预测 | `peers` 同行筛选 | `ownership` 股东/增减持/质押/解禁/港股回购 | `actions` 分红派息）
  3. `guanlan_microstructure`（`chips` 纯 NumPy 筹码 CYQ | `capital_flow` 主力资金/南北向沪深港通/两融/港股沽空 | `dragon_tiger` 六类席位图谱、多日锁仓砸盘比对、独食板与拉萨接盘预警及 90 日席位滚动溢价率 | `limit_pool` 涨跌停 6 股池、同花顺涨停人工题材归因与情绪周期 | `hotspots` 板块强度与 RRG 轮动）
  4. `guanlan_events_corpus`（`announcements` 巨潮 A+HK / 披露易公告 | `research_reports` 公开研报评级与预测列表 | `investor_relations` 机构调研纪要与互动问答 | `sync_corpus` 按需经 `egress` 拉取近期财报/公告/研报 PDF 入知识库 | `macro` 中外核心宏观与汇率）
  5. `guanlan_compute`（基于 `[E:n]` 引用执行：`calc` | `technicals` 含乖离率 | `dcf` 含 WACC 与敏感性网格 | `health` 杜邦/Altman-Z/Piotroski-F | `risk` VaR/CVaR/回撤 | `portfolio_optimize` Ledoit-Wolf 均值方差/风险平价/HRP/Black-Litterman | `sniper_plan` 狙击点与纪律校验）
  6. `guanlan_quant`（`factor_compute` 安全 AST 因子与 `Alpha158`/`101`/`PEAD` | `factor_eval` IC 与分层评估 | `model_list` | `model_predict` 已发布模型只读推理）
- **`guanlan_lab` 组（回测与决策登记）**：
  7. `guanlan_backtest`（`validate_dsl` | `run_event` | `run_portfolio` | `status`）
  8. `guanlan_decision`（`record_opinion` 登记投研评级与狙击点位 | `scorecard` 查询战法与分析师历史记分卡）
- **阶段二预留边界**：请求 `derivatives` 或 `paper_*` 模拟盘动作时稳定返回 `capability_planned`。

## 2. 研究流程定调与五档自适应编排（路线图 10.4 确认）

确认观澜研究流程的**必选核心步骤**与**按档位启用步骤**：
- **必选底线（所有档位不可跳过）**：① 任务界定与标的消歧（同名或 A+H 双重上市标的如“中国平安 601318.SH / 02318.HK”不明确时用 `ask_user` 确认，锁定市场与 `as_of` 时点） → ② 工具采集真实证据（登记 `[E:n]` / `[ID:m]`） → ③ 确定性计算与质量/纪律门禁校验 → ④ 输出带来源、时点、复权/币种口径、风险边界与缺失说明的结构化结论。
- **可选增强步骤（按 L1–L5 档位路由）**：

| 档位 | 适用场景 | 编排拓扑与参考来源 | 多空辩论 | 量化参考 | 风控复核 |
| --- | --- | --- | --- | --- | --- |
| **L1 快照速览** | 盘中快速问价、公司概览 | 主 Agent 单回合并行拉取行情、财务概览与最新公告快讯，1–2 轮直出（`TradingAgents v2 company-snapshot`） | 跳过 | 跳过 | 基础数据缺失检查 |
| **L2 实战纪律仪表盘** | 日常个股择时、自选股复盘 | 并行采集行情+筹码 CYQ+技术乖离率+舆情公告 → 按市场状态路由 **20 套 YAML 战术战法**（贝叶斯加权）→ 输出四象限作战卡与狙击买卖点（`daily_stock_analysis`） | 分歧显著时触发简版质询 | 可选因子分位 | **必选**（`risk_override` 硬校验） |
| **L3 自主财报深潜** | 深度财报拆解、DCF 估值、排雷专题 | 支持 `Plan/Auto` 模式；主 Agent 自主多步深读年报/调研纪要/研报 PDF + 同工具 3 次/0.7 相似度软预警防死循环 + DCF 三重合理性自检，输出买方 Memo（`dexter`） | 情景分析（牛/基/熊三情景） | 可选 | **必选** |
| **L4 投研辩论委员会** | 正式投资评级、重仓标的全维研判 | 通过只读并行 `task` 同时委派专科子分析师（基本面、技术量化、筹码资金、板块宏观、公告研报）→ **多头 vs 空头研究员围绕共同 `[E:n]`/`[ID:m]` 证据池交叉辩论** → 研究总监综合 → 激进/保守/中性风控复核（`TradingAgents` + `CN`） | **必选**（提示词辩论，非投票） | 按需调用已发布模型 | **必选**（含一票否决） |
| **L5 大师与量化合成台** | 多风格视角碰撞、组合权重构建 | 并行委派所选 **投资大师人格子 Agent**（Buffett/Munger/Graham/Lynch 等）+ 系统量化信号（`PEAD`/`Alpha158`）统一产出 `Signal[-1,+1]` → 按 `long_only`/`long_short` 权限与 IC 记分卡权重经 Ledoit-Wolf 优化合成目标组合（`ai-hedge-fund v2`） | 多人格观点对冲 | **必选** | **必选**（单票与总敞口硬上限） |

### 质量门禁与确定性风控一票否决（`quality_gate` & `risk_override`）
- **引用与完整性门禁**：扫描终稿中的 `[E:n]` 与 `[ID:m]`，未登记句柄触发无效引用告警事件并在界面标记；命中未完成兜底黑名单或空结论时自动触发单次修正或显式标记 `[降级结果]`。
- **风控强制覆写**：当模型拟输出 `buy`/`add` 建议，但程序检出短期追高违纪（普通股 `BIAS5 > 5%`、确认龙头 `> 7%`、任何股 `> 10%`）、标的处于退市风险警示/立案调查、或必审风控阶段超时未完成时，`risk_override` 强制下调建议至 `watch`/`hold` 并在卡片顶部注入不可绕过的风险横幅。

## 3. 内置技能集、自动化盯盘与事后结算闭环

1. **16 个内置版本化技能（`skills/guanlan/*`）**：
   - 综合与战法：`stock-analysis`、`market-review`、`tactical-playbooks`（含龙头、情绪周期、缠论、波浪、VCP、缩量回踩、一阳穿三阴、海龟等 20 套 YAML 战法）、`investment-masters`（12 位大师定量+定性框架）。
   - 估值与排雷：`dcf-valuation`（附 A/HK 行业 WACC 表）、`relative-valuation`、`earnings-analysis`、`financial-forensics`（含 2024 减持新规破发/破净/分红硬约束解禁排雷）。
   - 双市场微观与组合量化：`market-hotspots`、`dragon-tiger`（含六类游资/量化/拉萨席位博弈与连板接力分析）、`chip-and-flow`、`announcements`、`macro-and-sector`（含政策四级效力与脉冲/中期/结构传导框架）、`portfolio-and-risk`、`quant-factor-research`、`backtesting`。
2. **零 Token 空跑自动化盯盘**：复用平台 `schedules` 的 `script_then_agent` 模式——先由技能预检脚本扫描自选池涨跌幅、量比、狙击位触达与新发巨潮/披露易公告，无异动直接结束；命中异动才唤醒智能体深度研判并经 `automation_deliveries` 推送至站内通知或企微/飞书/钉钉/微信。
3. **盘后 `T+N` 结算与受审进化闭环**：
   - Worker `guanlan_settlement` 每日盘后回填已登记决策在 `T+1/5/20/60` 交易日相对沪深 300 / 恒生指数的真实复权收益、超额 Alpha 与狙击买点/止损位触发状态。
   - 统计层拒绝将离散评级伪造为年化夏普，严格按方向核算 **`direction_accuracy`（方向准确率：看多跑赢基准、看空跑输基准，`Hold` 不计方向）** 与 **`rating_monotonicity`（五档评级 `Buy` 至 `Sell` 平均真实 Alpha 单调递减检验，样本 `<20` 强制标注小样本噪音警告）**；同时以 Beta(15,15) 经验贝叶斯平滑在 `[0.83, 1.20]` 有界区间校准各战术战法权重，并以历史 IC t-stat 校准 L5 分析师权重。经验层针对显著偏差样本按反后视镜偏见模板调用 `propose_memory_draft` 生成**待审核记忆草稿**，经投研人员确认后方可入库生效。
