"""用固定响应验证双源采样与离线审计。"""

import json

import httpx
import pytest
from guanlan.collection.check_daily import main


def respond(self, request):
    """两来源使用不同价格精度，沪深成交量以手计。"""
    params = request.url.params
    if "secid" in params:
        market, code = params["secid"].split(".")
        volume = 1000 if market == "116" else 10
        lines = [
            f"2025-01-{d:02},9,10,11,8,{volume},10000,30,0,0,1" for d in range(6, 11)
        ]
        return httpx.Response(
            200, json={"data": {"market": market, "code": code, "klines": lines}}
        )
    key, window = params["param"].split(",", 1)
    assert window == "day,2025-01-06,2025-01-10,640,"
    hk = key.startswith("hk")
    quote = ["", "样本", key[2:]] + [""] * 80
    quote[75 if hk else 82] = "HKD" if hk else "CNY"
    rows = [
        [f"2025-01-{d:02}", 9, "10.00", 11, 8, 1000 if hk else 10]
        for d in range(10, 5, -1)
    ]
    return httpx.Response(
        200, json={"code": 0, "data": {key: {"qt": {key: quote}, "day": rows}}}
    )


@pytest.mark.parametrize(
    "fault", ["", "price", "volume", "absent", "gap", "file", "identity", "east"]
)
def test_compare(tmp_path, monkeypatch, fault):
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    assert main(["--compare", "--save", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("*.json"))) == 6
    path = tmp_path / "tencent.SH.600519.json"
    original = path.read_bytes()
    assert main(["--compare", "--save", str(tmp_path)]) == 1
    assert path.read_bytes() == original
    payload = json.loads(original)
    data = payload["data"]["sh600519"]
    rows = data["day"]
    if fault == "price":
        rows[0][2] = 11
    elif fault == "volume":
        rows[0][5] = 1000
    elif fault == "absent":
        rows[0].pop()
    elif fault == "gap":
        rows.pop(0)
    elif fault == "identity":
        data["qt"]["sh600519"][2] = "600518"
    elif fault == "east":
        (tmp_path / "SH.600519.json").unlink()
    path.write_text(json.dumps(payload))
    if fault == "file":
        path.unlink()
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("unexpected HTTP")
    )
    report = tmp_path / "audit.json"
    args = ["--compare", "--replay", str(tmp_path), "--report", str(report)]
    assert main(args) == int(bool(fault))
    result = json.loads(report.read_text())
    assert result["mode"] == "replay"
    sh, sz, hk = result["markets"]
    assert sz["ok"] and hk["ok"] and sh["ok"] == (not fault)
    source = sh["sources"]["tencent"]
    if fault in ("price", "volume", "absent"):
        (diff,) = sh["differences"]
        assert diff["day"] == "2025-01-10"
        assert diff["field"] == ("close" if fault == "price" else "volume")
        assert (
            diff["tencent"]
            == {"price": "11", "volume": "100000", "absent": None}[fault]
        )
    elif fault == "gap":
        assert source["missing"] == ["2025-01-10"]
    elif fault in ("file", "identity"):
        assert source["missing"] is None and source["error"]
    elif fault == "east":
        assert source["missing"] == [] and sh["differences"] is None
    else:
        report.write_text("protected")
        assert main(args) == 1
        assert report.read_text() == "protected"
