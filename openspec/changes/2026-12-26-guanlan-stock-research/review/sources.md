# 源码核对与设计依据

以下链接固定到本次检出的提交。核对范围为所列实现、测试或说明，未运行上游系统。OpenBB 及前端三个项目取临时副本，其余来自本地 finance-quant。仓库版本仅用于追溯设计依据，产品依赖须另做兼容验证。

| 项目与版本 | 文件 | 对设计的影响 |
|---|---|---|
| akshare 2ea08ff | [stock_lhb_em.py L782](https://github.com/akfamily/akshare/blob/2ea08ff44512a9b0c008cd4ff77463b940959c7e/akshare/stock_feature/stock_lhb_em.py#L782) | 买卖分接口且明细按列位置改名；使用字段映射和契约样本，隔离排行里的事后收益。 |
| TradingAgents-astock dd85c9d | [a_stock.py L3224](https://github.com/simonlin1212/TradingAgents-astock/blob/dd85c9d62fec6fefafc3ca90c216c76e108c380e/tradingagents/dataflows/a_stock.py#L3224) | 最近一日查询再取前五会丢失多原因上下文；按披露事件保留完整分页。历史警告提升为数据层拒绝。 |
| TradingAgents-astock dd85c9d | [performance.py L168](https://github.com/simonlin1212/TradingAgents-astock/blob/dd85c9d62fec6fefafc3ca90c216c76e108c380e/tradingagents/performance.py#L168) | 评级档位不齐不判单调；增加分档样本量、基准和时间控制。 |
| TradingAgents-astock dd85c9d | [hot_money_tracker.py L18](https://github.com/simonlin1212/TradingAgents-astock/blob/dd85c9d62fec6fefafc3ca90c216c76e108c380e/tradingagents/agents/analysts/hot_money_tracker.py#L18) | 提示词组织分析工具；席位关联与风格改为独立统计，禁止由角色提示推定身份。 |
| TradingAgents d25ed95 | [evidence-store.ts L1](https://github.com/TauricResearch/TradingAgents/blob/d25ed9596a620534371509bad36966af32d732e0/src/tools/evidence-store.ts#L1) | 会话证据保留调用、输入、摘要、载荷可见性及提交语义；拆为观澜长引用与平台短号。 |
| TradingAgents-CN 7f7afac | [quality_gate.py L59](https://github.com/hsliuping/TradingAgents-CN/blob/7f7afac61695d599edb7b579af004c236d940aa2/core/agents/quality_gate.py#L59) | 长度、失败标记与重试分级只能证明形式完整，追加数值、时点和论据核对。 |
| daily_stock_analysis 5c1671d | [risk_override.py L241](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db5c57be4a26f801468235897330555ef4/src/agent/risk_override.py#L241) | 区分风险证据、触发条件和信号调整，记录原信号和最终应用结果。 |
| ai-hedge-fund 4b9a91e | [analysts.py L104](https://github.com/virattt/ai-hedge-fund/blob/4b9a91e472baa05fe7c6fed0804fee8370b2fdb0/hedge_fund/scorecard/analysts.py#L104) | 按日期计算秩相关和 IC t 值；保留并列秩、零方差及样本不足分支。 |
| dexter 534f6be | [SKILL.md L99](https://github.com/virattt/dexter/blob/534f6be455523c5926eba72bdaf4f914555be5c9/src/skills/dcf/SKILL.md#L99) | 敏感性矩阵和 EV 复核属于技能说明；落实为后端同口径校验。 |
| FinceptTerminal 33f9e41 | [dcf_model.py L188](https://github.com/Fincept-Corporation/FinceptTerminal/blob/33f9e4100cc8943922a882cc7302152a0cc6d0e2/fincept-qt/scripts/Analytics/corporateFinance/valuation/dcf_model.py#L188) | 终值函数对 WACC 与增长率关系做约束；共用计算服务并保留假设来源。 |
| qlib 5435523 | [pit.py L25](https://github.com/microsoft/qlib/blob/54355232463878d2eebb91fe0ee5fa7fa1f5976c/qlib/data/pit.py#L25) | 按日历逐时点加载；增加更正版本和系统实际观测时间。 |
| qlib 5435523 | [exchange.py L149](https://github.com/microsoft/qlib/blob/54355232463878d2eebb91fe0ee5fa7fa1f5976c/qlib/backtest/exchange.py#L149) | 限价可按不同条件配置；使用按日期和板块生效的规则。 |
| vnpy 799f1db | [backtesting.py L907](https://github.com/vnpy/vnpy/blob/799f1db7b46e9d71e1362927a0af9eab00c62ae4/vnpy/alpha/strategy/backtesting.py#L907) | 持仓与当日交易盈亏分拆；加入汇率、费用和公司行动对账。 |
| backtrader b853d7c | [bbroker.py L592](https://github.com/mementum/backtrader/blob/b853d7c90b6721476eb5a5ea3135224e33db1f14/backtrader/brokers/bbroker.py#L592) | 父单成交激活子单，子单成交撤销兄弟单；补同 Bar 顺序不明测试。 |
| ta-lib-python 47f855c | [_abstract.pxi L340](https://github.com/TA-Lib/ta-lib-python/blob/47f855c53b4174350a369e3bc4722f15a888ed29/talib/_abstract.pxi#L340) | lookback 随参数变化，按实际配置取值。 |
| ta-lib-python 47f855c | [test_func.py L105](https://github.com/TA-Lib/ta-lib-python/blob/47f855c53b4174350a369e3bc4722f15a888ed29/tests/test_func.py#L105) | EMA 不稳定期改变有效输出起点，进程启动固定设置。 |
| OpenBB 97d575e | [fetcher.py L42](https://github.com/OpenBB-finance/OpenBB/blob/97d575ea360144bafb71e986040f27f9df5d6cef/openbb_platform/core/openbb_core/provider/abstract/fetcher.py#L42) | Fetcher 支持同步或异步提取，采用查询、提取、转换三段并附加来源。 |
| pro-components c3c6f72 | [useFetchData.tsx L212](https://github.com/ant-design/pro-components/blob/c3c6f72b34c1ef467138bd5e1378b4ae48693c50/src/table/useFetchData.tsx#L212) | 内含轮询、AbortSignal 和状态更新；用受控表格避开双重请求。 |
| query 2bd4cd0 | [queryObserver.ts L166](https://github.com/TanStack/query/blob/2bd4cd05a74f38f5ad147567939ce3edb967efbf/packages/query-core/src/queryObserver.ts#L166) | 观察器管理 stale 和刷新计时器；集中在查询层处理可见性、订阅和刷新。 |
| KLineChart 4a67cb9 | [Chart.ts L1327](https://github.com/klinecharts/KLineChart/blob/4a67cb9c0ac5395b0f0c65197ba5c1230b09cda0/src/Chart.ts#L1327) | 图表维护内部订阅、面板和存储；React 卸载必须通过公开释放接口清理。 |
