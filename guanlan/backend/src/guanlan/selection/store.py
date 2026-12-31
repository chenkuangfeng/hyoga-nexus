"""冻结本地所选市场盘后实验。日历、名录与日线使用同一目标交易日。"""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from psycopg.types.json import Jsonb

from .engine import adjusted, evaluate, rank

HORIZONS = (1, 3, 5, 10, 20)
MARKETS = {"SH", "SZ", "BJ"}


class Gap(Exception):
    """必需输入不足，调用方应保留上次成功报告并允许补齐后重试。"""


def calendar(db, end, include_bj=True, size=21):
    """所选市场交易日须一致，拒绝使用行情最新日倒推应发布日期。"""
    markets = MARKETS if include_bj else {"SH", "SZ"}
    rows = db.execute(
        """SELECT business_date, array_agg(DISTINCT market) markets,
        bool_and(is_open) opened,bool_or(is_open) any_open FROM trade_calendar
        WHERE market=ANY(%s) AND business_date BETWEEN %s AND %s
        GROUP BY business_date ORDER BY business_date DESC""",
        (sorted(markets), end - timedelta(days=size * 2 + 60), end),
    ).fetchall()
    days = []
    for offset, row in enumerate(rows):
        if (end - row["business_date"]).days != offset:
            raise Gap(f"缺少截至 {end} 的交易日历")
        if set(row["markets"]) != markets or row["opened"] != row["any_open"]:
            raise Gap(f"{row['business_date']} 所选市场日历不齐或冲突")
        if row["opened"]:
            days.append(row["business_date"])
        if len(days) == size:
            return days[::-1]
    raise Gap(f"请补齐所选市场最近 {size} 个开市日的交易日历")


def bars(db, symbols, days):
    """一次批量读取明确窗口，行情字段统一转为浮点数。"""
    out = defaultdict(dict)
    if symbols:
        for row in db.facts(
            "daily_bar",
            """SELECT symbol,day,closing::DOUBLE closing,
          opening::DOUBLE opening, low::DOUBLE low,high::DOUBLE high,volume::DOUBLE volume,
          amount::DOUBLE amount,turnover::DOUBLE turnover,previous_close::DOUBLE previous_close,
          reference_price::DOUBLE reference_price,change_pct::DOUBLE change_pct
          FROM daily_bar WHERE symbol=ANY(?) AND day=ANY(?) AND adjust='none'""",
            (symbols, days),
            symbols=symbols,
            lo=days[0],
            hi=days[-1],
        ):
            out[row["symbol"]][row["day"]] = row
    return out


def snapshot(db, days, rules):
    """区分真实排除与未知状态。保存截面和排名，日后修订不得覆盖。"""
    day = days[-1]
    stocks = db.execute(
        """WITH listed AS (
        SELECT DISTINCT ON(symbol) symbol,market,name,list_date,delist_date
        FROM security_master WHERE business_date<=%s
        AND symbol ~ '^(SH[.]6|SZ[.][03]|BJ[.][489])[0-9]{5}$'
        ORDER BY symbol,business_date DESC,updated_at DESC,id DESC)
        SELECT * FROM listed WHERE market=ANY(%s) AND (list_date IS NULL OR list_date<=%s)
        AND (delist_date IS NULL OR delist_date>%s) ORDER BY symbol""",
        (day, sorted(MARKETS if rules.include_bj else {"SH", "SZ"}), day, day),
    ).fetchall()
    if {s["market"] for s in stocks} != (MARKETS if rules.include_bj else {"SH", "SZ"}):
        raise Gap("请先采集所选市场证券名录")
    sectors = {
        r["code"]: r["sector"]
        for r in db.execute(
            """WITH current_members AS (
        SELECT subject,record_id,business_date,max(business_date) OVER(PARTITION BY subject) latest
        FROM public_stock_board_industry_cons_em WHERE business_date<=%s)
        SELECT lpad(record_id,6,'0') code,min(subject) sector FROM current_members
        WHERE business_date=latest AND record_id ~ '^[0-9]{1,6}$' GROUP BY 1""",
            (day,),
        )
    }
    status = {}
    halts = set()
    for r in db.facts(
        "security_status",
        """SELECT symbol,business_date,suspended,risk_tag,
        extra->>'quote_name' AS quote FROM security_status WHERE business_date BETWEEN ? AND ?
        AND (business_date=? OR suspended)""",
        (days[0], day, day),
        lo=days[0],
        hi=day,
    ):
        if r["suspended"]:
            halts.add(r["symbol"])
        if r["business_date"] == day:
            status[r["symbol"]] = r
    reasons = {}
    for s in stocks:
        symbol = s["symbol"]
        r = status.get(symbol, {})
        tag = (r.get("risk_tag") or "").strip().upper()
        name = (r.get("quote") or s["name"] or "").strip().upper()
        if tag in ("1", "ST", "*ST", "SST", "S*ST") or re.match(
            r"^S?[*]?ST|^退市|退$", name
        ):
            reasons[symbol] = "风险警示"
        elif symbol in halts or (s["list_date"] and s["list_date"] > days[0]):
            reasons[symbol] = "停牌或上市不足窗口"
        elif r.get("suspended") is None or (
            tag not in ("0", "正常", "NORMAL") and not r.get("quote")
        ):
            reasons[symbol] = "缺交易状态"
    active = [s["symbol"] for s in stocks if s["symbol"] not in reasons]
    prices = bars(db, active, days)
    hits = []
    for s in stocks:
        key = s["symbol"]
        if key in reasons:
            continue
        if len(prices[key]) != len(days):
            reasons[key] = "缺日线"
            continue
        reason, features = evaluate([prices[key][d] for d in days], rules)
        reasons[key] = reason
        if reason == "命中":
            hits.append(
                dict(
                    symbol=key,
                    name=s["name"],
                    sector=sectors.get(key.split(".")[1]) or "未分类",
                    **features,
                )
            )
    counts = Counter(reasons.values())
    gaps = [
        f"{k} {v} 只（如 {next(s for s, x in reasons.items() if x == k)}）"
        for k, v in counts.items()
        if k.startswith("缺")
    ]
    if gaps:
        raise Gap(f"{day} 未发布，" + "，".join(gaps))
    if counts["命中"] + counts["未命中"] < 30:
        raise Gap(f"{day} 有效股票不足 30 只，请检查覆盖与成交额门槛")
    pool = rank(hits, rules)
    return {
        "version": "rules-1",
        "rules": rules.model_dump(exclude={"automatic"}),
        "counts": counts,
        "total": len(stocks),
        "pool": pool,
        "universe": reasons,
        "hits": hits,
    }


