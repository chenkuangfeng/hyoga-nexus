"""龙虎榜看板按日绑定席位标注和涨停形态。只统计可核验的单日披露。"""

from collections import defaultdict

from ..review.seats import disclosures


def snapshot(source, start):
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
    return {
        "seats": result,
        "latest": max((r["business_date"] for r in events), default=None),
    }
