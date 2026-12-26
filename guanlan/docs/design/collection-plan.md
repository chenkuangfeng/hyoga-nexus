# 观澜数据中心采集清单

[六类任务、数据浏览和首批六个来源的实际覆盖](grouped-collection.md)

[daily_stock_analysis 的 17 个取数入口与观澜对应关系](daily-analysis-comparison.md)

[下载字段字典](collection-fields.csv) · [当前日线能力](daily-sources.md) · [五层采集窗口](../../../openspec/changes/2026-12-26-guanlan-stock-research/design/collection.md)

范围为沪深京 A 股和港股。CSV 每行一个数据集字段，可按批次、市场、范围和频率筛选。候选来源代表拟核验的渠道，字段名是观澜建议口径。现有腾讯清单日线已取日期、开收高低及证券、币种信息，腾讯两个入口共用供应商。其余字段需按市场逐项验源。此清单不启动采集。

## 量化研究口径

- 按历史交易日恢复可交易证券、曾用代码、退市对价、成分变更和当日有效费用。规则与成交可行性分开，开市不代表有足够流动性。
- 财务和宏观数据留原始发布版及更正版本。因子训练只使用预测时点已公开的数据，未来收益单独作为标签。复权锚点、基准类型、汇率和利率需与回测时点一致。
- 行情快照、盘口、逐笔与竞价需另验时钟精度、授权、序列连续性和容量。快照不得倒推历史盘口。研究产物另存样本集版本、特征窗口、计算代码版本和数据摘要。
- [分层订阅](research.md)按模板与有效授权补缺，计划任务保留独立范围。字典条目不自动触发采集。

## 先接什么

| 顺序 | 数据集与窗口 | 解决的问题 |
|---|---|---|
| P0 首先建档 | 证券、交易所日历、清单交易状态、覆盖记录。先取当前全量字典，再核历史更名、退市、代码复用和半日市 | 区分未上市、停牌、休市和漏采，避免误补 |
| P0 同期每日留存 | 收盘后抓市场汇总、指定指数、六类池、龙虎榜及席位、板块目录、热榜、事件索引，披露更新后重查。历史成分限指定指数和板块 | 优先保存滚动窗口和只有当日快照的数据。首次观测前未知，不用今日名单倒填 |
| P0 补齐清单 | 先验证不复权量价，再补股本、公司行动与因子。精养十年、轻养三年、动态 250 个交易日，受上市日与源覆盖约束 | 让成交量、换手、复权收益可复核。原价始终独立保存 |
| P1 研究输入 | 精养按披露补三表、股东、预告快报，轻养取基础指标。按市场补估值、汇率、资金、两融、南向、沽空和回购 | 区分报告期、市场已知时间和系统实际取得时间。南向净买入和持股变化分别记录 |
| P2 按需 | 分钟线默认关闭，开启后先取 5 分钟 90 天。精养定期报告五年、重要公告和调研一年、研报半年，下载须有授权 | 高频和文件单独计预算，文件失败仍保留索引 |

P0–P2 是数据接入顺序。公共任务只读字典、汇总、榜单及其限定明细，不能逐股展开。缺全市场聚合时显示未覆盖。清单、事件和临时授权按五层计划裁剪。市场列“双”表示两个市场都有需求，各市场可分别缺失。

## 四个项目如何取数

以下按本地检出的源码版本核对。多个项目可能共用上游，独立性按实际供应商判断。

