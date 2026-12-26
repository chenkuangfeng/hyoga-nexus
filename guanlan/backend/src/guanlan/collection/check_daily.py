"""只读核验东财三地日线样本，输出原始行情和归一化结果，不访问数据库。"""

import argparse
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from guanlan.collection.feeds import eastmoney

DAYS = [date(2025, 1, day) for day in range(6, 11)]


def check(client: httpx.Client, symbol: str, save: Path | None = None) -> None:
    """通过生产映射读取固定一周，日期或字段不一致时抛出 ValueError。"""
    market = symbol[:2]
    lines: list[str] = []

    def fetch(url: str, **kwargs) -> httpx.Response:
        response = client.get(url, **kwargs).raise_for_status()
        if save is not None:
            save.mkdir(parents=True, exist_ok=True)
            with (save / f"{symbol}.json").open("xb") as file:
                file.write(response.content)
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("rc", 0) != 0:
            raise ValueError("行情响应异常")
        rows = payload["data"]["klines"]
        if not isinstance(rows, list) or not all(isinstance(row, str) for row in rows):
            raise ValueError("行情行格式异常")
        lines.extend(rows)
        print(json.dumps({"symbol": symbol, "klines": lines}))
        return response

    rows = list(eastmoney(fetch, "日线", market, [symbol], DAYS[0], DAYS[-1], {}))
    dates = [row["trade_date"] for row in rows]
    if dates != list(map(str, DAYS)):
        raise ValueError(f"日期覆盖异常 {dates}")
    unit, multiplier = ("share", 1) if market == "HK" else ("lot_100", 100)
    for line, row in zip(lines, rows, strict=True):
        fields = line.split(",")
        prices = tuple(map(Decimal, fields[1:5]))
        opening, close, high, low = prices
        if not (
            all(price.is_finite() and price > 0 for price in prices)
            and low <= opening <= high
            and low <= close <= high
            and prices == tuple(Decimal(row[key]) for key in ("open", "close", "high", "low"))
        ):
            raise ValueError(f"{row['trade_date']} 开收高低价异常")
        # 除权日的参考价可能不同于前一交易日收盘价，仅核对供应商当行口径。
        amplitude, change_pct, change = map(Decimal, fields[7:10])
        if not (
            amplitude.is_finite()
            and amplitude >= 0
            and change_pct.is_finite()
            and change.is_finite()
            and amplitude / 100 == Decimal(row["amplitude"])
            and change_pct / 100 == Decimal(row["change_pct"])
            and change == Decimal(row["change"])
        ):
            raise ValueError(f"{row['trade_date']} 振幅或涨跌字段异常")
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
            and low <= amount / shares <= high
            and turnover.is_finite()
            and turnover >= 0
            and turnover == Decimal(row["turnover"])
        ):
            raise ValueError(f"{row['trade_date']} 量额或换手率异常")
        print(json.dumps(row))


def replay(directory: Path, symbol: str) -> httpx.MockTransport:
    """仅从固定样本文件读取，任何读取失败都不能回退到网络。"""
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=(directory / f"{symbol}.json").read_bytes())

    return httpx.MockTransport(respond)


def main(argv: list[str] | None = None) -> int:
    """逐市场独立检查，任一样本失败返回非零退出码。"""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save", type=Path, help="留存原始响应，不覆盖已有样本")
    mode.add_argument("--replay", type=Path, help="仅使用指定目录中的样本")
    args = parser.parse_args(argv)
    print("离线回放" if args.replay else "联网核验")
    failed = False
    for symbol in ("SH.600519", "SZ.000001", "HK.00700"):
        transport = replay(args.replay, symbol) if args.replay else None
        with httpx.Client(timeout=15, transport=transport) as client:
            try:
                check(client, symbol, args.save)
            except (
                httpx.HTTPError,
                OSError,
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
