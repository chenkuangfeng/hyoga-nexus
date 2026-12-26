"""只读核验东财三地日线样本，输出原始行情和归一化结果，不访问数据库。"""

import json
from datetime import date
from decimal import Decimal

import httpx

from guanlan.collection.feeds import eastmoney

DAYS = [date(2025, 1, day) for day in range(6, 11)]


def check(client: httpx.Client, symbol: str) -> None:
    """通过生产映射读取固定一周，日期或字段不一致时抛出 ValueError。"""
    market = symbol[:2]
    lines: list[str] = []

    def fetch(url: str, **kwargs) -> httpx.Response:
        response = client.get(url, **kwargs).raise_for_status()
        lines.extend(response.json()["data"]["klines"])
        print(json.dumps({"symbol": symbol, "klines": lines}))
        return response

    rows = list(eastmoney(fetch, "日线", market, [symbol], DAYS[0], DAYS[-1], {}))
    dates = [row["trade_date"] for row in rows]
    if dates != list(map(str, DAYS)):
        raise ValueError(f"日期覆盖异常 {dates}")
    unit, multiplier = ("share", 1) if market == "HK" else ("lot_100", 100)
    for line, row in zip(lines, rows, strict=True):
        fields = line.split(",")
        shares = Decimal(fields[5]) * multiplier
        amount = Decimal(fields[6])
        turnover = Decimal(fields[10]) / 100
        # 用成交均价识别手与股的数量级错误，不能据此证明供应商统计口径。
        if not (
            shares.is_finite()
            and shares > 0
            and shares == Decimal(row["volume"])
            and row["volume_unit"] == unit
            and row["raw_volume"] == fields[5]
            and amount.is_finite()
            and amount > 0
            and amount == Decimal(row["amount"])
            and Decimal(fields[4]) <= amount / shares <= Decimal(fields[3])
            and turnover.is_finite()
            and turnover >= 0
            and turnover == Decimal(row["turnover"])
        ):
            raise ValueError(f"{row['trade_date']} 量额或换手率异常")
        print(json.dumps(row))


def main() -> int:
    """逐市场独立检查，任一样本失败返回非零退出码。"""
    failed = False
    with httpx.Client(timeout=15) as client:
        for symbol in ("SH.600519", "SZ.000001", "HK.00700"):
            try:
                check(client, symbol)
            except (
                httpx.HTTPError,
                LookupError,
                TypeError,
                ValueError,
                ArithmeticError,
            ) as exc:
                print(symbol, type(exc).__name__, exc)
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
