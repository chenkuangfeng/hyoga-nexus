"""PandaData 单日龙虎榜只读查询。登录、凭证和连接生命周期由调用方管理。"""

from dataclasses import dataclass
from datetime import date
from typing import Protocol

import pandas as pd

from .seat_directory import classify, key, load_directory


class PandaAPI(Protocol):
    """已登录的 panda_data 模块所需的最小查询接口。"""

    def get_lhb_list(self, **kwargs) -> pd.DataFrame: ...
    def get_lhb_detail(self, **kwargs) -> pd.DataFrame: ...
    def get_stock_detail(self, **kwargs) -> pd.DataFrame: ...


@dataclass
class DailyBoard:
    """保留异动和席位原始粒度，多原因上榜不会放大成交金额。"""

    events: pd.DataFrame
    seats: pd.DataFrame
    directory_day: date | None
    directory_source: str


def _daily(frame: pd.DataFrame, stamp: str, side: str = "") -> pd.DataFrame:
    """拒绝跨日或错侧响应，避免错误套用历史标签。"""
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("PandaData 未返回数据表")
    if frame.empty:
        return pd.DataFrame(
            columns=["symbol", "date", *(["agency", "side"] if side else [])]
        )
    result = frame.copy()
    days = result["date"].astype(str).str[:10].str.replace("-", "", regex=False)
    if not days.eq(stamp).all() or result["symbol"].fillna("").eq("").any():
        raise ValueError("PandaData 日期或股票代码异常")
    if side:
        if "side" in result and not result["side"].fillna("").eq(side).all():
            raise ValueError("PandaData 买卖方向异常")
        result["side"] = side
        if "agency" not in result:
            raise ValueError("PandaData 缺少营业部字段")
    return result


def fetch_day(api: PandaAPI, day: date) -> DailyBoard:
    """按交易日查询异动和双侧明细，批量补名并附上名录证据。

    接口异常直接传播。非空记录缺少股票名称时拒绝返回不完整结果。
    不持久化，调用方可分别处理异动与明细，不能按股票代码直接多对多合并。
    """
    stamp = day.strftime("%Y%m%d")
    params = {"start_date": stamp, "end_date": stamp, "type": None, "fields": []}
    events = _daily(api.get_lhb_list(symbol="", **params), stamp)
    sides = [
        _daily(api.get_lhb_detail(symbol=None, side=side, **params), stamp, side)
        for side in ("buy", "sell")
    ]
    seats = pd.concat([s for s in sides if not s.empty] or sides, ignore_index=True)
    symbols = sorted(set(events.symbol) | set(seats.symbol))
    names = {}
    if symbols:
        stocks = api.get_stock_detail(symbol=symbols, fields=["name"])
        if stocks["symbol"].duplicated().any():
            raise ValueError("PandaData 股票代码重复")
        names = stocks.set_index("symbol")["name"].to_dict()
    for frame in (events, seats):
        frame["stock_name"] = frame.symbol.map(names)
        if frame.stock_name.fillna("").astype(str).str.strip().eq("").any():
            raise ValueError("PandaData 缺少股票名称")

    directory = load_directory(day) if not seats.empty else None
    labels = []
    for agency in seats.agency.fillna(""):
        match, conflict = classify(agency, directory)
        kind = match.kind if match else None
        if key(agency) == "机构专用":
            kind = "机构"
        labels.append(
            (
                kind,
                match.name if kind == "游资" else None,
                match.evidence if match else None,
                conflict,
            )
        )
    fields = ["seat_type", "hot_money_name", "label_evidence", "label_conflict"]
    seats[fields] = pd.DataFrame(labels, columns=fields, dtype=object)
    return DailyBoard(
        events,
        seats,
        directory.day if directory else None,
        directory.source if directory else "无席位",
    )
