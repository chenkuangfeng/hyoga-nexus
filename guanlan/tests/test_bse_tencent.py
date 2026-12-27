"""北交所存量代码按官方对照表请求，回包必须核实新代码，入库保留原键。"""

from datetime import date, datetime

import httpx
import pytest
from guanlan import jobs, schedules
from guanlan.collection import engine, feeds
from guanlan.collection.catalog import Selection
from guanlan.market import SourceError, routing
from guanlan.market.providers import bse, tencent
from guanlan.market.windows import ZONE


def test_mapping():
    assert len(bse._MAPPING) == len({v[0] for v in bse._MAPPING.values()}) == 248
    for old in ("430017", "430047", "430090", "430139", "430198"):
        assert bse.quote_symbol("BJ." + old) == "BJ.920" + old[3:]
    assert bse.quote_symbol("BJ.837023") == "BJ.920123"
    for symbol in ("BJ.920123", "BJ.499999", "SH.430017", "SZ.000001"):
        assert bse.quote_symbol(symbol) == symbol
    assert bse.history_start("BJ.430139", date(2022, 6, 20)) == date(2022, 10, 28)


def test_quote_aliases():
    def call(url):
        assert url.endswith("q=bj920123")
        values = [""] * 50
        values[2], values[30], values[40] = "920123", "20261009150000", "T"
        return httpx.Response(200, content=f'v_bj920123="{"~".join(values)}";'.encode())

    targets = ["BJ.837023", "BJ.920123"]
    rows = list(feeds.tencent(call, "交易状态", "BJ", targets, None, None, {}))
    assert [r["security_id"] for r in rows] == targets


def test_wrong_quote_code():
    def reply(req):
        assert req.url.params["param"].startswith("bj920017,day,")
        return httpx.Response(200, json={"code": 0, "data": {
            "bj920017": {"qt": {"bj920017": ["", "样本", "430017"]}}
        }})

    with (
        httpx.Client(transport=httpx.MockTransport(reply)) as client,
        pytest.raises(SourceError, match="invalid_symbol"),
    ):
        tencent.primary(client, "BJ.430017", date(2022, 6, 10), date(2024, 1, 30))


def test_bse_init_keeps_local_key(cfg, monkeypatch):
    """跨 2025 年切换日的所有窗口均按现代码发出，旧代码可读回历史。"""
    requests = []

    def request(self, method, url, **kwargs):
        code, _, lo, hi, *_ = kwargs["params"]["param"].split(",")
        requests.append((code, lo, hi))
        quote = ["", "星昊医药", "920017"] + [""] * 79 + ["CNY"]
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "code": 0, "data": {"bj920017": {
                "qt": {"bj920017": quote}, "day": [[hi, "2", "2", "3", "1", "10"]]
            }}
        })

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(routing, "sleep", lambda _: None)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','fixture','{}','succeeded');
            INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
            VALUES ('BJ','BJ.430017','2024-01-01','csv','bse',1,'星昊医药','2022-06-10')""")
        schedules.update_task(db, "universe", collection=Selection(
            source="tencent", exchanges=["BJ"], years=5, datasets=["日线"],
        ))
        assert engine.enqueue(db, "universe", "bj", "manual", initialize=True,
                              now=datetime(2026, 12, 27, 19, tzinfo=ZONE))
    assert jobs.run_one(cfg)
    assert requests[0][1] == "2023-05-31" and requests[-1][2] == "2026-12-25"
    assert {code for code, _, _ in requests} == {"bj920017"}
    with cfg.db() as db:
        assert db.execute("SELECT state FROM job WHERE request_key='bj'").fetchone()["state"] == "succeeded"
        assert {r["symbol"] for r in db.facts(
            "daily_bar", "SELECT DISTINCT symbol FROM daily_bar"
        )} == {"BJ.430017"}