| 项目和入口 | 请求与返回 | 观澜处理 |
|---|---|---|
| AKShare [A 股](https://github.com/akfamily/akshare/blob/2ea08ff/akshare/stock_feature/stock_hist_em.py#L952) / [港股](https://github.com/akfamily/akshare/blob/2ea08ff/akshare/stock_feature/stock_hist_em.py#L1395) | 东财 K 线按逗号拆列。日期、开、收、高、低、量、额、振幅、涨幅、涨额、换手。A 股补代码，港股按日期索引截窗 | 保留请求证券和原列顺序，校验列数与 OHLC。代码独立核验。复权价格序列不能直接充当因子 |
| AKShare [六类池](https://github.com/akfamily/akshare/blob/2ea08ff/akshare/stock_feature/stock_ztb_em.py#L24) | 涨停、昨日涨停、强势、次新、炸板、跌停按日分接口。最新价除以 1000，封板时刻补足六位，涨停统计由 days 和 ct 组成。炸板和跌停代码用 timedelta(days=30)，报错写交易日 | 回补按自然日边界实测。不要对已转换价格重复缩放。池型参与去重，连板数和近几日几板分列，非适用字段留空 |
| AKShare [港股三表](https://github.com/akfamily/akshare/blob/2ea08ff/akshare/stock_fundamental/stock_finance_hk_em.py#L17) | 先取 REPORT_LIST，再按 REPORT_DATE 查 STD_ITEM_CODE、STD_ITEM_NAME、AMOUNT。目录有 CURRENCY、ACCOUNT_STANDARD，币种映射按报告日取首条 | 留存报表头与原科目，再映射标准三表。币种冲突隔离，报告日不能代替披露日，未披露季度标 period_not_disclosed |
| daily_stock_analysis [日历](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/data_provider/tushare_fetcher.py#L628) / [市场统计](https://github.com/ZhuLinsen/daily_stock_analysis/blob/5c1671db/data_provider/tushare_fetcher.py#L1290) | trade_cal 示例指定 SSE，读取 cal_date、is_open。daily 以 ts_code 左连 stock_basic 名称，amount 乘 1000，异常原值保留后再统计 | 各交易所单独验日历。千元转换仅用于已确认接口，异常金额计缺口。借鉴汇总校验，公共任务不因此持久化全市场个股日线 |
| TradingAgents-astock [席位](https://github.com/simonlin1212/TradingAgents-astock/blob/dd85c9d/tradingagents/dataflows/a_stock.py#L3224) 与 AKShare [买卖榜](https://github.com/akfamily/akshare/blob/2ea08ff/akshare/stock_feature/stock_lhb_em.py#L780) | 前者取最近上榜日，按代码和日期分别查 BUY、SELL，取前五，将 BUY、SELL、NET 转万元并对空值补零。后者分买卖报表，请求第一页 500 行 | 按证券、披露日、统计区间和原因识别事件，抓全分页。保留双侧排名和金额原精度，无法匹配原因的席位单列待核，不复制到每个原因。双侧同席不能重复累计 |
| ai-hedge-fund [数据模型](https://github.com/virattt/ai-hedge-fund/blob/4b9a91e/hedge_fund/data/models.py#L19) | /prices 返回 OHLCV 和 time，/prices/snapshot 只有最近成交与日变化等。FinancialMetrics 以 ticker、report_period、period 为必需字段，filing_date、filing_datetime、ROE 等允许为空 | 借用历史、快照、披露三种时间语义。该模型不能证明 A/H 覆盖。缺披露证据的指标禁止进入历史研究 |

## 字段使用与验收

- 每行继承共用溯源字段。业务键区分事实，另按来源和修订号保留版本。证券 ID 对应独立挂牌柜台，代码保留前导零。有效期左闭右开，同一发行人的 A/H 可关联。历史成分权重变化另开有效期。
- 日线 adjust 取 none。价格按报价币种每股，金额按原币基本单位，比例 5% 存 0.05。港股每手股数按当日有效值，确认源单位为手才折算。财报币种独立于交易币种，跨币种比较须关联相应定盘时点。指数用点。缺单位时只留原值并标未核。
- “按适用性”需区分制度不适用、源无字段、解析失败、尚未披露。港股不套用 A 股涨跌停。行情和财务金额需要币种，降级必须说明原因。历史研究要求本版公开时间不晚于截止时刻，只有披露日时不能推定开盘可见。系统回放另查入库时间。
- 周月线、技术指标、筹码分布、板块广度、席位溢价和一致预期在本地计算，保留输入版本、窗口、算法和样本数。缺必要输入则标缺口。供应商估值或比率与自算结果分开，榜单事后收益仅用于后验评估。
- 各源按市场保存正常、空页、分页、单位异常和修订样本。记录入口、原字段、转换、最早及最晚日期、权限、失败原因。日线验停牌与除权日，汇总验涨跌平停及未知数与总数，榜单验多原因和断页，财报验盘后更正前后。预期数未知时不得显示 100% 覆盖。