def publish(db, days, rules):
    """相同日期、规则与筛选结果复用原版，发生变化则保留新版本。"""
    from ..quant.prediction import predict

    report = snapshot(db, days, rules)
    report["prediction"] = predict(db, days, report)
    day = days[-1]
    digest = hashlib.sha256(
        json.dumps([str(day), report], sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    db.execute(
        """INSERT INTO selection_run(day,digest,report) VALUES(%s,%s,%s)
        ON CONFLICT(digest) DO NOTHING""",
        (day, digest, Jsonb(report)),
    )
    return db.execute(
        "SELECT id FROM selection_run WHERE digest=%s", (digest,)
    ).fetchone()["id"]


def settle(db, end: date):
    """批量结算候选的 T+1 开至 T+N 收观察收益。缺失留空，后续只补空值。"""
    pending = db.execute(
        """SELECT r.id,r.day,(r.report->'rules'->>'include_bj')::bool bj,r.report->'pool' pool,h.n,o.returns
        FROM selection_run r CROSS JOIN unnest(%s::int[]) h(n)
        LEFT JOIN selection_outcome o ON o.run_id=r.id AND o.horizon=h.n
        WHERE r.day<%s AND (o.run_id IS NULL OR
        (o.returns::text LIKE '%%null%%' AND o.target>=%s))
        ORDER BY r.day DESC""",
        (list(HORIZONS), end, end - timedelta(days=10)),
    ).fetchall()
    windows = {}
    for rec in pending:
        day = rec["day"]
        key = (day, rec["bj"])
        markets = MARKETS if rec["bj"] else {"SH", "SZ"}
        if key not in windows:
            dates = []
            expected = day + timedelta(days=1)
            for r in db.execute(
                """SELECT business_date,bool_and(is_open) opened,
                bool_or(is_open) any_open,count(DISTINCT market) markets FROM trade_calendar
                WHERE market=ANY(%s) AND business_date>%s AND business_date<=%s
                GROUP BY business_date ORDER BY business_date LIMIT 60""",
                (sorted(markets), day, end),
            ):
                if (
                    r["business_date"] != expected
                    or r["markets"] != len(markets)
                    or r["opened"] != r["any_open"]
                ):
                    break
                expected += timedelta(days=1)
                if r["opened"]:
                    dates.append(r["business_date"])
                if len(dates) == 20:
                    break
            windows[key] = dates
        n = rec["n"]
        dates = windows[key][:n]
        if len(dates) < n:
            continue
        returns = rec["returns"] or {}
        symbols = [r["symbol"] for r in rec["pool"] if returns.get(r["symbol"]) is None]
        series = bars(db, symbols, dates)
        for symbol in symbols:
            rows = series[symbol]
            # 停牌占位行即使保留昨收，也不能当成可观察的开盘或收盘。
            values = (
                adjusted([rows[d] for d in dates])
                if len(rows) == n
                and all(
                    (rows[d]["volume"] or 0) > 0
                    and all(
                        (rows[d][k] or 0) > 0 for k in ("opening", "closing", "high")
                    )
                    for d in dates
                )
                else None
            )
            returns[symbol] = values[-1][0] / values[0][2] - 1 if values else None
        db.execute(
            """INSERT INTO selection_outcome VALUES(%s,%s,%s,%s)
            ON CONFLICT(run_id,horizon) DO UPDATE SET returns=excluded.returns""",
            (rec["id"], n, dates[-1], Jsonb(returns)),
        )
