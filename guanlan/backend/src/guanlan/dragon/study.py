"""逐交易日生成特征和研究排序，收益在退出日才释放。"""

from collections import Counter, defaultdict
from itertools import combinations
from math import dist
from statistics import mean

from ..review.source import Source
from .data import bucket, load, outcome
from .factors import NAMES, FactorBook

FEATURES = NAMES
BASELINE = [
    "净买占比",
    "涨幅",
    "换手",
    "五日动量",
    "情绪",
    "题材涨停数",
    "连板数",
    "ROE",
    "盈利增速",
    "席位胜率",
    "同风格占比",
    "买方数",
]
BANDS = ["低于 -3%", "-3% 至 0%", "0% 至 3%", "3% 至 5%", "5% 至 7%", "至少 7%"]


def stats(rows: list) -> dict:
    """比例与收益均用百分点。"""
    values = [r["profit"] for r in rows if r.get("profit") is not None]
    n = len(values)
    return {
        "n": n,
        "win": round(100 * sum(v > 0 for v in values) / n, 2) if n else None,
        "gain": round(mean(values), 3) if n else None,
        "risk": round(100 * sum(v <= -5 for v in values) / n, 2) if n else None,
    }


def walk(
    days: list,
    events: dict,
    bars: dict,
    pools: dict,
    themes: dict,
    finance: dict,
    context: dict | None = None,
) -> tuple:
    """每个股票日只计一次。历史分数在当日固定，标签单独排队。"""
    daily = defaultdict(list)
    for (d, s), e in events.items():
        daily[d].append((s, e))
    book = FactorBook(days, bars, daily, pools, themes, context or {})
    history = defaultdict(list)
    pending = defaultdict(list)
    pairs = defaultdict(list)
    names = {}
    train = []
    results = []
    for i, d in enumerate(days):
        book.release(pending[i], i)
        market = book.market(i)
        for row in pending[i]:
            results.append(row)
            if "profit" not in row:
                continue
            train.append(row)
            for code in row["codes"]:
                history[code].append(row)
            for key in combinations(row["codes"], 2):
                pairs[key].append(row)
        candidates = []
        counts = pools[d]
        up, down = counts["涨停"], counts["跌停"]
        mood = up / (up + down) if up + down else None
        for s, e in sorted(daily[d]):
            codes = sorted(e["buyers"])
            names.update(e["buyers"])
            theme, streak = themes[d].get(s, (None, None))
            change = e["change_pct"]
            style = (
                "首板"
                if streak == 1
                else "接力"
                if streak
                else "回调"
                if (change or 0) < 0
                else "其他"
            )
            # 同股多席位共同买入时只取一次已结算事件。
            peers = list(
                {
                    (r["day"], r["symbol"]): r for c in codes for r in history[c][-120:]
                }.values()
            )
            win = (sum(r["profit"] > 0 for r in peers) + 10) / (len(peers) + 20)
            match = (
                sum(r["style"] == style for r in peers) / len(peers) if peers else None
            )
            old = bars.get((s, days[i - 5]), {}) if i >= 5 else {}
            close = bars.get((s, d), {}).get("closing")
            momentum = (
                close / old["closing"] - 1 if close and old.get("closing") else None
            )
            f = max(
                ((t, r) for t, r in finance[s] if t < d),
                key=lambda x: x[0],
                default=(None, {}),
            )[1]
            heat = counts["题材", theme] if theme else None
            ratio = e["net"] / e["amount"]
            x = [
                ratio,
                change,
                e["turnover"],
                momentum,
                mood,
                heat,
                streak,
                f.get("roe"),
                f.get("profit_yoy"),
                win,
                match,
                len(codes),
            ]
            score = round(
                100
                * (
                    0.3 * win
                    + 0.2 * min(1, max(0, 0.5 + ratio * 3))
                    + 0.15 * (mood if mood is not None else 0.5)
                    + 0.1 * min(1, (heat or 0) / 5)
                    + 0.1 * min(1, max(0, 0.5 + (momentum or 0)))
                    + 0.1 * (match or 0)
                    + 0.05 * (0.5 if f.get("roe") is None else float(f["roe"] > 0))
                ),
                2,
            )
            row = {
                "symbol": s,
                "day": d,
                "codes": codes,
                "buyers": list(e["buyers"].values()),
                "close": close,
                "style": style,
                "theme": theme,
                "x": x,
                "score": score,
            }
            if not close or not (bars[s, d]["volume"] or 0) > 0:
                continue
            row.update(i=i, eligible=ratio > 0 and bool(codes))
            row["features"] = book.compute(row, e, f, market)
            candidates.append(row)
        book.observe(candidates)
        candidates.sort(key=lambda r: -r["score"])
        for rank, row in enumerate(candidates, 1):
            row["rank"] = rank
            if i + 2 < len(days):
                pending[i + 2].append(
                    {
                        **row,
                        "exit": days[i + 2],
                        **outcome(bars, row["symbol"], days[i : i + 3]),
                    }
                )
    profiles = []
    for code, seq in history.items():
        styles = Counter(r["style"] for r in seq)
        profiles.append(
            dict(
                code=code,
                name=names[code],
                styles=dict(styles),
                recent=stats(seq[-20:]),
                **stats(seq),
            )
        )
    edges = [
        dict(left=names[a], right=names[b], **stats(seq))
        for (a, b), seq in pairs.items()
    ]
    return (
        train,
        results,
        candidates,
        # 尚无可结算样本的席位保留在末尾，空收益不参与数值排名。
        sorted(
            profiles,
            key=lambda r: (r["n"] >= 20, r["gain"] is not None, r["gain"], r["n"]),
            reverse=True,
        ),
        sorted(edges, key=lambda r: -r["n"]),
    )


