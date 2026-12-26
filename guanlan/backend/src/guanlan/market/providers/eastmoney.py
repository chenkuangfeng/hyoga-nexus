"""东方财富沪深 A 股候选适配，参考 AKShare stock_zh_a_hist。尚未注册上线。"""

from datetime import date

import httpx

from ..contracts import RawDaily, SourceError

URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"


def fetch(client: httpx.Client, symbol: str, start: date, end: date) -> RawDaily:
    """仅映射已知 A 股代码段，排除 B 股、指数及其他币种柜台。"""
    market, code = symbol.split(".")
    prefixes = {
        "SH": ("600", "601", "603", "605", "688"),
        "SZ": ("000", "001", "002", "003", "300", "301"),
    }
    if market not in prefixes or not code.startswith(prefixes[market]):
        raise SourceError("unsupported_market")
    exchange = int(market == "SH")
    response = client.get(
        URL,
        params={
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55",
            "klt": 101,
            "fqt": 0,
            "secid": f"{exchange}.{code}",
            "beg": start.strftime("%Y%m%d"),
            "end": end.strftime("%Y%m%d"),
        },
    )
    obj = response.raise_for_status().json()
    if obj["rc"] != 0:
        raise SourceError("source_rejected")
    data = obj["data"]
    if not data:
        raise SourceError("no_data")
    if data["market"] != exchange or data["code"] != code:
        raise SourceError("invalid_symbol")
    rows = data["klines"]
    if not isinstance(rows, list) or not all(isinstance(row, str) for row in rows):
        raise SourceError("invalid_response")
    return RawDaily(symbol, data["name"], "CNY", [row.split(",") for row in rows])
