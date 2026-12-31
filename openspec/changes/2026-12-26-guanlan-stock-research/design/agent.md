# 服务契约与 Nexus 集成

## 三类客户端

浏览器和可选 Python SDK 访问 /api/v1，智能体连接 Streamable HTTP /mcp，健康检查 /health，进度 /events。Native 用现有 MCP Client 发现、绑定、逐工具启用和运行时复核。Codex、Claude Code 逐一验证受控第三方 MCP 绑定；若需 toolbox 扩展，只增加通用授权转发，保留单个 Run 级 nexus、search/load/call、受控 run_skill，禁止任意脚本和直传长期令牌。未通过的 Runtime 标不可用。通用包不出现 guanlan_enabled 或 financial_evidence。

每次发现与调用均检查服务可用能力、主体、授权范围、Run 绑定、资源归属及写审批。个人安装默认仅本人可见；机器凭据按用户和客户端独立签发。撤权下一次调用拒绝，未授权元数据不出现在目录。只读子任务仅在显式非空借出集全部只读、无副作用时并发，子历史隔离，预算计父级。同步、重算长任务、写清单、预测、回测、案例及快照创建均走写权限与幂等，未知结果先查状态。

| REST 例 | 行为 |
|---|---|
| GET /api/v1/capabilities | 返回市场、可用日期、能力、延迟、降级原因，单源就绪不代表全局就绪 |
| POST /api/v1/snapshots | 输入标的集、模式、截至时刻，生成固定清单、缺口和 snapshot_id |
| GET /api/v1/hot-money/boards?date=2026-03-20&window=single_day | 返回事件、覆盖、分页游标；历史查询绑定快照，拒绝晚于截点的日期 |
| GET /api/v1/hot-money/seats/{id}/profile | 输入窗口、市场与快照，返回分子、分母、样本、置信度及证据 |
| GET /api/v1/evidence/{id} | 授权后返回来源、页码、版本、输入和计算摘要，受限载荷脱敏 |
| POST /api/v1/backtests、GET /api/v1/jobs/{id} | 写入使用 Idempotency-Key，同主体同键同参复用任务，异参冲突；202 返回 job_id、进度、取消与结果链接 |

所有查询返回 data、snapshot_id、as_of、quality、evidence_ids、warnings、next_cursor、request_id。区分无权、输入错误、日期不支持、缺历史、来源限流、部分可用和 capability_planned。按证据、任务和请求关联审计。举例，快照 s1 → 榜单 b1 → 席位 e1 → 风格计算 e2(inputs=[e1,…]) → 报告带引用；数据更正后重新查询创建 s2，旧报告仍指向 s1。

## MCP 目录

沿用原八类能力作为分组，服务按用途和权限投影，基础目录控制在约 15–25 个工具，情绪、热点、复盘和游资扩展按绑定启用。以下为操作名，避免同一能力重复注册。读取只使用就绪数据；缺口返回类别、区间和预算；凭 sync.submit 另交临时同步，完成后新建快照。延期或转入清单另验 watchlist.write，禁止自动转长期。纯计算可记录系统审计与不可变结果缓存，不产生用户业务写入。

| 范围 | 操作 |
|---|---|
| market.read | search_instruments、get_market_snapshot、get_price_history、get_sector_analysis、get_market_flows、get_special_trading，含日历、历史成分、热点与六池 |
| fundamentals.read | get_fundamentals、get_corporate_actions、get_shareholder_analysis，含同行、预测、汇率与宏观 |
| documents.read | search_disclosures、read_document、get_evidence，含调研、公告、研报和问答 |
| analytics.compute | calculate、technical_analysis、valuation、screen_stocks、portfolio_analysis、evaluate_risk |
| quant.read / backtest.read | factor_analysis、模型目录及推理、DSL 校验、get_job、get_backtest_result、get_scorecard |
| sentiment.read | get_market_sentiment、get_sentiment_history、get_sentiment_cycle、get_limit_ladder、get_board_promotion、get_profit_effect（含亏钱效应） |
| hotspots.read | get_hot_themes、get_theme_profile、get_stock_hotspots、get_stock_attribution、get_event_calendar；get_theme_rotation 与游资共用一个注册，按授权投影字段 |
| review.read | get_daily_review，按日期和快照读取授权的复盘版本 |
| hot_money.read | get_dragon_tiger_board、get_stock_seat_history、search_traders、get_trader_profile、get_trader_activity、analyze_trading_style、get_seat_relationships、analyze_seat_structure、study_seat_events、get_hot_money_alerts、get_hot_money_evidence |
| 独立写范围 | snapshot.create、sync.submit、backtest.submit 对应 submit_backtest、prediction.write 对应 record_prediction、watchlist.write。admin.manage 默认仅管理界面，长事件研究另走作业提交 |