def vector(row: dict) -> list:
    """距离按比例特征及压缩后的计数计算。"""
    return [
        (v or 0) / (5 if name in ("题材涨停数", "连板数", "买方数") else 1)
        for name, v in zip(BASELINE, row["x"], strict=True)
    ]


def research(source: Source, at=None) -> dict:
    """返回可持久化的研究截面。历史统计始终与真实发布分开。"""
    from .lab import analyze
    from .models import predict

    events, bars, pools, themes, finance, seats, missing, context, daily, branches = (
        load(source, at)
    )
    train, results, today, profiles, edges = walk(
        source.days, events, bars, pools, themes, finance, context
    )

    universe = today
    today = [r for r in universe if r["eligible"]]
    baseline = [r for r in train if r["eligible"]]
    warnings = []
    if at and any(r["updated_at"] > at for r in source.read("日历")):
        warnings.append("研究窗口内有日历在截止后修订")
    if not source.open:
        warnings.append("非交易日或日历缺失")
    if not seats:
        warnings.append("缺少当日席位或榜单")
    if missing:
        warnings.append("席位双侧缺失：" + "、".join(missing))
    if daily[0]["conflicts"] or daily[0]["orphan"]:
        warnings.append("存在冲突金额或未匹配席位")
    if not today:
        warnings.append("无符合条件的单日净买样本，请检查日线覆盖")
    if len(baseline) < 30:
        warnings.append("净买已结算样本不足 30 条")
    if not pools[source.day]["涨停"] and not pools[source.day]["跌停"]:
        warnings.append("缺少当日六类池")
    model = predict(train, today) if not warnings else {"name": "暂停"}
    lab = analyze(train, model)
    selected = []
    for item in (
        [] if warnings else sorted(today, key=lambda x: -x.get("priority", x["score"]))
    ):
        if len(selected) >= 5:
            break
        target = vector(item)
        near = sorted(baseline, key=lambda r: dist(target, vector(r)))[:80]
        base = stats(near)
        estimate = item.get("estimate", base)
        if estimate["gain"] <= 0 or estimate["win"] < 50 or estimate["risk"] > 25:
            continue
        item.pop("single", None)
        item.update(
            estimate=estimate,
            neighbors=base,
            cases=[
                {k: r[k] for k in ("symbol", "day", "style", "profit", "gap")}
                for r in near[:8]
            ],
            scenarios=[
                dict(label=label, **stats([r for r in near if bucket(r["gap"]) == i]))
                for i, label in enumerate(BANDS)
            ],
            factors=dict(zip(FEATURES, item["features"], strict=True)),
        )
        selected.append(item)
    # 较长持有期只用于事后比较，绝不回填到训练特征。
    comparisons = []
    indices = {d: i for i, d in enumerate(source.days)}
    for horizon in (3, 5):
        samples = []
        for row in train:
            i = indices[row["day"]]
            window = source.days[i : i + horizon + 1]
            if len(window) != horizon + 1:
                continue
            if any(
                outcome(bars, row["symbol"], window[j : j + 3])["status"] != "已结算"
                for j in range(1, horizon - 1)
            ):
                continue
            entry = bars[row["symbol"], window[1]]["opening"]
            exit_price = bars[row["symbol"], window[-1]]["closing"]
            samples.append({"profit": 100 * (exit_price / entry - 1) - 0.25})
        comparisons.append(dict(group=f"延长至 T+{horizon}", **stats(samples)))
    return {
        "version": "dragon-2",
        "day": source.day,
        "market": source.market,
        "daily": daily,
        "branches": branches,
        "lab": lab,
        "observations": [
            {"symbol": r["symbol"], "eligible": r["eligible"], "values": r["features"]}
            for r in universe
        ],
        "warnings": warnings,
        "coverage": source.coverage,
        "model": model,
        "selected": selected,
        "seats": seats,
        "profiles": profiles,
        "edges": edges[:100],
        "counts": dict(Counter(r["status"] for r in results)),
        "backtest": [
            dict(group=label, **stats([r for r in train if test(r)]))
            for label, test in [
                ("全部可结算", lambda r: True),
                ("净卖出", lambda r: r["net"] < 0),
                ("净买可选", lambda r: r["eligible"]),
                ("规则前一", lambda r: r["rank"] == 1),
                ("规则前三", lambda r: r["rank"] <= 3),
                ("规则前五", lambda r: r["rank"] <= 5),
                *(
                    (style, lambda r, s=style: r["style"] == s)
                    for style in ("首板", "接力", "回调", "其他")
                ),
            ]
        ]
        + comparisons,
    }
