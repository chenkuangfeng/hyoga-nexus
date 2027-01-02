"""向量计算历史截面，保留条件与评分的时间边界。"""

import operator
from datetime import date
from functools import reduce

import numpy as np
import pandas as pd

from ..selection.store import Gap
from .factors import compute
from .signals import generate
from .snapshots import verified_history
from .supplement import members, supplement


def industries(db, days):
    """仅在成分观测日更新映射，按日共享不变的快照。"""
    rows = db.execute(
        """SELECT subject,business_date,array_agg(lpad(record_id,6,'0')) codes
      FROM public_ths_industry_members WHERE provider='ths' AND business_date<=%s AND record_id ~ '^[0-9]{1,6}$'
      GROUP BY 1,2 ORDER BY business_date DESC""",
        (days[-1],),
    ).fetchall()
    latest = {}
    mapping = {}
    result = {}
    for day in days:
        changed = False
        while rows and rows[-1]["business_date"] <= day:
            row = rows.pop()
            latest[row["subject"]] = row["codes"]
            changed = True
        if changed:
            mapping = {s: k for k in sorted(latest, reverse=True) for s in latest[k]}
        result[day] = mapping
    return result


def restrict_industries(pool, sectors, subjects):
    """逐日在已有股票池上取行业交集，无历史映射的证券不能入池。"""
    for day in pool.index:
        pool.loc[day] &= np.array(
            [sectors[day].get(symbol[3:]) in subjects for symbol in pool.columns],
            dtype=bool,
        )


def prediction(db, inputs, version, live):
    """历史禁止调用最终模型。当天按模型原股票池重新过滤。"""
    f, raw, eligible = inputs
    frame = pd.DataFrame(np.nan, index=eligible.index, columns=eligible.columns)
    if live:
        row = db.execute(
            "SELECT artifact->'features' features,artifact->'universe' pool,artifact->'learning'->>'transform' AS transform FROM quant_model WHERE id=%s AND parent IS NULL",
            (version,),
        ).fetchone()
        if not row:
            raise Gap("找不到通用模型")
        if (
            row["pool"]["include_bj"]
            and not eligible.columns.str.startswith("BJ.").any()
        ):
            raise Gap("该模型依赖沪深京股票池，请在策略中包含北交所")
        mask = raw.get("base_pool", eligible) & (
            raw["amount"].rolling(20).mean() >= row["pool"]["amount"] * 10000
        )
        if not row["pool"]["include_bj"]:
            mask.loc[:, mask.columns.str.startswith("BJ.")] = False
        supplement(
            db,
            inputs,
            [
                *row["features"],
                "VAL.market_cap" if row["transform"] == "市值中性" else None,
            ],
        )
        values = generate(db, (f, raw, mask), version)["values"]
        frame.iloc[-1] = pd.Series({s: v["base"] for s, v in values.items()}).reindex(
            frame.columns
        )
    else:
        model = db.execute(
            "SELECT * FROM quant_model WHERE id=%s AND parent IS NULL", (version,)
        ).fetchone()
        if not model:
            raise Gap("找不到通用模型")
        for row in verified_history(db, model):
            if row["symbol"] not in frame:
                continue
            values = {
                date.fromisoformat(x[1]): x[2]
                for x in row["samples"]
                if x[2] is not None
            }
            if values:
                frame[row["symbol"]] = pd.Series(values)
        if not frame.notna().any().any():
            raise Gap("所选窗口没有样本外预测，请调整截止日和历史长度")
    return frame


