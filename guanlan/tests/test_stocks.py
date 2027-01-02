"""全市场股票查询和批量快照使用隔离库和固定报价。"""

from datetime import datetime

import httpx
from fastapi.testclient import TestClient
from guanlan import jobs, purge, watchlist
from guanlan.api import create_app
from guanlan.collection import engine, universe
from guanlan.collection.tables import table_name
from guanlan.market.windows import ZONE
from test_universe import seed_market

NOW = datetime(2026, 1, 8, 10, 0, tzinfo=ZONE)


def quote(code):
    fields = [""] * 50
    for i, v in {
        1: "样本",
        2: code,
        3: "12.34",
        4: "12",
        5: "12",
        6: "150",
        30: "20260108100000",
        33: "13",
        34: "11",
        37: "150",
        39: "12",
        44: "20",
        45: "30",
        46: "1.5",
        49: "1.24",
    }.items():
        fields[i] = v
    return f'v_sh{code}="' + "~".join(fields) + '";'


def test_quotes(cfg, monkeypatch):
    with cfg.db() as db:
        seed_market(db)
        assert not universe.quote_targets(db, ["SH"], NOW.replace(hour=12), True)
        assert not universe.quote_targets(db, ["SH"], NOW.replace(day=9), True)
        assert not universe.quote_targets(db, ["SZ"], NOW, True)
        for ds, subject in (("同花顺行业成员", "零售"), ("同花顺概念成员", "消费")):
            db.execute(
                f"""INSERT INTO {table_name(ds)}(market,symbol,business_date,provider,identity_key,job_id,subject,record_id)
              VALUES ('SH','','2026-01-05','ths','a',1,%s,'600004')""",
                (subject,),
            )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("stocks/search", json={}).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        plan = {
            "source": "auto",
            "datasets": ["行情快照"],
            "years": 1,
            "exchanges": ["SH"],
        }
        assert (
            c.patch(
                "schedules/quotes", json={"collection": {**plan, "exchanges": []}}
            ).status_code
            == 422
        )
        assert c.patch(
            "schedules/quotes", json={"collection": plan, "enabled": True}
        ).is_success
        assert c.post("stocks/search", json={}).json()["total"] == 2
        with cfg.db() as db:
            db.execute(
                "UPDATE schedule_task SET next_run_at=%s WHERE code='quotes'", (NOW,)
            )
            jobs.schedule(db, NOW)
            assert not engine.enqueue(db, "quotes", "another", "manual", now=NOW)
        calls = []

        def respond(client, method, url, **kwargs):
            calls.append(url)
            return httpx.Response(
                200,
                request=httpx.Request(method, url),
                content=quote("600004").encode("gb18030"),
            )

        monkeypatch.setattr(engine.CollectionClient, "request", respond)
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute(
                "SELECT state,result FROM job WHERE schedule_code='quotes'"
            ).fetchone()
            assert job["state"] == "partial", job
            assert job["result"][0]["failed"] == ["SH.600005"]
            assert [
                r["symbol"]
                for r in db.execute(
                    "SELECT symbol FROM collection_cursor WHERE dataset='行情快照'"
                )
            ] == ["SH.600004"]
        assert calls == ["https://qt.gtimg.cn/q=sh600004,sh600005"]
        for term in ("yb", "yangben", "样本", "600004", "sh.600004"):
            data = c.post(
                "stocks/search",
                json={
                    "keyword": term,
                    "industries": ["零售"],
                    "concepts": ["消费"],
                    "boards": ["主板"],
                },
            ).json()
            assert data["total"] == data["quoted"] == 1, data
            assert data["rows"][0]["market_cap"] == 3000000000
        assert (
            c.post("stocks/search", json={"sort": "last"}).json()["rows"][1]["last"]
            is None
        )
        with cfg.db() as db:
            watchlist.add_items(
                db, watchlist.WatchlistAddRequest(symbols=["SH.600004"])
            )
            db.execute("""
                INSERT INTO income_statement
                  (market,symbol,business_date,provider,identity_key,job_id,revenue,net_income,extra)
                VALUES ('SH','SH.600004','2025-09-30','csv','r1',1,120000,-500,'{"currency":"人民币"}'),
                       ('SH','SH.600004','2025-12-31','csv','r2',1,300000,100,'{"filing_date":"2099-01-01"}')
            """)
            item = watchlist.list_watchlist(db)["items"][0]
            assert (item["industries"], item["concepts"]) == (["零售"], ["消费"])
            assert (item["volume_ratio"], item["pe_ttm"], item["pb"]) == (1.24, 12, 1.5)
            assert (item["market_cap"], item["float_cap"]) == (3000000000, 2000000000)
            assert (item["revenue"], item["net_income"]) == (120000, -500)
            assert str(item["report_period"]) == "2025-09-30"
            assert item["report_currency"] == "CNY"
            watchlist.remove_item(db, "SH.600004")
            stamp = db.execute("SELECT archived_at FROM watchlist_archive").fetchone()[
                "archived_at"
            ]
            assert purge.purge_archive(db, "SH.600004", stamp)
            assert db.execute("SELECT last FROM quote_snapshot").fetchone()
            assert not db.facts("daily_bar", "SELECT * FROM daily_bar")


def test_batch_boundaries_and_identity():
    """响应顺序无关，单次上限 50，拒收未请求或重复的证券。"""
    import pytest
    from guanlan.collection.feeds import tencent

    symbols = [f"SH.{600000 + i}" for i in range(51)]
    batches = []

    def call(url):
        codes = url.split("=")[1].split(",")
        batches.append(len(codes))
        text = "\n".join(quote(c[2:]) for c in reversed(codes))
        return httpx.Response(200, content=text.encode("gb18030"))

    rows = list(tencent(call, "行情快照", "SH", symbols, None, None, {}))
    assert batches == [50, 1]
    assert sorted(r["security_id"] for r in rows) == symbols
    for text in (quote("600099"), quote("600000") + "\n" + quote("600000")):
        response = httpx.Response(200, content=text.encode("gb18030"))
        with pytest.raises(ValueError, match="identity"):
            list(
                tencent(
                    lambda url, res=response: res,
                    "行情快照",
                    "SH",
                    symbols[:1],
                    None,
                    None,
                    {},
                )
            )
