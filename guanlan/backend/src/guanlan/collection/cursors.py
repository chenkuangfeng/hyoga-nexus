"""统一进度决策。对象键沿用 symbol，非股票可为市场空串、板块名、代码或目标组合。"""

from collections import Counter
from datetime import date

from .catalog import PRIMARY_PLAN
from .public_catalog import DATASETS, DEFAULTS

# 每个项目必须显式归类，避免新增接口默认为可跳过。
GROUPS = {
    "master": "证券 历史成分 代码沿革 交易规则 交易费用 互联互通资格",
    "calendar": "日历",
    "range": "日线 复权因子 交易状态 估值 资金分档 指数 指数估值 成分变更 行业日线 概念日线 龙虎榜 席位 两融 南向汇总 南向持股 沽空 大宗交易 互联互通机构统计 事件索引 回购 研报预测 调研 文件 股份解禁 股东增减持 风险事件 利率曲线",
    "intraday": "分钟 港股分钟 逐笔成交",
    "period": "股本 指标 财报头 财报原项 利润表 资产负债表 现金流量表 预告快报 分部经营 股东机构 股东户数 股份质押 公司行动 宏观发布",
    "cycle": "商誉减值专题 商誉减值预期专题 基金股票组合 基金行业配置",
    "live": "行情快照 热榜 市场汇总 交易时段状态 盘口档位 集合竞价 港股人气榜 盘口快照 分时成交明细 六类池 汇率",
    "whole": "盘前分钟 北交所两融标的 北交所两融汇总 北交所两融明细 全市场资金流 北向历史汇总 板块目录 行业资金排行 概念资金排行 行业成员 概念成员 中证指数估值 指数成分权重 中证调样公告 指数PB 社融 M2同比 PPI同比 出口同比 工业增加值同比 非制造业PMI IPO审核进度 深市互动问答 沪市互动问答 个股新闻 机构参与度 个股投票 港股盈利预测 AH配对比价 转债正股比价 转债价值序列 沪市ETF份额 深市ETF份额",
    "derived": "技术指标 筹码分布",
}
POLICY = {ds: kind for kind, names in GROUPS.items() for ds in names.split()}
if set(POLICY) != set(PRIMARY_PLAN) or sum(
    len(names.split()) for names in GROUPS.values()
) != len(PRIMARY_PLAN):
    raise RuntimeError("collection_policy_mismatch")


# 计划按整天控制低频逐股刷新，底层沿用原有分钟字段。
LOW_FREQUENCY = {ds: 7 for ds, kind in POLICY.items() if kind == "period" and ds != "宏观发布"}
LOW_FREQUENCY.update({"行业成员": 30, "概念成员": 7})
DEFAULT_REVISIONS = {ds: 30 for ds in LOW_FREQUENCY if POLICY[ds] == "period"}


def scope(dataset: str, provider: str) -> str:
    """复权因子口径和交易状态历史分别记账，防止回退源掩盖主源缺失。"""
    return {
        ("交易状态", "baostock"): "交易状态:baostock",
        ("复权因子", "eastmoney"): "复权因子:back_close_ratio",
        ("复权因子", "tushare_pro"): "复权因子:tushare_adj_factor",
    }.get((dataset, provider), dataset)


def objects(ds, symbols, targets):
    """按实际请求对象隔离刷新状态，新增基金、指数、板块不继承旧名单进度。"""
    if ds == "板块目录":
        return ["industry", "concept"]
    if symbols:
        return sorted(set(symbols))
    if ds in DATASETS:
        scope = DATASETS[ds].scope
        if scope in DEFAULTS or scope in targets:
            return sorted(set(targets.get(scope, DEFAULTS.get(scope, []))))
    return [""]


def fresh(db, dataset, market, keys, provider, start, end, minutes=None):
    """低频逐股按业务日期计算周期，扩档不受限。其他快照仍按同日同源判断。"""
    if dataset in LOW_FREQUENCY and (minutes is None or minutes >= 1440):
        days = minutes // 1440 if minutes else LOW_FREQUENCY[dataset]
        rows = db.execute(
            """SELECT symbol FROM collection_cursor WHERE dataset=%s AND market=%s
               AND symbol=ANY(%s) AND provider=%s AND last_refresh_date<=%s
               AND last_refresh_date > %s::date - %s::int
               AND (%s OR checked_from<=%s)""",
            (dataset, market, keys, provider, end, end, days, POLICY[dataset]=="whole", start),
        )
        return bool(keys) and {r["symbol"] for r in rows} == set(keys)
    rows = db.execute(
        """SELECT symbol FROM collection_cursor WHERE dataset=%s AND market=%s
        AND symbol=ANY(%s) AND provider=%s AND last_refresh_date=%s
        AND (%s OR checked_from<=%s)
        AND (%s::int IS NULL OR last_synced_at > clock_timestamp() - %s * interval '1 minute')""",
        (
            dataset,
            market,
            keys,
            provider,
            end,
            POLICY[dataset.split(":")[0]] in ("master", "whole"),
            start,
            minutes,
            minutes,
        ),
    )
    return bool(keys) and {r["symbol"] for r in rows} == set(keys)