def rank_panel(db, inputs, spec, live=False):
    """先过滤，再对各评分项按当日截面百分位加权，缺失不补零。"""
    f, raw, eligible = inputs
    c = f["close"]
    vol = c.pct_change(fill_method=None).rolling(20).std()
    sectors = industries(db, c.index)
    keys = set(spec.entry.keys() + spec.exit.keys() + [w.field for w in spec.weights])
    if len(keys) * c.size > 120_000_000:
        raise Gap("因子矩阵过大，请减少评分项或缩短历史")
    if spec.min_cap:
        keys.add("VAL.market_cap")
    supplement(db, inputs, keys)
    pool = eligible.copy()
    if spec.min_cap:
        pool &= f["VAL.market_cap"] >= spec.min_cap * 1e8
    if spec.indices:
        members(db, pool, spec.indices)
    if spec.concepts:
        members(db, pool, spec.concepts, True)
    if spec.age:
        pool &= raw["age"] >= spec.age
    if spec.symbols:
        pool.loc[:, ~pool.columns.isin(spec.symbols)] = False
    if spec.sectors:
        restrict_industries(pool, sectors, spec.sectors)
    cache = {**f, "amount": raw["amount"], "turnover": raw["turnover"], "波动率": vol}
    for key in keys - cache.keys():
        if key.startswith("#"):
            cache[key] = prediction(db, inputs, int(key[1:]), live)
        elif key.startswith("均价"):
            cache[key] = c.rolling(int(key[2:])).mean()
        elif key == "前20日最高":
            cache[key] = f["high"].shift().rolling(20).max()
        elif key == "量比":
            cache[key] = f["volume"] / f["volume"].shift().rolling(5).mean().replace(
                0, np.nan
            )
        elif key == "20日涨幅":
            cache[key] = c / c.shift(20) - 1
        else:
            cache[key] = compute(key, f)

    def evaluate(node, default):
        if node.children is not None:
            if not node.children:
                return pool if default else pool & False
            return reduce(
                operator.and_ if node.join == "全部" else operator.or_,
                (evaluate(x, default) for x in node.children),
            )
        delta = cache[node.field] - (
            cache[node.value] if isinstance(node.value, str) else node.value
        )
        if node.op == "上穿":
            return (delta > 0) & (delta.shift() <= 0)
        if node.op == "下穿":
            return (delta < 0) & (delta.shift() >= 0)
        return {
            ">": operator.gt,
            "<": operator.lt,
            "=": operator.eq,
            ">=": operator.ge,
            "<=": operator.le,
        }[node.op](delta, 0)

    # 日期范围独立于选股结果，避免以第一次/最后一次命中策略来裁剪历史。
    calendar = eligible.any(axis=1)
    for key in keys:
        if key.startswith("#"):
            calendar &= cache[key].notna().any(axis=1)
    exit_mask = evaluate(spec.exit, False)
    pool &= evaluate(spec.entry, True) & ~exit_mask
    score = raw["amount"].where(pool).rank(axis=1, pct=True)
    if spec.weights:
        score = sum(
            w.weight * cache[w.field].where(pool).rank(axis=1, pct=True)
            for w in spec.weights
        ) / sum(abs(w.weight) for w in spec.weights)
    change = c.pct_change(fill_method=None).where(eligible)
    breadth = (change > 0).sum(axis=1) / change.count(axis=1).replace(0, np.nan) * 100
    if spec.trend:
        market = (1 + change.mean(axis=1)).cumprod()
        breadth = breadth.where(market >= market.rolling(spec.trend).mean(), -1.0)
    return score, exit_mask, vol, breadth, sectors, calendar


def run(db, inputs, req):
    """候选只表示新开仓顺序，盘后任务不维护虚拟持仓。"""
    from ..backtesting.strategy import simulate

    live = req.kind == "pick"
    result = rank_panel(db, inputs, req.recipe, live)
    if not live:
        return simulate(db, inputs, result, req)
    score, _, vol, breadth, sectors, _ = result
    day = score.index[-1]
    rows = score.iloc[-1]
    spec = req.recipe
    if spec.volatility:
        rows = rows.where(vol.iloc[-1] * 100 <= spec.volatility)
    if (spec.trend or spec.breadth) and not breadth.iloc[-1] >= spec.breadth:
        rows = rows.iloc[:0]
    return {
        "day": str(day),
        "picks": [
            {
                "symbol": s,
                "score": float(v),
                "sector": sectors[day].get(s[3:], "未分类"),
            }
            for s, v in rows.dropna().nlargest(spec.topk).items()
        ],
    }
