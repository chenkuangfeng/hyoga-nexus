"""腾讯日线。只读取 day，qt 只作代码、名称和柜台币种核对。"""

from datetime import date
from functools import partial

import httpx

from ..contracts import RawDaily, SourceError
from .bse import quote_symbol

PRIMARY = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
SECONDARY = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def _fetch(
    url: str, client: httpx.Client, symbol: str, start: date, end: date
) -> RawDaily:
    market, code = quote_symbol(symbol).split(".")
    key = market.lower() + code
    response = client.get(url, params={"param": f"{key},day,{start},{end},640,"})
    obj = response.raise_for_status().json()
    if obj["code"] != 0:
        raise SourceError("source_rejected")
    data = obj["data"][key]
    quote = data["qt"][key]
    if quote[2] != code:
        raise SourceError("invalid_symbol")
    return RawDaily(symbol, quote[1], quote[75 if market == "HK" else 82], data["day"])


primary = partial(_fetch, PRIMARY)
secondary = partial(_fetch, SECONDARY)
