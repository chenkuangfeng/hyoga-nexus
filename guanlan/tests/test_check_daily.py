"""固定样本的离线核验，不依赖供应商可用性。"""

import httpx
import pytest
from guanlan.collection.check_daily import check


@pytest.mark.parametrize(
    "symbol,exchange,volume",
    [
        ("SH.600519", 1, 10),
        ("SZ.000001", 0, 10),
        ("HK.00700", 116, 1000),
    ],
)
@pytest.mark.parametrize("fault", ["", "duplicate", "missing", "amount", "turnover"])
def test_daily_sample(symbol, exchange, volume, fault):
    def respond(request):
        code = symbol[3:]
        assert request.url.params["secid"] == f"{exchange}.{code}"
        amount = 100 if fault == "amount" else 10000
        turnover = -1 if fault == "turnover" else 1.25
        lines = [
            f"2025-01-{day:02},10,10,11,9,{volume},{amount},20,0,0,{turnover}"
            for day in range(6, 11)
        ]
        if fault == "duplicate":
            lines[1] = lines[0]
        if fault == "missing":
            lines.pop()
        return httpx.Response(
            200,
            json={
                "data": {
                    "market": exchange,
                    "code": code,
                    "klines": lines,
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        if fault:
            with pytest.raises(ValueError):
                check(client, symbol)
        else:
            check(client, symbol)