def checked_empty(db, dataset, market, keys, provider, start, end):
    """只记录明确确认的空窗口，不虚构实收日期或覆盖已有实收统计。"""
    db.execute(
        """INSERT INTO collection_cursor AS c(dataset,market,symbol,provider,
           checked_from,checked_until,last_refresh_date)
           SELECT %s,%s,k,%s,%s,%s,%s FROM unnest(%s::text[]) k ORDER BY k
           ON CONFLICT(dataset,market,symbol) DO UPDATE SET
           provider=excluded.provider,checked_from=least(c.checked_from,excluded.checked_from),
           checked_until=greatest(c.checked_until,excluded.checked_until),
           last_refresh_date=excluded.last_refresh_date,last_synced_at=clock_timestamp(),
           updated_at=clock_timestamp()""",
        (dataset, market, provider, start, end, end, sorted(set(keys))),
    )


def refreshed(db, dataset, market, keys, provider, start, end, batch):
    """只登记返回有效行的对象，按批写入实收与检查边界，和业务表同事务提交。"""
    spans = {}
    wanted = set(keys)
    counts = Counter()
    for row in batch:
        key = keys[0] if len(keys) == 1 else row["b"].get("subject") or row["s"]
        if key not in wanted:
            continue
        day = date.fromisoformat(str(row["d"]))
        lo, hi = spans.get(key, (day, day))
        spans[key] = min(lo, day), max(hi, day)
        counts[key] += 1
    if not spans:
        return
    ordered = sorted(spans)
    db.execute(
        """INSERT INTO collection_cursor AS c(dataset,market,symbol,provider,checked_from,
            checked_until,last_refresh_date,earliest_date,latest_date,row_count)
        SELECT %s,%s,k,%s,%s,%s,%s,a,b,n FROM
            unnest(%s::text[],%s::date[],%s::date[],%s::int[]) t(k,a,b,n) ORDER BY k
        ON CONFLICT(dataset,market,symbol) DO UPDATE SET
            provider=excluded.provider,last_refresh_date=excluded.last_refresh_date,
            row_count=excluded.row_count,checked_from=least(c.checked_from,excluded.checked_from),
            checked_until=greatest(c.checked_until,excluded.checked_until),
            earliest_date=least(c.earliest_date,excluded.earliest_date),
            latest_date=greatest(c.latest_date,excluded.latest_date),
            last_synced_at=clock_timestamp(),updated_at=clock_timestamp()""",
        (
            dataset,
            market,
            provider,
            start,
            end,
            end,
            ordered,
            [spans[k][0] for k in ordered],
            [spans[k][1] for k in ordered],
            [counts[k] for k in ordered],
        ),
    )


def read(
    db, ds: str, market: str, symbols: list[str]
) -> dict[str, tuple[date | None, date | None]]:
    """市场级记录用空字符串，多个对象按固定主键顺序处理。"""
    keys = symbols or [""]
    rows = db.execute(
        """SELECT symbol, checked_from, checked_until
           FROM collection_cursor
           WHERE dataset=%s AND market=%s AND symbol=ANY(%s)""",
        (ds, market, keys),
    ).fetchall()
    return {r["symbol"]: (r["checked_from"], r["checked_until"]) for r in rows}


def advance(db, ds: str, market: str, symbols: list[str], lo: date, hi: date) -> None:
    """市场级记录用空字符串，多个对象按固定主键顺序处理。"""
    keys = symbols or [""]
    db.execute(
        """INSERT INTO collection_cursor AS c(dataset,market,symbol,checked_from,checked_until)
           SELECT %s,%s,code,%s,%s FROM unnest(%s::text[]) AS t(code)
           ON CONFLICT(dataset,market,symbol) DO UPDATE SET
             checked_from=least(c.checked_from,excluded.checked_from),
             checked_until=greatest(c.checked_until,excluded.checked_until),
             updated_at=clock_timestamp(),last_synced_at=clock_timestamp()""",
        (ds, market, lo, hi, sorted(set(keys))),
    )
