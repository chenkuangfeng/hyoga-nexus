"""离线核验四地固定腾讯日线原始文件，输出日期、字段映射、内容摘要和缺口。"""

import argparse
import hashlib
import json
from pathlib import Path

import httpx

from ..collection.check_daily import DAYS
from ..market import SourceError
from ..market.providers import tencent
from ..market.quality import normalize

SYMBOLS = ("SH.600519", "SZ.000001", "BJ.920001", "HK.00700")
FIELDS = ["trade_date", "open", "close", "high", "low", "raw_volume"]


def inspect(directory: Path) -> dict:
    """仅读固定文件，不回退到网络。保存原始值和数值归一化结果用于独立核对。"""
    dates = list(map(str, DAYS))
    observations = []
    for symbol in SYMBOLS:
        path = directory / f"tencent.{symbol}.json"
        item = {"symbol": symbol, "file": path.name, "ok": False, "missing": None}
        observations.append(item)
        try:
            body = path.read_bytes()
            item["sha256"] = hashlib.sha256(body).hexdigest()

            def respond(request, content=body):
                return httpx.Response(200, content=content)

            with httpx.Client(transport=httpx.MockTransport(respond)) as client:
                raw = tencent.primary(client, symbol, DAYS[0], DAYS[-1])
                page = normalize(raw, "tencent", symbol, DAYS[0], DAYS[-1])
            item["currency"] = page.currency
            item["missing"] = sorted(set(dates) - {r["day"] for r in page.rows})
            item["rows"] = page.rows
            item["ok"] = not item["missing"] and all("volume" in r for r in page.rows)
        except (
            SourceError,
            ValueError,
            TypeError,
            LookupError,
            ArithmeticError,
            OSError,
        ) as exc:
            item["error"] = type(exc).__name__
    return {
        "provider": "tencent",
        "adjust": "none",
        "dates": dates,
        "day_fields": FIELDS,
        "unverified": ["amount", "turnover", "volume_unit_independent_check"],
        "markets": observations,
    }


def main() -> int:
    """输出 JSON；任一市场缺失、损坏或不合格返回非零状态。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    report = inspect(parser.parse_args().directory)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(not row["ok"] for row in report["markets"]))


if __name__ == "__main__":
    raise SystemExit(main())
