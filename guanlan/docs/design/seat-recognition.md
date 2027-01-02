# 席位识别与更新

「龙虎榜研究 → 席位分析」选择市场、截至日期和统计窗口，点击「识别并更新席位」。结果区显示来源版本、各类型数量、新增、更新、保留、冲突和未匹配数。点击席位查看证据，在标注区可修订类型、名称、依据、置信度和有效期。普通刷新只读本地数据。

## 数据与边界

[识别接口](../../backend/src/guanlan/dragon/recognition.py)为登录后的 `POST /api/v1/dragon/recognize`，输入 `market`、`day`、`window`，窗口为 5、20、60、120 或 250 个开市日。复用席位分析的授权范围与单日披露，排除区间榜、冲突和孤立席位。只下载公开名录，不外发本地证券、交易、关注或资料，不触发行情采集。

- 机构专用、匿名机构按股票和榜侧统计，不拼接个人或机构。空代码、0、99999 等占位值不建立档案。
- 明确的基金、保险或社保专用归机构。沪股通、深股通归陆股通，仅表示交易通道。外资仅匹配明确的境外机构或 QFII 等标识，不凭券商名称推断资金国籍。券商自营须有自营标识。
- 游资和量化使用 [quantskills 公开席位观测](https://github.com/quantskills/skill-b7-lhb-monitor/tree/main/开发产物/references/seat_data)。选择不晚于截至日的最新发布版本，联网失败使用[随包副本](../../backend/src/guanlan/dragon/seat_data/README.md)。早于 2026-06-24 时仅按披露名称判断。来源没有持续更新承诺。
- [名录匹配](../../backend/src/guanlan/dragon/seat_directory.py)统一全半角和空白，要求营业部全称一致、标签现行、A 级且至少两次独立观测。游资包括地域群体，量化仅接收明确的量化标签。其他策略、同码多名或多个强候选均不自动归属。名称规则与名录匹配分别用 100、80 标记证据强度，不代表身份概率或投资评分。

## 游资名来源核验

自动更新需要可按授权批量获取的游资名、营业部全称或稳定代码、交易日或名录版本。分类标签、营业部简称和组合介绍不能单独作为具名归属证据。

| 来源 | 核验范围与限制 |
| --- | --- |
| [东方财富](https://data.eastmoney.com/Stock/tradedetail.html) | 抽查买卖榜 `RPT_BILLBOARD_DAILYDETAILSBUY`、`RPT_BILLBOARD_DAILYDETAILSSELL`，活跃、统计、明细 `RPT_OPERATEDEPT_ACTIVE`、`RPT_OPERATEDEPT_LIST_STATISTICS`、`RPT_OPERATEDEPT_TRADE_DETAILSNEW` 及排行 `RPT_RATEDEPT_RETURNT_RANKING`。六表均未见游资名字段，部分报表的 `ORG_NAME_ABBR` 为营业部简称。 |
| [同花顺](https://data.10jqka.com.cn/market/longhu/code/002493/) | “知名游资”“一线游资”为类别，页面甚至给沪股通专用展示此类标签。不得覆盖通道分类。 |
| [开盘啦](https://www.kaipanla.com/article/39874) | 官方介绍有知名游资组合和席位标签，未核实可免费批量获取映射的公开接口。 |

## 版本与存储

[迁移 060](../../migrations/versions/060_seat_recognition.py)扩展 `lhb_seat` 的六个明细字段。类型、名称和依据独立写入 `dragon_seat_profile`，`automatic` 区分自动资料和人工标注，`directory_day` 保存名录日期。关注、评分、风格与原始明细不随识别改动。

结果从所选截至日生效。同日重复执行不增加相同版本，后续变化按起始日另存，不跨越已存在的未来版本。人工资料优先于自动资料，同类取最近生效版本。存在人工记录或研究结果时跳过更新。冲突、未命中或退回较旧名录不会删除已有资料。需要核实时以席位披露和人工证据为准。

验证见[识别与采集测试](../../tests/test_seat_recognition.py)和[页面测试](../../frontend/dragon.spec.ts)。

## Python 单日查询

[查询封装](../../backend/src/guanlan/dragon/panda_lhb.py)复用 [B7](https://github.com/quantskills/skill-b7-lhb-monitor) 的查询方式。在独立研究环境安装 `panda-data` 和观澜后端，由调用方通过可信 HTTPS 网关完成 SDK 登录。无需在观澜服务中保存 PandaData 账号。

```python
from datetime import date
import panda_data
from guanlan.dragon.panda_lhb import fetch_day

# 使用本进程已登录的 SDK
board = fetch_day(panda_data, date(2026, 12, 31))
print(board.directory_day, board.directory_source)
print(board.seats[["symbol", "stock_name", "side", "agency", "seat_type", "hot_money_name"]])
```

SDK 通过 POST 查询异动 `/abnormal/getAbnormalData`、买卖榜 `/abnormal/getAbnormalDetailData`（按 buy、sell 分两次）及股票名 `/multi/getStockDetail`。股票名取基础资料，可能与历史简称不同。异动保留在 `events`，明细保留在 `seats`。接口只提供营业部原文，游资名沿用截至日名录规则，冲突见 `label_conflict`。查询异常向调用方传播。该工具不写库，现有识别按钮仍使用本地东财披露。
