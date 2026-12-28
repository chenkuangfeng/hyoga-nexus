"""本地策略、字段投影、时间窗口与自选隔离回归。"""
from datetime import date

import pytest
from fact_seed import bars
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.screening.catalog import METRICS, Rule
from guanlan.screening.engine import combine, evaluate
from pydantic import ValidationError


def test_expressions():
    series = {"k": [30, 10, 20], "d": [20, 15, 10], "volume": [300, 90, 110]}
    for op in ("cross_up", "cross_down"):
        assert evaluate(Rule(field="k", op=op, other="d", days=2, mode="any"), series)
    assert evaluate(Rule(field="volume", op="multiple", value=3, days=2), series)
    assert evaluate(Rule(field="k", op="high", days=3), series)
    assert not evaluate(Rule(field="k", op="low", days=3), series)
    assert evaluate(Rule(field="k", op="between", value=10, upper=30, days=3), series)
    assert evaluate(Rule(field="k", op="gt", days=4), series) is None
    assert combine("any", [None, True])
    assert combine("all", [None, False]) is False
    assert combine("any", [None, False]) is None
    for params in [
        {"field": "bogus", "op": "gt"},
        {"field": "k", "op": "above", "other": "volume"},
        {"field": "k", "op": "top", "value": 101},
        {"field": "roe", "op": "high", "days": 20},
    ]:
        with pytest.raises(ValidationError):
            Rule(**params)


def seed(db, *, portfolio=False):
    """造三只名录股票与一只名录外自选股，前两只分别命中与未命中，第三只缺日线。"""
    db.execute("""INSERT INTO watchlist_item(symbol,market,alias,note) VALUES
        ('SH.600001','SH','甲','保留'),('SH.600002','SH','乙',''),('SH.600004','SH','池外','');
        INSERT INTO watchlist_group(name) VALUES ('关注'),('命中');
        INSERT INTO watchlist_item_group VALUES('SH.600001',1);
        INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded');
        INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        SELECT 'SH',s,'2026-01-05','csv',s,1,n,'2025-01-01'
        FROM (VALUES ('SH.600001','甲'),('SH.600002','乙'),('SH.600003','丙')) v(s,n);
        INSERT INTO public_stock_sns_sseinfo(market,symbol,business_date,provider,identity_key,job_id,subject,record_id,question,reply,replied_time)
        VALUES ('SH','SH.600001','2026-01-05','akshare','qa',1,'SH.600001','1','项目进展如何','项目处于验收阶段','2026-01-06');
        INSERT INTO financial_indicator(market,symbol,business_date,provider,identity_key,job_id,roe)
        VALUES ('SH','SH.600001','2025-12-31','csv','a',1,0.15),
               ('SH','SH.600001','2026-03-31','csv','b',1,0.01);
        INSERT INTO public_stock_board_industry_cons_em(market,business_date,provider,identity_key,job_id,subject,record_id)
        VALUES ('SH','2026-01-08','csv','a',1,'银行','600001')""")

    for symbol in ("SH.600001", "SH.600002", "SH.600004"):
        bars(
            db,
            symbol,
            date(2026, 1, 8) if portfolio and symbol == "SH.600002" else date(2026, 1, 5),
            1 if portfolio and symbol == "SH.600002" else 4,
            turnover="0.06",
            volume=100,
            closing=lambda i, symbol=symbol: (
                8 if symbol == "SH.600002" else 30 if i == 3 else 12
            ),
        )
    bars(db, "SH.600001", date(2025, 12, 30), 6, turnover="0.06", volume=100)
    if not portfolio:
        return
    # 组合使用独立的共同历史段，乙缺少前一日，仍不能判定交叉。
    for n in (2, 3):
        bars(db, f"SH.60000{n}", date(2025, 11, 1), 30, volume=100,
             closing=lambda i, n=n: 12 + (i * n) % 7)


