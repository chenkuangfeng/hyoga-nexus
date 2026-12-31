"""用同一套当日规则做历史实验。各次实验锁定末段，不在末段搜索参数。"""

from statistics import fmean

import numpy as np

from ..selection.engine import rank, score
from ..selection.store import Gap
from .data import target
from .factors import compute


def number(x):
    """缺失或无方差不输出伪造的零。"""
    return float(x) if x is not None and np.isfinite(x) else None


def factor_report(panel, key):
    """按日计算截面分层、相关性和覆盖率，至少 30 个有标签的共同样本。"""
    fields, _, eligible = panel
    observed, _ = target(fields, eligible)
    x = compute(key, fields).where(eligible)
    mask = x.notna() & observed.notna()
    good = mask.sum(axis=1) >= 30
    a, b = x.where(mask).loc[good], observed.where(mask).loc[good]
    if not len(a):
        raise Gap("有效因子样本不足，请扩展历史窗口或补齐字段")
    ranks = a.rank(axis=1, pct=True)
    ic = ranks.corrwith(b.rank(axis=1), axis=1)
    layers = [
        number(b.where((ranks > i / 5) & (ranks <= (i + 1) / 5)).mean(axis=1).mean())
        for i in range(5)
    ]
    return {
        "factor": key,
        "days": int(ic.count()),
        "coverage": number(mask.sum().sum() / observed.count().sum()),
        "ic": number(a.corrwith(b, axis=1).mean()),
        "rank_ic": number(ic.mean()),
        "icir": number(ic.mean() / ic.std()) if ic.std() > 0 else None,
        "layers": layers,
        "periods": [
            number(part.mean())
            for part in np.array_split(ic.to_numpy(), 3)
            if len(part)
        ],
    }


def replay(db, panel, rules):
    """按行业成分观测日重建入选范围，禁止使用当天之后的行业与价格。"""
    f, raw, eligible = panel
    days = list(eligible.index)
    members = db.execute(
        """SELECT subject,business_date,array_agg(lpad(record_id,6,'0')) codes
      FROM public_stock_board_industry_cons_em WHERE business_date<=%s AND record_id ~ '^[0-9]{1,6}$'
      GROUP BY 1,2 ORDER BY business_date DESC""",
        (days[-1],),
    ).fetchall()
    by_sector = {}
    names = {}
    close = f["close"]
    volume = f["volume"]
    ma = close.rolling(20).mean()
    inputs = [
        close,
        ma,
        ma.shift(),
        f["high"].shift().rolling(20).max(),
        volume / volume.shift().rolling(5).mean(),
        close / close.shift() - 1,
        raw["turnover"],
        raw["amount"].rolling(20).mean(),
    ]
    arrays = [v.to_numpy() for v in inputs]
    symbols = list(close.columns)
    result = {}
    for i, day in enumerate(days):
        if i < 20:
            continue
        changed = False
        while members and members[-1]["business_date"] <= day:
            item = members.pop()
            by_sector[item["subject"]] = item["codes"]
            changed = True
        if changed:
            names = {
                code: sector
                for sector in sorted(by_sector, reverse=True)
                for code in by_sector[sector]
            }
        rows = []
        mask = eligible.iloc[i].to_numpy()
        if mask.sum() < 30:
            raise Gap(f"{day} 有效截面不足 30 只")
        if rules.breakout and not np.isfinite(arrays[6][i, mask]).all():
            raise Gap(f"{day} 缺少换手率")
        for j in np.flatnonzero(mask):
            symbol = symbols[j]
            state, features = score(rules, *(float(v[i, j]) for v in arrays))
            if state == "命中":
                rows.append(
                    dict(
                        symbol=symbol,
                        sector=names.get(symbol.split(".")[1], "未分类"),
                        **features,
                    )
                )
        result[day] = rank(rows, rules)
    return result


def compare(groups, observed, limit, cost, limits):
    """5 日非重叠等权席位；空位留现金。封板或缺价的退出不虚构成交。"""
    rng = np.random.default_rng(42)
    values = []
    daily = []
    filled = 0
    excess = []
    control = np.zeros(200)
    nav = peak = 1.0
    drawdown = 0.0
    missing = blocked = 0
    series = []
    portfolio_valid = True
    for i, (day, rows) in enumerate(groups.items()):
        chosen = [r["symbol"] for r in rows if not r["excluded"]]
        labels = observed.loc[day].dropna()
        valid = labels.reindex(chosen).dropna()
        missing += len(chosen) - len(valid)
        if len(valid):
            values.extend(valid)
            daily.append(valid.mean())
            excess.append(valid.mean() - labels.mean())
            control += np.array(
                [
                    rng.choice(labels.values, len(valid), replace=False).mean()
                    for _ in range(len(control))
                ]
            )
        if i % 5:
            continue
        gain = 0.0
        for s in chosen:
            can_buy, can_sell = limits.get((day, s), (False, False))
            if not can_buy:
                blocked += 1
                continue
            if s not in valid or not can_sell:
                portfolio_valid = False
                continue
            filled += 1
            gain += (
                (1 + valid[s]) * (1 - cost / 10000) / (1 + cost / 10000) - 1
            ) / limit
        nav *= 1 + gain
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
        series.append({"day": str(day), "picked": len(chosen), "nav": number(nav)})
    threshold = float(np.quantile(control / len(excess), 0.95)) if excess else None
    return {
        "count": len(values),
        "missing": missing,
        "blocked": blocked,
        "days": len(excess),
        "mean": number(fmean(daily)) if daily else None,
        "filled": filled,
        "segments": [
            number(v.mean()) if len(v) else None
            for v in np.array_split(np.asarray(excess), 3)
        ],
        "win": number(fmean(v > 0 for v in values)) if values else None,
        "excess": number(fmean(excess)) if excess else None,
        "random95": threshold,
        "net": number(nav - 1) if portfolio_valid and filled else None,
        "drawdown": number(drawdown) if portfolio_valid and filled else None,
        "curve": series if portfolio_valid else [],
        "invalid_exit": not portfolio_valid,
    }


