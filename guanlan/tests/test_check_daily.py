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
@pytest.mark.parametrize("fault", ["", "duplicate", "missing", "amount", "turnover", "open", "close", "zero", "inf", "nan", "swap"])
def test_daily_sample(symbol, exchange, volume, fault, monkeypatch):
    if fault == "swap":
        from guanlan.collection import check_daily

        original = check_daily.eastmoney

        def swapped(*args):
            for row in original(*args):
                row["open"], row["close"] = row["close"], row["open"]
                yield row

        monkeypatch.setattr(check_daily, "eastmoney", swapped)

    def respond(request):
        code = symbol[3:]
        assert request.url.params["secid"] == f"{exchange}.{code}"
        amount = 100 if fault == "amount" else 10000
        turnover = -1 if fault == "turnover" else 1.25
        prices = {
            "open": "12,10,11,9",
            "close": "10,8,11,9",
            "zero": "10,10,11,0",
            "inf": "10,10,Infinity,9",
            "nan": "NaN,10,11,9",
        }.get(fault, "9,11,11,9")
        lines = [
            f"2025-01-{day:02},{prices},{volume},{amount},20,0,0,{turnover}"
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


@pytest.mark.parametrize("fault", ["", "missing", "broken", "identity", "invalid"])
def test_replay_samples(tmp_path, monkeypatch, capsys, fault):
    """回放复用生产解析，即便缺文件也禁止外发请求。"""
    from guanlan.collection.check_daily import main

    def respond(self, request):
        market, code = request.url.params["secid"].split(".")
        volume = 1000 if market == "116" else 10
        return httpx.Response(200, json={"data": {
            "code": code, "market": int(market),
            "klines": [f"2025-01-{d:02},10,10,11,9,{volume},10000,20,0,0,1" for d in range(6, 11)],
        }})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    assert main(["--save", str(tmp_path)]) == 0
    path = tmp_path / "SH.600519.json"
    original = path.read_bytes()
    if fault == "missing":
        path.unlink()
    elif fault == "broken":
        path.write_bytes(b"{")
    elif fault == "identity":
        path.write_bytes(original.replace(b"600519", b"600518"))
    elif fault == "invalid":
        path.write_bytes(b'{"data":{"klines":[null]}}')
    else:
        assert main(["--save", str(tmp_path)]) == 1
        assert path.read_bytes() == original
    capsys.readouterr()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("unexpected HTTP"))
    assert main(["--replay", str(tmp_path)]) == int(bool(fault))
    output = capsys.readouterr().out
    assert "离线回放" in output and "HK.00700" in output


@pytest.mark.parametrize(
    "values,wrong_key,valid",
    [
        ("20,-5,-0.5", None, True),
        ("20,0,0", None, True),
        ("20,5,0.5", None, True),
        ("-20,0,0", None, False),
        ("Infinity,0,0", None, False),
        ("20,NaN,0", None, False),
        ("20,0,Infinity", None, False),
        ("20,-,0", None, False),
        ("20,5,0.5", "amplitude", False),
        ("20,5,0.5", "change_pct", False),
        ("20,5,0.5", "change", False),
    ],
)
def test_daily_changes(monkeypatch, values, wrong_key, valid):
    """独立模拟比例或价格单位错用，防止核验与生产转换同步出错。"""
    from guanlan.collection import check_daily

    def respond(request):
        lines = [
            f"2025-01-{day:02},10,10,11,9,10,10000,{values},1"
            for day in range(6, 11)
        ]
        return httpx.Response(
            200, json={"data": {"market": 1, "code": "600519", "klines": lines}}
        )

    if wrong_key:
        original = check_daily.eastmoney

        def incorrect(*args):
            for row in original(*args):
                row[wrong_key] = {"amplitude": "20", "change_pct": "5", "change": "0.005"}[wrong_key]
                yield row

        monkeypatch.setattr(check_daily, "eastmoney", incorrect)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        if not valid:
            with pytest.raises((ValueError, ArithmeticError)):
                check(client, "SH.600519")
        else:
            check(client, "SH.600519")