def test_local_screen(cfg):
    with cfg.db() as db:
        seed(db)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        path = "screening"
        assert c.get(path).status_code == 401
        assert c.post(path + "/run", json={}).status_code == 403
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        meta = c.get(path).json()
        assert len({m["category"] for m in meta["metrics"]}) == 8
        assert "行业成员 · 银行" in meta["boards"]

        def run(rules, **scope):
            resp = c.post(path + "/run", json={"blocks": [{"rules": rules}], **scope})
            assert resp.is_success, resp.text
            return resp.json()["rows"]

        rows = run([{"field": "close", "op": "top", "value": 50}])
        assert [r["status"] for r in rows] == ["hit", "miss", "missing"]
        assert rows[0]["values"]["close"] == 30
        rules = [
            {"field": "k", "op": "cross_up", "other": "d"},
            {"field": "roe", "op": "ge", "value": 15},
        ]
        rows = run(rules, boards=["行业成员 · 银行"])
        assert (
            len(rows) == 1
            and rows[0]["status"] == "hit"
            and rows[0]["dates"]["roe"] == "2025-12-31"
        )
        assert not run(rules, markets=["BJ"])
        for scope in ({"markets": ["HK"]}, {"groups": [1]}, {"universe": False}):
            resp = c.post(path + "/run", json={"blocks": [{"rules": rules}], **scope})
            assert resp.status_code == 422
        assert run(rules)[1]["status"] == "missing"
        keys = list(METRICS)
        for i in range(0, len(keys), 12):
            run([{"field": k, "op": "gt"} for k in keys[i : i + 12]])
        data = {"name": "测试", "spec": {"blocks": [{"rules": rules}]}}
        url = path + "/strategies"
        assert c.post(url, json=data).status_code == 201
        assert c.post(url, json=data).status_code == 409
        assert c.put(url + "/1", json={**data, "pinned": True}).is_success
        assert c.get(path).json()["strategies"][0]["pinned"]
        assert c.delete(url + "/1").is_success
        assert not c.get(path).json()["strategies"]
        for symbols, status in [
            (["SH.600001", "SH.600004"], 409),
            (["SH.600001"], 200),
        ]:
            assert (
                c.post(
                    path + "/members", json={"group_id": 2, "symbols": symbols}
                ).status_code
                == status
            )
        with cfg.db() as db:
            assert (
                db.execute("SELECT count(*) n FROM watchlist_item_group").fetchone()[
                    "n"
                ]
                == 2
            )
            assert (
                db.execute(
                    "SELECT note FROM watchlist_item WHERE symbol='SH.600001'"
                ).fetchone()["note"]
                == "保留"
            )
            assert db.execute("SELECT count(*) n FROM job").fetchone()["n"] == 1


def test_basket_history(cfg):
    with cfg.db() as db:
        seed(db)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        spec = {"as_of": "2026-01-07", "blocks": [{"rules": [{"field":"close","op":"gt","value":10}]}]}
        assert c.post("screening/run",json=spec).json()["rows"][0]["values"]["close"] == 12
        assert not c.post("screening/run",json=dict(spec,boards=["行业成员 · 银行"])).json()["rows"]
        body = {"as_of":"2026-01-08","symbols":["SH.600001","SH.600002"]}
        r = c.post("screening/risk",json=body).json()
        assert r["samples"] == 3 and r["sectors"] == {"银行":1,"未知":1}
        assert c.post("screening/risk",json=dict(body,symbols=["SH.600001"]*2)).status_code==422


def test_basket_metrics():
    from guanlan.screening.risk import metrics

    prices = [[100,100]] + [[80,100] for _ in range(22)]
    r = metrics(prices)
    assert r["drawdown"] == pytest.approx(.1)
    assert r["correlations"][0][1] is None
    assert sum(r["contributions"]) == pytest.approx(1)
    prices[4][0] = None
    r = metrics(prices)
    assert r["samples"] == 20 and r["drawdown"] is None
    assert r["cvar"] >= r["var"]
