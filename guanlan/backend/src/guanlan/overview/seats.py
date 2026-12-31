"""龙虎榜看板按日绑定席位标注和涨停形态。只统计可核验的单日披露。"""

from collections import defaultdict

from ..review.seats import disclosures


def snapshot(source, start, requested=None):
    """按代码和日期区间解析人工标注，保留原始证据及缺口。"""
    events = source.read("龙虎榜", start=start)
    entries = source.read("席位", start=start)
    keys = {(r["event_id"], r["business_date"], r["security_id"]) for r in events}
    seats = disclosures(
        events,
        [
            r
            for r in entries
            if (r["event_id"], r["business_date"], r["symbol"]) in keys
        ],
    )
    labels = defaultdict(list)
    for alias in source.db.execute(
        """SELECT code,since,until_day,label,evidence FROM dragon_alias
            WHERE since<=%s AND until_day>=%s ORDER BY since DESC""",
        (source.day, start),
    ):
        labels[alias["code"]].append(alias)
    pools = {
        (r["business_date"], r["security_id"]): r
        for r in source.read("六类池", start=start)
        if r["pool"] == "涨停"
    }
    result = []
    for row in seats:
        if row["window"] != "单日" or row["net"] is None:
            continue
        alias = next(
            (
                a
                for a in labels[row["code"]]
                if a["since"] <= row["day"] <= a["until_day"]
            ),
            {},
        )
        item = pools.get((row["day"], row["symbol"]), {})
        result.append(
            dict(
                {
                    k: row[k]
                    for k in (
                        "day",
                        "name",
                        "net",
                        "symbol",
                        "code",
                        "buy",
                        "sell",
                        "reasons",
                    )
                },
                label=alias.get("label"),
                evidence=alias.get("evidence"),
                theme=item.get("reason") or item.get("industry"),
                streak=item.get("streak"),
                turnover=item.get("turnover"),
                cap=item.get("float_cap"),
            )
        )
    latest = max((r["business_date"] for r in events), default=None)
    # 原始名次和净额分开。即使无法确认另一侧金额，仍可查看该方向的实际披露。
    selected = requested or latest
    reasons = {
        e["event_id"]: e["reason"] for e in events if e["business_date"] == selected
    }
    rankings = [
        {
            "event": r["event_id"],
            "symbol": r["symbol"],
            "reason": reasons[r["event_id"]],
            "side": r["side"],
            "rank": r["rank"],
            "name": r["dept_name"],
            "buy": r["buy"],
            "sell": r["sell"],
        }
        for r in entries
        if r["business_date"] == selected
        and (r["event_id"], selected, r["symbol"]) in keys
        and r["side"] in ("buy", "sell")
        and r["rank"] is not None
        and 1 <= r["rank"] <= 5
    ]
    return {
        "seats": result,
        "latest": latest,
        "rankings": sorted(rankings, key=lambda r: (r["event"], r["side"], r["rank"])),
        "pool_days": len({day for day, _ in pools}),
    }
