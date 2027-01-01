"""市场总览只投影已授权本地字段。未知主体和无披露日期的持仓不作交易推断。"""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from psycopg import Connection

from ..market.windows import ZONE, cutoff
from ..research.fundamentals import _day
from ..review.source import Source
from .seats import snapshot


def router(authenticated):
    """分区请求允许单独重试；只读已有窗口，不增加采集范围。"""
    api = APIRouter(prefix="/api/v1/overview")

    @api.get("")
    def overview(
        market: Literal["SH", "SZ", "BJ"] = "SH",
        day: date | None = None,
        section: Literal[
            "market", "seats", "profiles", "capital", "holders", "index", "members"
        ] = "market",
        subject: str = "",
        window: Literal["1", "5", "20", "60", "120", "250"] = "20",
        db: Connection = authenticated,
    ):
        end = cutoff(datetime.now(ZONE))
        if day and day > end:
            raise HTTPException(422, "invalid_input")
        latest = db.execute(
            """SELECT max(business_date) AS latest FROM trade_calendar
            WHERE market=%s AND business_date<=%s AND is_open""",
            (market, end),
        ).fetchone()["latest"]
        source = Source(db, market, day or latest or end)
        start = source.days[-int(window) :][0]

        def read(ds, fields, lo=start):
            return source.read(
                ds,
                market="SH" if ds.startswith("同花顺") else None,
                fields="business_date,provider,business_date AS stamp," + fields,
                start=lo,
            )

        data = {}
        if section == "market":
            data["breadth"] = read(
                "市场汇总", "universe_id,up,down,amount,limit_up,limit_down"
            )
            data["boards"] = read("同花顺行业快照", "subject,amount_yi AS amount,change_pct", source.day)
            data["hot"] = [
                {**{k:r[k] for k in ("business_date","provider","security_id","pool","industry","streak")},
                 "stamp":r["business_date"], "reason":r["theme"]}
                for r in source.classified_pools(start=source.day)
            ]
        elif section == "members" and subject:
            from ..collection.relations import member_snapshot

            observed = member_snapshot(db,"行业",subject,source.day)
            data["members"] = observed["members"]
            data["member_coverage"] = observed["coverage"]
        elif section == "capital":
            data["flows"] = read("资金分档", "security_id,bucket,net", source.day)
        elif section in ("seats", "profiles"):
            data = snapshot(source, start, day, with_performance=section == "profiles")
        elif section == "index":
            data["indexes"] = read("指数", "index_id,name,close,prev_close,amount")
            if market != "BJ":
                data["funds"] = [
                    r
                    for r in read(
                        "沪市ETF份额" if market == "SH" else "深市ETF份额",
                        "record_id,fund_name,shares",
                    )
                    if any(
                        k in (r["fund_name"] or "")
                        for k in (
                            "上证50",
                            "沪深300",
                            "中证500",
                            "中证1000",
                            "创业板",
                            "科创50",
                            "中证A500",
                        )
                    )
                ]
                previous = {}
                for fund in data["funds"]:
                    key = fund["record_id"]
                    prior = previous.get(key)
                    if (
                        prior
                        and prior["stamp"] < fund["stamp"]
                        and None not in (prior["shares"], fund["shares"])
                    ):
                        fund["delta"] = fund["shares"] - prior["shares"]
                        fund["since"] = prior["stamp"]
                    previous[key] = fund
        elif section == "holders":
            data["holders"] = []
            for r in read(
                "股东机构",
                "security_id,holder,shares,change,report_period,extra",
                date.min,
            ):
                if not any(
                    k in (r["holder"] or "") for k in ("中央汇金", "中国证券金融")
                ):
                    continue
                extra = r.pop("extra") or {}
                stamp = _day(
                    extra.get("notice_date")
                    or extra.get("announcement_date")
                    or extra.get("filing_date")
                )
                if stamp and stamp <= source.day:
                    data["holders"].append(dict(r, announced=stamp))
        return dict(
            day=source.day,
            latest_trade=latest,
            start=start,
            coverage=source.coverage,
            **data,
        )

    return api
