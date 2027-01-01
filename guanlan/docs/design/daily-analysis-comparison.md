# daily_stock_analysis 与观澜数据中心

核对本地版本 5c1671db。[DataFetcherManager](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/data_provider/base.py#L702) 本类定义 17 个公开 get_* 方法。下表去掉 get_ 前缀。预取、缓存、工具、其他服务和各供应商私有接口不计入。基本面与榜单会复用其他结果，17 不能解释为全项目独立数据表数量。

| 入口 | 内容 | 观澜对应与取舍 |
|---|---|---|
| daily_data、intraday_bars、realtime_quote | 日线、盘中柱、实时报价 | 日线、分钟、行情快照分开。保留源时间、成交量单位、复权和币种 |
| chip_distribution | 获利比例、平均成本、成本区间 | 保留量价、换手分母和股本变动，按算法版本计算筹码 |
| stock_name、belong_boards | 名称、所属板块 | 证券、代码沿革、同花顺板块目录及行业概念成员，保留失效记录 |
| main_indices、market_stats | 主要指数及市场汇总 | 指数收益类型、成分、汇总样本范围与覆盖率 |
| fundamental_context | 估值、增长、业绩、机构、资金、龙虎榜、板块及覆盖状态 | 保留财报头、原始科目与三表、每版披露和入库时间，按截止日期重建 |
| capital_flow_context、dragon_tiger_context | 资金摘要、近期上榜标记 | 分档资金、上榜事件和双侧席位明细，单独标记事后收益 |
| board_context、sector_rankings、concept_rankings、board_movers_sample_rankings | 板块上下文、行业榜、概念榜、异动样本 | 上下文复用行业榜。区分样本与完整排名，保存分类体系、名次和快照时刻 |
| hot_stocks、limit_up_pool | 人气榜、涨停与连板梯队，默认请求数分别为 10 和 20 | 热榜与六类池，按日按池校验总数及分页，榜外不推断无事件 |

[存储模型](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/src/storage.py)还包括新闻、基本面快照、市场情绪快照、回测、组合与会话等。观澜[字典](collection-fields.csv)按业务事实、版本和覆盖拆分，含规划项，不能用分组数衡量已实现覆盖。对方的实时行情、分时、筹码和分析上下文已有代码，观澜当前联网仅支持不复权日线。

## 多源与限流

- 参考 [日线健康状态](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/data_provider/base.py#L736) 的连续失败阈值 3、冷却 300 秒，以及 [Tushare 分钟计数](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/data_provider/tushare_fetcher.py#L578)。观澜将单次 HTTP 429 视作明确限流，普通空页不触发整家供应商冷却。具体行为见[日线来源](daily-sources.md)。
- 候选链按市场验收。沪深可对照东财、腾讯、BaoStock，北交所需验证新旧代码，港股需核对柜台与交易币种。通过不同 SDK 访问同一上游仍共享供应商限额。未验证来源不提供启用开关。
- 后续按供应商记录成功率、耗时、空页率、覆盖日期、冷却截止与失败类别。多任务并发前需要跨进程配额协调。当前日线仅允许一个在途任务。