Nexus 使用持久化通用引用映射，将远端 ID 映射到 [E:n]，平台文本 [ID:n] 同时校验。父子调用以 Run、调用 ID 和证据 ID 原子去重分配，恢复仅加载已提交映射，取消后不发布。跨会话重新鉴权并重建短号。Nexus 展示详情链接，再增加带 schema_version 的通用指标、表格、图表、四象限决策卡、风险横幅、回测曲线和证据抽屉。复杂交互跳回观澜。个人资料、企业内部文档、方法论与受审记忆留在 Nexus。

## 研究模式与技能

| 档位 | 工作流 |
|---|---|
| L1 | 1–2 轮快照，展示价格时点、来源、缺口和风险 |
| L2 | 20 套 YAML 战法按条件路由，四象限展示趋势、资金、风险、纪律；均线与 ATR 生成观察位、次要位、止损、目标和盈亏比假设 |
| L3 | 自主财报深潜、公告和研报交叉核验，连续同工具 3 次且相似度达到 0.7 软提醒，步数、时间、成本达预算即停止并列缺项 |
| L4 | 同快照并行技术、财务、新闻、情绪、政策、游资、解禁分析师 → 多空辩论 → 总监综合 → 激进、保守、中性风险复核 |
| L5 | 12 种投资研究画像与 PEAD、Alpha158 等信号统一至 [-1,1]，按样本外 IC 和风险预算合成；long_only / long_short、单票和总敞口硬限制，输出模拟组合 |

保留 16 项基础技能。stock-analysis、market-review、tactical-playbooks、investment-masters、dcf-valuation、relative-valuation、earnings-analysis、financial-forensics、market-hotspots、dragon-tiger、chip-and-flow、announcements、macro-and-sector、portfolio-and-risk、quant-factor-research、backtesting。dragon-tiger 下提供 daily-dragon-tiger、hot-money-tracker、trading-style-analysis、seat-relationship-analysis、hot-money-replay、hot-money-event-study 六个可独立调用的专题流程。技能版本化、检疫导入、按能力绑定。政策分四级效力，区分短期脉冲与中长期结构影响。

建议战法目录为龙头、情绪周期、首板、二板、高位接力、分歧反包、弱转强、题材轮动、趋势容量、缩量回踩、放量突破、均线趋势、通道海龟、VCP、双底、背离、一阳穿三阴、缠论、波浪、事件驱动。画像候选为 Buffett、Munger、Graham、Lynch、Fisher、Greenblatt、Marks、Dalio、Soros、Druckenmiller、Wood、Damodaran 的公开方法研究模板。每项登记条件、输入、反例、失效边界和适用市场，禁止虚构本人观点。具体名单为待确认建议。

## 门禁、自动化与结算

完整性 → 来源时点 → 数值与引用 → 论据支持 → 风险规则。空报告、失败套话、伪造引用或计算不符允许一次修正，再失败显式降级。风控独立于模型，BIAS5 普通 5%、确认龙头 7%、极端 10% 作为待验证可配模板；退市风险、立案、关键证据缺失或必审超时下调 buy/add 至 watch/hold 并保留原建议、规则版本、理由和不可隐藏横幅。无模型时观澜也能运行规则。验收集覆盖 A/H、事实核对、有效引用目标 100%、工具选择、未来泄漏与风险绕过。

按日历执行 script_then_agent，预检自选涨跌幅、量比、观察位、新公告及游资提醒，无命中不调模型。命中后生成日内提醒或双市场盘后复盘，站内及可选企微、飞书、钉钉、微信逐渠道实测，按投递配置启用。

预测冻结意见、点位、快照、模型、技能版本、市场状态、置信度和基准。盘后 T+1/5/20/60 按交易所日历回填复权收益、相对沪深 300 或恒指的超额、观察位/止损触发、最大不利波动。按分析师、模型、技能、战法、环境和周期拆分；看多跑赢、看空跑输计方向正确，Hold 排除；五档有样本才检验平均超额单调性，单档不足 20 提示，报告校准曲线。Beta(15,15) 平滑的权重候选限 [0.83,1.20]，分析师按分日横截面秩 IC、t 统计与样本数评估，重叠周期标记不确定性。偏差案例只用当时材料生成 propose_memory_draft，人工确认后发布新版本，禁止静默改提示、权重、策略或记忆。

## 对话因子研究
独立 /mcp/quant 只接受 quant 令牌，/mcp 保留 probe。FastMCP 工具复用白名单公式校验、预览、任务和注册，按请求标识去重，只返回本通道研究摘要。技能通过 Nexus 既有发现与绑定机制运行，智能体提出假设，计算留在观澜。写操作由平台审批策略和用户意图约束。观澜不依赖 Nexus 运行包。
