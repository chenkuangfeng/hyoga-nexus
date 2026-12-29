"""时间隔离、因子覆盖和真实双模型滚动消融。"""

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.dragon.experiments import evaluate
from guanlan.dragon.factors import CATALOG, NAMES
from guanlan.dragon.lab import analyze
from guanlan.dragon.study import walk
from guanlan.market.windows import ZONE


def event(day):
    """同一席位先净买再净卖，另一个参与者是匿名机构。"""
    buy = day % 5 != 1

    def seat(code, side, b, s):
        return {
            "code": code,
            "buy": b,
            "sell": s,
            "net": b - s,
            "name": "测试" if code else "机构专用",
            "details": [{"side": side}],
        }

    return {
        "buyers": {"A": "甲", "B": "乙"} if buy else {},
        "sellers": {} if buy else {"A": "甲"},
        "amount": 1000,
        "net": 30 if buy else -10,
        "turnover": 0.21,
        "change_pct": 0.1,
        "rows": [
            seat("A", "buy" if buy else "sell", 40 if buy else 0, 0 if buy else 20),
            *([seat("B", "buy", 30, 0)] if buy else []),
            seat(None, "sell", 0, 10),
        ],
        "notices": ["大股东减持"],
        "flows": {"主力": 0.1},
        "float_cap": 1e9,
    }


def test_point_in_time():
    days = list(range(30))
    events = {(i, "S"): event(i) for i in days}
    themes = defaultdict(dict, {d: {"S": ("甲", 1 + d % 4)} for d in days})
    pools = defaultdict(
        Counter,
        {
            d: Counter({"涨停": 2, "跌停": 1, "炸板": 1, ("题材", "甲"): 1})
            for d in days
        },
    )
    bars = {
        ("S", i): {"opening": 10, "closing": 10.2, "high": 11, "low": 9, "volume": 10}
        for i in days
    }

    def generate():
        return walk(days, events, bars, pools, themes, defaultdict(list))[0]

    seq = generate()
    assert len(seq) == 28 and not seq[1]["eligible"]
    assert len(set(NAMES)) == len(CATALOG) == len({r["id"] for r in CATALOG}) == 150

    def value(i, k):
        return seq[i]["features"][NAMES.index(k)]

    assert value(0, "平滑胜率") == 0.5 and value(2, "平滑胜率") > 0.5
    assert value(1, "前买转卖率") == 0.5
    assert value(0, "机构净额占比") == -0.01
    assert value(0, "减持公告") == 1
    assert value(0, "主力净占比") == 0.1
    assert value(0, "组合胜率") is None and value(2, "组合胜率") == 1
    assert value(0, "三日再见卖榜率") is None and value(2, "三日再见卖榜率") is None
    assert value(4, "三日再见卖榜率") is not None
    assert value(0, "二十日动量") is None and value(20, "二十日动量") == 0
    bars["S", 10]["closing"] = 9
    events[10, "S"]["net"] = -99
    updated = generate()
    assert [r["features"] for r in updated[:10]] == [r["features"] for r in seq[:10]]
    assert updated[10]["features"] != seq[10]["features"]


def sample(n):
    result = []
    for i in range(n):
        for j in range(7):
            features = [None] * 150
            features[0] = j
            features[1] = j * 2
            features[2] = 0.5
            features[42] = i % 5 + j % 3
            features[82] = i
            features[110] = (j + i) % 7
            result.append(
                {
                    "day": i,
                    "exit": i + 2,
                    "symbol": str(j),
                    "score": j,
                    "eligible": True,
                    "features": features,
                    "profit": (j - 3) * (1 if i < 20 else -1) + i * 0.001,
                }
            )
    return result


def test_diagnostics():
    result = analyze(sample(40), {})
    json.dumps(result, allow_nan=False)
    metrics = result["factors"]
    assert metrics[0]["state"] == "方向反转"
    assert metrics[0]["prior"] == 1 and metrics[0]["recent"] == -1
    assert metrics[2]["state"] == "常量" and metrics[2]["rank"] is None
    assert metrics[3]["state"] == "覆盖不足" and metrics[3]["n"] == 0
    assert metrics[82]["method"] == "时间序列" and metrics[82]["rank"] == 1
    assert any(r["corr"] == 1 and r["left"] == NAMES[0] for r in result["pairs"])
    assert analyze(sample(10), {})["factors"][0]["trend"] == "递增"


def test_walk_forward():
    pytest.importorskip("catboost")
    rows = sample(102)
    del rows[-1]["profit"]
    result = evaluate(rows, "C")
    assert len(result["folds"]) == 3
    for fold in result["folds"]:
        assert fold["exit"] < fold["start"] and fold["removed"] == 1
    scores = {r["name"]: r for r in result["comparison"]}
    assert len(scores) == 6
    assert scores["规则"]["n"] == 149 and scores["规则"]["excluded"] == 1
    assert scores["组合"]["brier"] is not None
    json.dumps(result, allow_nan=False)


def test_experiment_api(cfg):
    day = str(datetime.now(ZONE).date() - timedelta(days=1))
    path = f"dragon/experiments?market=SH&day={day}"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.get(path).status_code == 401
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.post(path + "&omit=Z").status_code == 422
        res = client.post(path + "&omit=A01")
        assert res.is_success, res.text
        assert res.json()["result"]["reason"]
        assert client.get(path).json() == [res.json()]
        assert client.get("dragon?market=SH").json()["rows"] == []