def execution(db, panel, groups):
    """无当日涨跌停边界或成交依据时拒绝确认模拟成交。"""
    fields, raw, _ = panel
    days = list(fields["close"].index)
    symbols = sorted({row["symbol"] for pool in groups.values() for row in pool})
    if not symbols:
        return {}
    rows = db.facts(
        "security_status",
        """SELECT symbol,business_date,limit_up::double up,limit_down::double down
        FROM security_status WHERE symbol=ANY(?) AND business_date BETWEEN ? AND ? AND NOT suspended""",
        (symbols, days[0], days[-1]),
        symbols=symbols,
        lo=days[0],
        hi=days[-1],
    )
    bounds = {(r["business_date"], r["symbol"]): r for r in rows}
    result = {}
    for d, pool in groups.items():
        i = days.index(d)
        for r in pool:
            s = r["symbol"]
            a, b = days[i + 1], days[i + 5]
            up = bounds.get((a, s), {}).get("up")
            down = bounds.get((b, s), {}).get("down")
            result[d, s] = (
                bool(up and 0 < raw["open"].at[a, s] < up),
                bool(down and raw["close"].at[b, s] > down),
            )
    return result


def verify_prefix(db, panel, rules, pools, through):
    """在开发期末截断所有输入，逐日核对候选顺序与排除决定，防止引用测试段。"""
    fields, raw, eligible = panel
    prefix = (
        {key: frame.loc[:through] for key, frame in fields.items()},
        {key: frame.loc[:through] for key, frame in raw.items()},
        eligible.loc[:through],
    )
    for day, candidates in replay(db, prefix, rules).items():
        if candidates != pools[day]:
            raise Gap(f"{day} 截断未来行情后历史信号发生变化")


def experiment(db, panel, rules, optimize, cost):
    """前段搜索，末段只对基线和入围参数比较一次。"""
    observed, _ = target(panel[0], panel[2])
    days = list(observed.index[20:-5])
    split = int(len(days) * 0.7)
    if split < 6:
        raise Gap("历史区间过短")
    options = [rules]
    if optimize:
        options.extend(
            rules.model_copy(
                update={
                    "volume_ratio": max(1, min(20, rules.volume_ratio + step)),
                    "shrink": max(0.1, min(1, rules.shrink + step / 5)),
                }
            )
            for step in (-0.5, 0.5)
        )
    results = []
    for spec in options:
        pools = replay(db, panel, spec)
        dev = {d: pools[d] for d in days[: split - 5]}
        summary = compare(dev, observed, spec.limit, cost, execution(db, panel, dev))
        results.append((spec, pools, summary))
    best = max(
        range(len(results)),
        key=lambda i: (
            results[i][2]["excess"] if results[i][2]["excess"] is not None else -np.inf
        ),
    )
    rows = []
    for i, (spec, pools, summary) in enumerate(results):
        test = {d: pools[d] for d in days[split:]}
        output = {"rules": spec.model_dump(), "development": summary}
        if i in (0, best):
            verify_prefix(db, panel, spec, pools, days[split - 1])
            bounds = execution(db, panel, test)
            output["test"] = compare(test, observed, spec.limit, cost, bounds)
            t = output["test"]
            output["passed"] = bool(
                t["days"] >= 20
                and t["mean"] > max(0, t["random95"])
                and t["net"] is not None
                and t["net"] > 0
                and not t["missing"]
                and all(x is not None and x > 0 for x in t["segments"])
            )
            output["stress"] = compare(test, observed, spec.limit, 2 * cost, bounds)[
                "net"
            ]
            strength = panel[0]["close"].pct_change(5, fill_method=None).mean(axis=1)
            output["regimes"] = {
                name: compare(
                    {d: rows for d, rows in test.items() if (strength[d] > 0) == up},
                    observed,
                    spec.limit,
                    cost,
                    bounds,
                )["excess"]
                for name, up in (("上涨", True), ("走弱", False))
            }
        rows.append(output)
    usage = db.execute(
        """SELECT count(*) AS previous,
        coalesce(sum(jsonb_array_length(result->'trials')),0) AS trials
        FROM quant_experiment WHERE state='done' AND result ? 'trials'
        AND (request->'rules'->>'include_bj')::bool=%s
        AND result->>'test_start'<=%s AND result->>'end'>=%s""",
        (rules.include_bj, str(days[-1]), str(days[split])),
    ).fetchone()
    return {
        "prefix_checked": True,
        "prior_trials": usage["trials"],
        "prior_runs": usage["previous"],
        "trials": rows,
        "best": best,
        "test_start": str(days[split]),
        "end": str(days[-1]),
    }
