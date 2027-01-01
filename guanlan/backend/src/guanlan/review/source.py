"""复用数据中心可见性，只查本地分区。公共榜单与清单截面分别加载。"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from ..collection.public_catalog import THS_DATASETS
from ..collection.query import browse_scope
from ..collection.tables import table_name
from ..market.windows import ZONE


def native(row):
    """统一数据库定点小数供统计运算，原始金额保留在源表。"""
    return {k: float(v) if isinstance(v, Decimal) else v for k, v in row.items()}


class Source:
    """研究窗口截至指定交易日。交易日序列不跨缺失的日历。"""

    def __init__(self, db, market: str, day: date):
        self.db, self.market, self.day = db, market, day
        self.coverage = {}
        self.lower = day - timedelta(days=550)
        calendar = {r["business_date"]: r["is_open"] for r in self.read("日历")}
        self.open = calendar.get(day)
        self.days = [day]
        cursor = day - timedelta(days=1)
        while (
            self.open is True
            and calendar.get(cursor) is not None
            and len(self.days) < 311
        ):
            if calendar[cursor]:
                self.days.append(cursor)
            cursor -= timedelta(days=1)
        self.days.reverse()
        self.lower = self.days[0]

    def read(self, ds, *, market=None, start=None, fields="*", universe=False):
        """静态领域投影和白名单表名。所有日期、证券、计划参数绑定传递。"""
        exchange = market or self.market
        lo = start or self.lower
        if lo > self.day:
            return []
        scope = browse_scope(self.db, ds, "", lo, self.day, 1, universe)
        self.coverage[ds] = {"count": 0, "providers": [], "from": None, "to": None}
        if not scope or exchange not in scope["markets"] or scope["lo"] > scope["hi"]:
            return []
        table = table_name(ds)
        conditions = ["market=%s", "business_date BETWEEN %s AND %s"]
        if ds in THS_DATASETS:
            conditions.append("provider='ths'")
        args = [exchange, scope["lo"], scope["hi"]]
        for column, key in (("symbol", "symbols"), ("subject", "subjects")):
            if scope[key]:
                conditions.append(column + "=ANY(%s)")
                args.append(scope[key])
        sql = f'SELECT {fields} FROM "{table}" WHERE ' + " AND ".join(conditions)
        sql += " ORDER BY business_date,identity_key"
        rows = [native(r) for r in self.db.execute(sql, args)]
        if rows:
            self.coverage[ds] = {
                "count": len(rows),
                "providers": sorted({r["provider"] for r in rows}),
                "from": rows[0]["business_date"],
                "to": rows[-1]["business_date"],
            }
        return rows

    def classified_pools(self, *, start=None, at=None):
        """六类池只提供行情。同日同股仅展示唯一可确认的同花顺行业与概念。"""
        rows = self.read("六类池", start=start)
        if not rows:
            return rows
        for kind, key in (("行业", "industry"), ("概念", "theme")):
            labels = defaultdict(set)
            for member in self.read(
                f"同花顺{kind}成员",
                market="SH",
                start=start,
                fields="business_date,provider,stock_code,subject,updated_at",
            ):
                if at is None or member["updated_at"] <= at:
                    labels[member["business_date"], member["stock_code"]].add(
                        member["subject"]
                    )
            for row in rows:
                names = labels.get(
                    (row["business_date"], row["security_id"][3:]), set()
                )
                row[key] = next(iter(names)) if len(names) == 1 else None
        return rows

    def universe(self, days):
        """只接受当日有时点依据的名录，不用最新股票清单回填历史。"""
        rows = self.read(
            "证券",
            start=date.min,
            fields="business_date,provider,security_id,list_date,delist_date,valid_from,valid_to,extra",
        )
        active = {}
        result = {}
        index = 0
        for day in days:
            while index < len(rows) and rows[index]["business_date"] <= day:
                row = rows[index]
                active[row["security_id"]] = row
                index += 1
            result[day] = {
                s
                for s, r in active.items()
                if r["valid_from"]
                and r["valid_from"] <= day
                and (not r["list_date"] or r["list_date"] <= day)
                and (not r["delist_date"] or r["delist_date"] >= day)
                and (not r["valid_to"] or r["valid_to"] > day)
                and (not r["extra"].get("observation_only") or r["valid_from"] == day)
            }
        return result

    def facts(self, ds, symbols, start, fields, *, full=False):
        """日线及状态同时检查计划和对象，允许的单股清单不会放大到全部分区。"""
        if not symbols or start > self.day:
            return []
        scope = browse_scope(self.db, ds, "", start, self.day, 1, full)
        if full and (
            not scope or self.market not in scope["markets"] or scope["lo"] > self.day
        ):
            # 个股计划也能覆盖完整市场，仍须逐项核验证券范围与缺口。
            return self.facts(ds, symbols, start, fields)
        if not scope or self.market not in scope["markets"] or scope["lo"] > self.day:
            return []
        allowed = sorted(
            symbols.intersection(scope["symbols"]) if scope["symbols"] else symbols
        )
        if not allowed:
            return []
        table = table_name(ds)
        day = "day" if ds == "日线" else "business_date"
        sql = f'SELECT symbol,{day} AS day,provider,{fields} FROM "{table}" WHERE symbol=ANY(?) AND {day} BETWEEN ? AND ?'
        if ds == "日线":
            sql += " AND adjust='none'"
        rows = [
            native(r)
            for r in self.db.facts(
                table,
                sql + " ORDER BY 2,1",
                [allowed, scope["lo"], self.day],
                lo=scope["lo"],
                hi=self.day,
                symbols=allowed,
            )
        ]

        if rows:
            self.coverage[ds] = {
                "count": len(rows),
                "providers": sorted({r["provider"] for r in rows}),
                "from": rows[0]["day"],
                "to": rows[-1]["day"],
            }
        if full and (rest := symbols - set(allowed)):
            rows.extend(self.facts(ds, rest, start, fields))
            rows.sort(key=lambda r: (r["day"], r["symbol"]))
        return rows

    def bars(self, symbols, full=False, *, start=None):
        """只使用非停牌且有成交的原始行情，收益优先取来源提供的同口径涨幅。"""
        result = defaultdict(dict)
        previous = dict(zip(self.days[1:], self.days[:-1], strict=True))
        fields = "opening,closing,high,low,volume,amount,turnover,previous_close,reference_price,change_pct"
        for r in self.facts(
            "日线", symbols, start or self.days[-61:][0], fields, full=full
        ):
            if not (r["volume"] or 0) > 0 or r["day"] not in self.days:
                continue
            ref = r["reference_price"] or r["previous_close"]
            if not ref and r["day"] in previous:
                ref = (
                    result.get(previous[r["day"]], {})
                    .get(r["symbol"], {})
                    .get("closing")
                )
                if ref and r["change_pct"] is None:
                    r["basis"] = "不复权相邻收盘"
            if ref and ref > 0:
                if r["change_pct"] is None:
                    r["change_pct"] = r["closing"] / ref - 1
                r.update(gap=r["opening"] / ref - 1, adverse=r["low"] / ref - 1)
            result[r["day"]][r["symbol"]] = r
        if any(r.get("basis") for seq in result.values() for r in seq.values()):
            self.coverage["日线"]["basis"] = "部分使用连续不复权收盘，除权日可能失真"
        return result

    def auctions(self, symbols):
        """只选当地开盘前的最后一笔实际快照。"""
        rows = self.facts(
            "集合竞价",
            symbols,
            self.days[-21:][0],
            "auction_at,phase,indicative_price,matched,unmatched,side",
        )
        latest = {}
        for row in rows:
            stamp = row["auction_at"].astimezone(ZONE)
            key = row["day"], row["symbol"]
            if (
                stamp.date() != row["day"]
                or not "09:00" <= stamp.strftime("%H:%M") < "09:30"
            ):
                continue
            if key not in latest or latest[key]["auction_at"] < row["auction_at"]:
                latest[key] = row
        return list(latest.values())
