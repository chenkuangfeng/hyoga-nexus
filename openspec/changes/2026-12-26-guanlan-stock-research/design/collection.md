# 后续跟踪与采集模板

## 五层范围

[已实施的五层范围与默认开关](../../../../guanlan/docs/design/research.md)与原有分组计划独立。下述为目标模板，受来源验证和授权限制。市场公共任务独立于清单，其他任务必须能追溯到有效成员、事件规则或授权请求。表中时间为目标窗口，实际可得性见覆盖日历。模板可克隆为自定义策略，逐项设置数据类别、周期、历史长度、自动同步和有效期。

| 层 | 默认采集 | 边界 |
|---|---|---|
| 公共 | 证券字典、上市退市状态、日历、指定基准指数、市场涨跌与成交汇总、六类涨跌停池、每日完整 A 股龙虎榜、行业概念目录、热门题材和人气榜、重大事件元数据 | 优先聚合或榜单接口。无聚合接口时标缺口，不遍历字典逐股请求。历史榜单回补不触发历史成分逐股回补 |
| 精养 deep | 基础资料、日线与复权、PIT 三表及指标各 10 年，股东机构、预告、分红、资金、技术与筹码；定期报告 5 年、重要公告和调研 1 年、研报 6 个月 | 分钟线单独开关，开启后默认 5 分钟线 90 天。文件受来源授权限制 |
| 轻养 light | 基础资料、日线与复权 3 年、基础财务指标和技术指标 | 默认关闭分钟、完整财务和 PDF；资金、股东、筹码可选 |
| 动态 dynamic | 命中规则后补最近 250 个交易日日线与复权、基础资料、技术指标、资金，跟踪事件后续表现 | 财务、筹码、分钟和事件公告按需；不自动抓财报和券商研报 |
| 临时 temporary | 只补本次授权研究缺少的标的、类别和区间 | 默认缓存 7 个自然日，无周期任务；用户可延长或转入指定清单 |

周月线从日线聚合。全市场个股历史、财务、分钟线、逐笔、资金流、复权、技术指标、因子和 PDF 均不自动展开。完整市场研究须独立声明范围、用途与预算，不能从切换视图或一次搜索隐式开启。

## 动态股票池

关注席位上榜、连续涨停至少两板、重点题材核心候选默认启用。高度核心由当时板块与市场排名确定；人气前 50 和自定义异动可选。每条规则有开关、条件、优先级、最大标的数、数据模板、回补窗口和有效期。按标的交易所日历计，触发日为第 1 日，关注席位和高度核心 30 日，连板和题材重点 20 日，人气和异动 10 日，其他默认 30 日。新事件可续期，相同事件重放不续期。

先用公共榜单发现事件，重点题材只展开配置数量的成分，按高度、成交、涨幅、关注席位和自选交集筛选。每主体跨规则去重后最多 300 只活跃动态股票。保留未过期成员，新增按优先级、事件时间、证券 ID 排序；超限保留榜单和缺口，排队项到期重验，不自动扩容。后续 T+1/3/5/10 缺行情时显示未覆盖，不为补齐统计无限延长订阅。记录命中与未纳入数量，区别全部上榜样本和已补行情子样本。

## 需求合并与回收

1. 保存模板版本、成员生效区间、规则事件 ID 和临时授权范围。手工清单、指数/行业订阅、动态及临时需求按可共享权限域、证券、数据类型、频率、口径与来源授权分组。仅合并兼容区间，保留各自到期时间，短期扩展不得永久抬高长期模板。
2. 期望区间减已验证覆盖，加上来源修订与失效区间；预估新增标的、请求数、存储与缺口。仅为缺口派发幂等作业。执行前复查剩余需求及预算，处理退池、撤权和并发导入。历史查询仅使用可证明当时有效的版本。
3. 删除成员、关闭规则或到期即重算需求。仍有订阅的类别继续更新，其余停止并取消未执行分片。长期历史默认保留，仅回收过期且无引用的缓存；报告、证据、案例、回测清单及快照引用受保护，来源保留期限优先，过期受限载荷标不可用。
4. 默认并发上限 4，服从更低的来源限额。采集存储预算 300 GB、卷保留 50 GB，可按设备调低预算。按实际可用空间减在途预留双重检查，优先暂停历史回补、动态扩展与临时大文件，不能满足保留空间时阻止新增落盘并告警，不自动删历史。展示阻塞原因、可回收量和手动恢复入口。

## 建议配置（待实现）

```toml
[collection]
mode = "watchlist"
full_market_history = false
full_market_financials = false
full_market_minutes = false
full_market_documents = false

[collection.market]
instruments = true
calendar = true
major_indices = true
market_summary = true
limit_pools = true
dragon_tiger_board = true
hot_themes = true
popularity_rank = true

[collection.deep]
daily_history_years = 10
financial_history_years = 10
minute_enabled = false
minute_history_days = 90
annual_report_years = 5
announcement_years = 1
research_report_months = 6

[collection.light]
daily_history_years = 3
financial_metrics = true
documents = false
minute_bars = false

[collection.dynamic]
enabled = true
max_instruments = 300
daily_history_trading_days = 250
retention_trading_days = 30
tracked_hot_money = true
consecutive_limit_stocks = true
hot_theme_leaders = true

[collection.temporary]
enabled = true
retention_days = 7
auto_promote = false

[collection.sentiment]
mode = "lightweight"

[collection.resources]
max_concurrency = 4
max_storage_gb = 300
minimum_free_space_gb = 50
```

## 日线数据源分层

参考 daily_stock_analysis 的 BaseFetcher、DataFetcherManager 与 TencentFetcher。按数据品类定义最小协议，日线适配器负责固定地址和原始字段映射，统一校验不复权、证券、币种及 OHLC。注册表限定已验证市场和顺序。任务内对可恢复错误换源，限流后停用同一供应商所有入口，身份与口径异常终止。每次尝试前和落库前复核资格与租约。按页记录来源尝试，价格版本保留实际来源，相同价格不重复写入。备用入口与独立供应商分别标识。
