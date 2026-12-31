"""六个适配器和分组采集闭环仅使用本地样本与隔离 PostgreSQL。"""
import json
import os
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fact_seed import revise
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import bao_worker, feeds
from guanlan.collection.catalog import FEEDS, OWNER, SCHEMA

DAY = date.today()
SYMBOL = "SH.600519"


def response(data):
    return httpx.Response(200, json=data)


@pytest.mark.parametrize(
    "market,code,column",
    [
        ("SH", "600519", "szse"),
        ("SZ", "300750", "szse"),
        ("BJ", "920001", "szse"),
        ("HK", "00700", "hke"),
    ],
)
def test_cninfo(market, code, column):
    def call(url, **kwargs):
        if url.endswith(".json"):
            assert column + "_stock.json" in url
            return response(
                {
                    "stockList": [
                        {
                            "code": code,
                            "category": "港股" if market == "HK" else "A股",
                            "orgId": "issuer",
                            "zwjc": "样本",
                        }
                    ]
                }
            )
        data = kwargs["data"]
        assert data["stock"] == code + ",issuer" and data["column"] == column
        return response(
            {
                "totalAnnouncement": 2,
                "announcements": [
                    {
                        "announcementId": data["pageNum"],
                        "secCode": code,
                        "announcementTime": 1704067200000,
                        "announcementTitle": "<em>公告</em>",
                        "adjunctUrl": "final/2024/test.pdf",
                    }
                ],
            }
        )

    rows = list(
        feeds.cninfo(call, "事件索引", market, [market + "." + code], DAY, DAY, {})
    )
    assert len(rows) == 2 and rows[0]["title"] == "公告"
    assert rows[0]["attachment_url"].endswith("test.pdf") and "issuer" in rows[0]["url"]


def test_protocols():
    args = ("SH", [SYMBOL], DAY, DAY, {})
    parts = ["1"] * 50
    parts[2] = "600519"
    parts[30] = "20261225150000"
    quote = httpx.Response(200, text='v_sh600519="' + "~".join(parts) + '";')
    assert next(feeds.tencent(lambda url: quote, "行情快照", *args))["last"] == "1"
    prices = {
        "data": {
            "code": "600519",
            "market": 1,
            "klines": ["2026-01-02,5,6,7,4,100,300,1,2,3,4"],
        }
    }
    assert (
        next(feeds.eastmoney(lambda *a, **k: response(prices), "日线", *args))[
            "turnover"
        ]
        == "0.04"
    )
    ths = {
        "flashData": json.dumps(
            {"title": ["日期", "营业收入"], "report": [["2025-12-31"], [100]]}
        )
    }
    sina = {
        "result": {
            "data": {
                "report_list": {
                    "20251231": {
                        "data": [{"item_title": "营业收入", "item_value": 100}]
                    }
                }
            }
        }
    }
    for func, data in [(feeds.sina, sina), (feeds.ths, ths)]:
        row = next(func(lambda *a, data=data, **k: response(data), "利润表", *args))
        assert row["revenue"] == 100 and row["report_id"] == "SH.600519/2025-12-31"

    assert len(OWNER) == 105
    for ds in OWNER:
        assert set(SCHEMA[ds]["keys"]) <= set(SCHEMA[ds]["fields"]) | {"adjust"}


@pytest.fixture
def browser(cfg):
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("datasets").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        yield c


def test_group_import(cfg, browser, tmp_path):
    cfg.inbox = str(tmp_path)
    c = browser
    url = "schedules/reference"
    plan = {
        "datasets": ["日历", "股本"],
        "markets": ["SH"],
        "source": "csv",
        "years": 2,
        "symbols": [],
    }
    assert (
        c.patch(url, json={"collection": {**plan, "datasets": ["日线"]}}).status_code
        == 422
    )
    assert c.patch(url, json={"collection": plan}).json()["collection"] == plan
    assert c.patch(url, json={"name": "范围测试"}).json()["collection"] == plan
    path = tmp_path / "日历-SH.csv"
    for i, value in enumerate(["1", "1", "0"]):
        path.write_text(f"exchange,calendar_date,is_open\nSH,{DAY},{value}\n")
        headers = {"Idempotency-Key": str(i)}
        r = c.post(url + "/run", headers=headers)
        assert (
            r.status_code == 202
            and r.json() == c.post(url + "/run", headers=headers).json()
        )
        assert jobs.run_one(cfg)
        log = c.get(url + "/logs").json()[0]
        assert log["state"] == "partial" and log["result"][0]["written"] == [1, 0, 1][i]
    current = c.get("datasets/日历").json()
    assert current["total"] == 1 and current["rows"][0]["body"]["is_open"] is False
    assert c.patch(url, json={"enabled": True}).is_success
    with cfg.db() as db:
        jobs.schedule(db, datetime.now(UTC) + timedelta(days=3))
    assert c.patch(
        url, json={"collection": {**plan, "markets": ["HK"]}, "enabled": False}
    ).is_success
    assert jobs.run_one(cfg)
    assert c.get(url + "/logs").json()[0]["result"][0]["error"] == "scope_changed"
    assert c.get("datasets/日历").json()["total"] == 0


def test_supported_sources_and_fallback(cfg, browser, monkeypatch):
    c = browser
    plan = {
        "datasets": ["利润表"],
        "markets": ["SH"],
        "source": "auto",
        "years": 2,
        "symbols": [SYMBOL],
    }
    url = "schedules/reports"
    assert c.patch(url, json={"collection": plan}).is_success
    # 模拟旧计划指向已移除的来源，禁止定时与手动执行。
    with monkeypatch.context() as unavailable:
        for provider in ("sina", "ths"):
            unavailable.delitem(FEEDS[provider], "利润表")
        assert c.patch(url, json={"enabled": True}).status_code == 409
        assert c.post(url + "/run", headers={"Idempotency-Key": "a"}).status_code == 409
        assert not c.get(url + "/logs").json()
    calls = []

    def respond(self, method, url, **kwargs):
        calls.append(url)
        req = httpx.Request(method, url)
        if "sina" in url:
            return httpx.Response(429, request=req, headers={"Retry-After": "600"})
        return httpx.Response(
            200,
            request=req,
            json={
                "flashData": json.dumps(
                    {"title": ["日期", "营业收入"], "report": [[str(DAY)], [100]]}
                )
            },
        )

    monkeypatch.setattr(httpx.Client, "request", respond)
    with cfg.db() as db:
        assert jobs.run_schedule_now(db, "reports", "sample")
    assert jobs.run_one(cfg)
    assert len(calls) == 2
    with cfg.db() as db:
        assert (
            db.execute("SELECT provider FROM income_statement").fetchone()["provider"]
            == "ths"
        )
        assert (
            db.execute("SELECT vendor FROM source_cooldown").fetchone()["vendor"]
            == "sina"
        )


def test_eastmoney_public_and_hk():
    """各榜单独立成键，验证 LPR 百分数与港股柜台。"""

    def call(url, params):
        if "push2ex" in url:
            return response({"rc": 0, "data": {"qdate": params["date"], "tc": 1, "pool": [{"c": "600519", "p": 12300}]}})
        if "push2his" in url:
            assert params["secid"] == "116.00700"
            return response(
                {
                    "data": {
                        "code": "00700",
                        "market": 116,
                        "klines": ["2026-01-02,5,6,7,4,100,300,1,2,3,4"],
                    }
                }
            )
        return response(
            {
                "result": {
                    "pages": 1,
                    "data": [{"TRADE_DATE": str(DAY), "LPR1Y": 3.0, "LPR5Y": 3.5}],
                }
            }
        )

    pools = list(feeds.eastmoney(call, "六类池", "SH", [], DAY, DAY, {}))
    assert len({r["pool"] for r in pools}) == 6
    rates = list(feeds.eastmoney(call, "利率曲线", "SH", [], DAY, DAY, {}))
    assert rates[0]["yield_rate"] == "0.03"
    assert (
        next(feeds.eastmoney(call, "日线", "HK", ["HK.00700"], DAY, DAY, {}))["adjust"]
        == "none"
    )


def test_upgrade_keeps_settings(cfg):
    """回退至上一个版本再升级，不覆盖旧任务和频率。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "004")
    with cfg.db() as db:
        db.execute("UPDATE schedule_task SET name='原任务' WHERE code='daily_sync'")
        db.execute("""UPDATE schedule_task SET enabled=true,schedule_config=schedule_config ||
        '{"scope":{"years":4,"symbols":["HK.00700"]},"requests_per_minute":30}'::jsonb WHERE code='daily_sync'""")
        db.execute(
            """INSERT INTO job(request_key,payload,kind,schedule_code) VALUES('old','[]','daily','daily_sync')"""
        )
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert db.execute("SELECT count(*) n FROM schedule_task").fetchone()["n"] == 13
        prices = db.execute(
            "SELECT schedule_config FROM schedule_task WHERE code='prices'"
        ).fetchone()["schedule_config"]
        assert prices["collection"] == {
            "markets": ["HK"],
            "symbols": ["HK.00700"],
            "datasets": ["日线"],
            "years": 4,
            "source": "tencent",
        }
        assert prices["requests_per_minute"] == 30
        assert db.execute("SELECT schedule_code,state FROM job").fetchone() == {
            "schedule_code": "prices",
            "state": "cancelled",
        }
        assert (
            db.execute(
                "SELECT name FROM retired_schedule WHERE code='daily_sync'"
            ).fetchone()["name"]
            == "原任务"
        )
        assert (
            db.execute(
                "SELECT count(*) n FROM schedule_task WHERE kind='collection' AND NOT enabled"
            ).fetchone()["n"]
            == 13
        )


def test_all_dictionary_keys(cfg, browser, tmp_path):
    """所有 105 项用最小 CSV 经过计划、队列、落库和授权查询。"""
    import csv

    cfg.inbox = str(tmp_path)
    groups = {}
    from guanlan.collection.engine import normalize

    for ds in OWNER:
        market = "HK" if SCHEMA[ds]["market"] == "港" else "SH"
        row = {"as_of": str(DAY), "adjust": "none"}
        for field, (_, unit, rule) in SCHEMA[ds]["fields"].items():
            if rule not in ("必填", "键必填"):
                continue
            row[field] = {
                "日期": str(DAY),
                "带时区时间": datetime.now(UTC).isoformat(),
                "文本": "sample",
            }.get(unit, "1")
        if "security_id" in row:
            row["security_id"] = "HK.00700" if market == "HK" else SYMBOL
        if "exchange" in row:
            row["exchange"] = market
        if ds == "分钟":
            row.update(open=1, close=1, low=1, high=1)
        assert normalize(ds, market, row)[1] == str(DAY)
        groups.setdefault((OWNER[ds], market), []).append(ds)
        with (tmp_path / f"{ds}-{market}.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)
    for (code, market), datasets in groups.items():
        path = f"schedules/{code}"
        plan = {
            "source": "csv",
            "datasets": datasets,
            "markets": [market],
            "symbols": [],
            "years": 1,
        }
        assert browser.patch(path, json={"collection": plan}).is_success
        assert browser.post(
            path + "/run", headers={"Idempotency-Key": market}
        ).is_success
        assert jobs.run_one(cfg)
        latest = browser.get(path + "/logs").json()[0]
        assert latest["state"] == "succeeded", latest["result"]
        for ds in datasets:
            assert browser.get("datasets/" + ds).json()["total"] == 1, ds


def test_hk_report_currency_and_raw_items():
    """验证港股报表保留报告币种、原科目，不提前假设披露时点。"""

    def call(url, params):
        if "SUMMARY" in params["reportName"]:
            data = [
                {
                    "REPORT_LIST": [
                        {
                            "REPORT_DATE": str(DAY),
                            "CURRENCY": "CNY",
                            "ACCOUNT_STANDARD": "HKFRS",
                        }
                    ]
                }
            ]
        else:
            data = [
                {
                    "REPORT_DATE": str(DAY),
                    "SECURITY_CODE": "00700",
                    "STD_ITEM_CODE": "R1",
                    "STD_ITEM_NAME": "收入",
                    "AMOUNT": 200,
                }
            ]
        return response({"result": {"data": data}})

    rows = list(feeds.eastmoney(call, "财报原项", "HK", ["HK.00700"], DAY, DAY, {}))
    assert (
        len(rows) == 3
        and rows[0]["currency"] == "CNY"
        and "published_at" not in rows[0]
    )
    assert rows[0]["item_code"] == "R1" and rows[0]["raw_value"] == 200
    income = next(feeds.eastmoney(call, "利润表", "HK", ["HK.00700"], DAY, DAY, {}))
    assert income["revenue"] == "200" and income["raw_items"][0]["item_code"] == "R1"


@pytest.mark.parametrize("configured", [False, True])
def test_merge_from_server_package(cfg, configured):
    """从 002 清单版本升级，混合窗口不扩大，已配置的新计划优先。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "002")
    with cfg.db() as db:
        db.execute("""INSERT INTO pool(name,mode,symbols)
            VALUES('A','deep','["SH.600519"]'),('B','light','["HK.00700"]')""")
        db.execute("UPDATE owner_account SET daily_sync=true")
        db.execute(
            "INSERT INTO job(request_key,payload,kind,state) VALUES('prior','[]','preview','succeeded')"
        )
    if configured:
        command.upgrade(config, "005")
        with cfg.db() as db:
            db.execute("""UPDATE schedule_task SET schedule_config=schedule_config ||
              '{"collection":{"source":"csv","markets":["SH"],"symbols":[],"years":1,"datasets":["分钟"]},"requests_per_minute":12}'::jsonb
              WHERE code='prices'""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        row = db.execute(
            "SELECT enabled,schedule_config FROM schedule_task WHERE code='prices'"
        ).fetchone()
        plan = row["schedule_config"]["collection"]
        assert not row["enabled"]
        if configured:
            assert plan["source"] == "csv" and plan["datasets"] == ["分钟"]
        else:
            assert plan["years"] == 3 and sorted(plan["symbols"]) == [
                "HK.00700",
                "SH.600519",
            ]
        assert db.execute("SELECT state,schedule_code FROM job").fetchone() == {
            "state": "succeeded",
            "schedule_code": "prices",
        }


def test_daily_priority_and_retries(monkeypatch):
    """已发布的东财优先，网络错误有限重试，限流和权限拒绝不重放。"""
    from guanlan.collection import engine
    from guanlan.collection.catalog import Selection, candidates

    assert candidates("auto", "日线", "SH")[0] == "eastmoney"
    assert candidates("auto", "日线", "HK") == ["eastmoney", "tencent"]
    assert candidates("auto", "日线", "BJ") == ["tencent"]
    assert candidates("tencent", "日线", "SH") == ["tencent"]
    for invalid in ({"retries": 4}, {"retry_delay": 0}):
        with pytest.raises(ValueError):
            Selection(source="auto", datasets=["日线"], years=1, **invalid)

    events = []
    replies = iter([None, 503, 200, 429, 403, 401])

    def respond(self, method, url, **kwargs):
        status = next(replies)
        if status is None:
            raise httpx.ConnectTimeout("timeout")
        return httpx.Response(status)

    monkeypatch.setattr(httpx.Client, "request", respond)
    monkeypatch.setattr(engine.time, "sleep", events.append)
    with engine.CollectionClient(
        {"retries": 2, "retry_delay": 5}, lambda: events.append("gate"), lambda: events.append("heartbeat")
    ) as client:
        assert [client.get("https://example.test").status_code for _ in range(4)] == [
            200, 429, 403, 401
        ]
    assert events == [5, "gate", 5, "heartbeat", 5, "gate"]


@pytest.mark.skipif(
    os.getenv("GUANLAN_LIVE_E2E") != "1", reason="需要显式启用公开行情联网测试"
)
@pytest.mark.parametrize("code,ds", [("realtime", "行情快照"), ("reference", "交易状态")])
def test_live_quotes(cfg, browser, code, ds):
    """使用公开样本逐市场验证真实采集、重复入库和展示，不读取个人股票。"""
    symbols = ["SH.600519", "SZ.000001", "BJ.920001"]
    if ds == "行情快照":
        symbols.append("HK.00700")
    markets = [s[:2] for s in symbols]
    plan = {
        "source": "tencent", "datasets": [ds], "symbols": symbols, "markets": markets,
        "years": 1, "retries": 1, "retry_delay": 2,
    }
    url = "schedules/" + code
    assert browser.patch(url, json={"collection": plan}).json()["collection"]["retries"] == 1
    for attempt in range(2):
        assert browser.post(url + "/run", headers={"Idempotency-Key": str(attempt)}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(url + "/logs").json()[0]
        assert log["state"] == "succeeded", log["result"]
        data = browser.get("datasets/" + ds).json()
        assert data["total"] == len(symbols)
        assert {r["body"]["security_id"] for r in data["rows"]} == set(symbols)


def test_rich_daily_storage(cfg, browser, monkeypatch):
    """模拟东财行情响应，验证自动择源、扩展字段和重复采集。"""
    plan = {
        "source": "auto", "datasets": ["日线"], "symbols": [SYMBOL], "markets": ["SH"],
        "years": 1, "retries": 0, "retry_delay": 1,
    }
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    day = str(DAY - timedelta(days=2))

    def respond(self, method, url, **kwargs):
        assert "push2his.eastmoney.com" in url
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "data": {"code": "600519", "market": 1,
                     "klines": [f"{day},5,6,7,4,100,56000,1,2,3,4"]}
        })

    from guanlan.collection.engine import CollectionClient

    monkeypatch.setattr(CollectionClient, "request", respond)
    for i in range(2):
        assert browser.post("schedules/prices/run", headers={"Idempotency-Key": str(i)}).is_success
        assert jobs.run_one(cfg)
        data = browser.get("datasets/日线").json()
        assert data["total"] == 1, browser.get("schedules/prices/logs").json()
        row = data["rows"][0]
        assert row["provider"] == "eastmoney"
        assert float(row["body"]["amount"]) == 56000
        assert float(row["body"]["turnover"]) == 0.04
        assert float(row["body"]["volume"]) == 10000


def test_daily_network_fallback(cfg, browser, monkeypatch):
    """主源重试耗尽后改用腾讯，主源失败留在明细，任务整体成功。"""
    from guanlan.collection import catalog
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", False)
    plan = {
        "source": "auto", "datasets": ["日线"], "symbols": [SYMBOL], "markets": ["SH"],
        "years": 1, "retries": 1, "retry_delay": 1,
    }
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    assert browser.post("schedules/prices/run", headers={"Idempotency-Key": "fallback"}).is_success
    before = browser.get("datasets/日线/coverage").json()["source_status"]
    assert before and all(row["latest"] is None for row in before)
    calls = []

    def unavailable(self, method, url, **kwargs):
        calls.append(url)
        raise httpx.ConnectError("offline")

    def backup(client, symbol, start, end):
        return RawDaily(symbol, "贵州茅台", "CNY", [[str(end), "100", "105", "108", "99"]])

    with monkeypatch.context() as patch:
        patch.setattr(httpx.Client, "request", unavailable)
        patch.setattr(tencent, "primary", backup)
        assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    item = log["result"][0]
    assert log["state"] == "succeeded", item
    assert len(calls) == 2 and item["retries"] == 1
    assert item["attempts"][0] == {"provider": "eastmoney", "error": "network_error"}
    assert item["attempts"][1]["provider"] == "tencent"
    from guanlan.market.pacing import cooldown

    with cfg.db() as db:
        cooldown(db, "eastmoney", 90)
        cooldown(db, "tencent", -1)
    report = browser.get("datasets/日线/coverage").json()
    status = {row["provider"]: row for row in report["source_status"]}
    assert status["eastmoney"]["latest"]["error"] == "network_error"
    assert status["eastmoney"]["retry_at"] and status["eastmoney"]["failures"] == 1
    assert status["tencent"]["attempts"] == 1 and status["tencent"]["retry_at"] is None
    assert status["tencent"]["latest"]["error"] is None
    assert report["failures"] == [
        {"provider": "eastmoney", "count": 1}
    ]


def test_public_and_stock_scopes():
    """公共任务忽略历史个股范围，混合任务只向个股数据传入代码。"""
    from guanlan.collection.catalog import Selection, resolve_targets, supported

    plan = Selection(
        source="auto", datasets=["龙虎榜", "席位", "资金分档"],
        symbols=[SYMBOL], markets=["SH"], years=1,
    ).model_dump()
    assert supported(plan)
    assert resolve_targets(plan, []) == [
        ("龙虎榜", "BJ", []), ("龙虎榜", "SH", []), ("龙虎榜", "SZ", []),
        ("席位", "BJ", []), ("席位", "SH", []), ("席位", "SZ", []),
        ("资金分档", "SH", [SYMBOL]),
    ]
    assert resolve_targets(dict(plan, markets=[], symbols=[]), []) == resolve_targets(plan, [])[:-1]
    local = dict(plan, source="csv", datasets=["龙虎榜"])
    assert resolve_targets(local, []) == [("龙虎榜", "SH", [SYMBOL])]


def test_market_event_paging():
    """第十一页仍应读取。区分明确无记录、缺页与无法识别的空响应。"""
    from guanlan.collection import events

    def call(url, params):
        number = params["pageNumber"]
        return response({"result": {"pages": 11, "count": 11, "data": [{
            "SECURITY_CODE": "000001", "END_DATE": str(DAY), "START_DATE": "2020-01-01",
            "HOLDER_NAME": str(number), "CHANGE_NUM": 1.25, "HOLD_RATIO": 5,
        }]}})

    rows = list(events.collect(call, "股东增减持", ["SZ"], DAY, DAY, "SZ.000001"))
    assert len(rows) == 11 and rows[-1]["holder"] == "11"
    assert rows[0]["shares"] == "12500.00" and rows[0]["ratio_after"] == "0.05"
    for payload in ({"result": None}, {"result": {"pages": 2, "data": []}}):
        with pytest.raises(ValueError, match="incomplete"):
            list(events.collect(lambda *a, data=payload, **kw: response(data), "回购", ["SH"], DAY, DAY, SYMBOL))
    assert not list(events.collect(
        lambda *a, **kw: response({"result": None, "code": 9201}), "回购", ["SH"], DAY, DAY, SYMBOL
    ))


def test_public_event_resume(cfg, browser, monkeypatch):
    """空自选执行全市场回补，失败段回滚，恢复后浏览全市场或筛选单股。"""
    from guanlan.collection import engine

    plan = {
        "source": "eastmoney", "datasets": ["龙虎榜"], "years": 1,
        "markets": ["SH"], "symbols": [SYMBOL],
    }
    url = "schedules/flows"
    assert browser.patch(url, json={"collection": plan}).is_success
    monkeypatch.setattr(engine, "start_date", lambda end, years: end - timedelta(days=35))
    monkeypatch.setattr(engine, "gate", lambda *a: None)
    calls = []

    def fetch(self, method, url, **kwargs):
        params = kwargs["params"]
        assert SYMBOL[3:] not in params["filter"]
        calls.append(params["filter"])
        req = httpx.Request(method, url)
        day = params["filter"].split("'")[3]
        payload = {"result": {"pages": 1, "data": [
            {
                "SECURITY_CODE": code, "TRADE_DATE": day, "EXPLANATION": "涨幅偏离",
                "CLOSE_PRICE": 10, "CHANGE_RATE": 5, "TURNOVERRATE": 2,
                "BILLBOARD_BUY_AMT": 10, "BILLBOARD_SELL_AMT": 2,
                "BILLBOARD_NET_AMT": 8, "ACCUM_AMOUNT": 100,
            }
            for code in ("600000", "000001", "920001")
        ]}}
        if len(calls) == 2:
            payload["result"]["pages"] = 2
        if len(calls) == 3:
            payload = {"result": None}
        return httpx.Response(200, request=req, json=payload)

    monkeypatch.setattr(engine.CollectionClient, "request", fetch)
    for i, state in enumerate(["partial", "succeeded", "succeeded"]):
        assert browser.post(url + "/run", headers={"Idempotency-Key": str(i)}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(url + "/logs").json()[0]
        assert log["state"] == state, log
        if i == 0:
            assert log["result"][0]["error"] == "incomplete"
            assert browser.get("datasets/龙虎榜").json()["total"] == 3
            assert len(calls) == 3
            with cfg.db() as db:
                cursors = db.execute("SELECT * FROM sync_cursor WHERE dataset='龙虎榜'").fetchall()
                assert len(cursors) == 3
                assert all(not c["symbol"] and c["earliest_date"] == c["latest_date"] - timedelta(days=30)
                           for c in cursors)
    # 重试只补未提交的窗口，第三次执行不再出站。
    assert len(calls) == 4 and calls[3] == calls[1]
    data = browser.get("datasets/龙虎榜").json()
    assert data["total"] == 6 and {r["market"] for r in data["rows"]} == {"SH", "SZ", "BJ"}
    assert browser.get("datasets/龙虎榜?symbol=SZ.000001").json()["total"] == 2


@pytest.mark.parametrize("ds", ["股份解禁", "大宗交易"])
def test_stock_event_resume(cfg, browser, monkeypatch, ds):
    """个股事件按自选过滤请求、响应和水位，分页中断后继续补采。"""
    from guanlan.collection import engine

    plan = {
        "source": "eastmoney", "datasets": [ds], "years": 1,
    }
    url = f"schedules/{OWNER[ds]}"
    assert browser.patch(url, json={"collection": plan}).is_success
    monkeypatch.setattr(engine, "start_date", lambda end, years: end - timedelta(days=35))
    monkeypatch.setattr(engine, "gate", lambda *a: None)
    assert not browser.post(url + "/run", headers={"Idempotency-Key": "empty"}).is_success
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL, "HK.00700"]}).is_success
    calls = []

    def fetch(self, method, url, **kwargs):
        params = kwargs["params"]
        assert '(SECURITY_CODE="600519")' in params["filter"]
        if ds == "大宗交易":
            assert "(SECURITY_TYPE_WEB=1)" in params["filter"]
        calls.append(params["filter"])
        req = httpx.Request(method, url)
        day = params["filter"].split("'")[3]
        payload = {"result": {"pages": 1, "data": [
            {"SECURITY_CODE": code, "FREE_DATE": day, "CURRENT_FREE_SHARES": 1}
            if ds == "股份解禁" else
            {"SECURITY_CODE": code, "TRADE_DATE": day, "DEAL_PRICE": 10, "DEAL_VOLUME": 1, "DEAL_AMT": 10}
            for code in ("600519", "600000", "000001", "920001")
        ]}}
        if len(calls) == 2:
            payload["result"]["pages"] = 2
        if len(calls) == 3:
            payload = {"result": None}
        return httpx.Response(200, request=req, json=payload)

    monkeypatch.setattr(engine.CollectionClient, "request", fetch)
    for i, state in enumerate(["partial", "succeeded", "succeeded"]):
        assert browser.post(url + "/run", headers={"Idempotency-Key": str(i)}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(url + "/logs").json()[0]
        assert log["state"] == state, log
        if i == 0:
            assert log["result"][0]["error"] == "incomplete"
            assert browser.get(f"datasets/{ds}").json()["total"] == 1
            assert len(calls) == 3
            with cfg.db() as db:
                cursors = db.execute("SELECT * FROM sync_cursor WHERE dataset=%s", (ds,)).fetchall()
                assert len(cursors) == 1
                assert all(c["symbol"] == SYMBOL and c["earliest_date"] == c["latest_date"] - timedelta(days=30)
                           for c in cursors)
    # 重试只补未提交的窗口，第三次执行不再出站。
    assert len(calls) == 4 and calls[3] == calls[1]
    data = browser.get(f"datasets/{ds}").json()
    assert data["total"] == 2
    assert browser.get(f"datasets/{ds}?symbol=SH.600519").json()["total"] == 2


def test_market_summary_requires_complete_pages():
    """来源收缩每页容量时继续读取，缺页不输出部分市场统计。"""
    def call(url, params):
        page = params["pn"]
        return response({"data": {"total": 2, "diff": [
            {"f12": f"60000{page}", "f2": 10, "f3": 1, "f6": 100,
             "f124": int(datetime.combine(DAY, datetime.min.time(), UTC).timestamp())}
        ]}})

    args = ("市场汇总", "SH", [], DAY, DAY, {})
    summary = list(feeds.eastmoney(call, *args))
    assert summary[0]["total"] == 2 and summary[0]["amount"] == "200"
    with pytest.raises(ValueError, match="incomplete"):
        list(feeds.eastmoney(lambda url, params: call(url, {"pn": 1}), *args))


def test_fx_group_upgrade(cfg, browser):
    """已有实时任务移出汇率，保留自动择源的宏观任务及其窗口。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "010")
    with cfg.db() as db:
        db.execute("""UPDATE schedule_task SET schedule_config=schedule_config ||
            '{"collection":{"source":"auto","datasets":["行情快照","汇率"],"years":1}}'::jsonb
            WHERE code='realtime'""")
        db.execute("""UPDATE schedule_task SET schedule_config=schedule_config ||
            '{"collection":{"source":"auto","datasets":["宏观发布"],"years":3},
              "requests_per_minute":33}'::jsonb WHERE code='macro'""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        plans = {r["code"]: r["schedule_config"] for r in db.execute(
            "SELECT code,schedule_config FROM schedule_task"
        )}
    assert plans["realtime"]["collection"]["datasets"] == ["行情快照"]
    assert plans["macro"]["collection"]["datasets"] == ["宏观发布", "汇率"]
    assert plans["macro"]["collection"]["years"] == 3
    assert plans["macro"]["requests_per_minute"] == 33
    selection = {"collection": {"datasets": ["汇率"], "source": "auto", "years": 1}}
    assert browser.patch("schedules/realtime", json=selection).status_code == 422
    assert browser.patch("schedules/macro", json=selection).is_success


@pytest.mark.parametrize("ds,column", [
    ("大宗交易", "SECURITY_CODE"), ("回购", "DIM_SCODE"), ("股东增减持", "SECURITY_CODE"), ("股份解禁", "SECURITY_CODE"),
])
def test_event_stock_filter(ds, column):
    """个股事件在上游限定沪深京代码，空范围不得退化为市场请求。"""
    from guanlan.collection.catalog import PUBLIC, resolve_targets

    assert ds not in PUBLIC
    plan = {"source": "auto", "datasets": [ds]}
    assert not resolve_targets(plan, ["HK.00700"])
    assert resolve_targets(plan, [SYMBOL, "HK.00700"]) == [(ds, "SH", [SYMBOL])]
    filters = []

    def fetch(url, params):
        filters.append(params["filter"])
        return response({"result": None, "code": 9201})

    assert not list(feeds.eastmoney(fetch, ds, "SH", [], DAY, DAY, {}))
    assert not filters
    assert not list(feeds.eastmoney(fetch, ds, "SH", [SYMBOL], DAY, DAY, {}))
    assert len(filters) == 1 and f'({column}="600519")' in filters[0]


def test_adjust_factor_catalog_and_prices():
    """默认 SDK、前端可选来源、回退优先级和同日配对一致。"""
    from guanlan.collection import catalog, query

    assert catalog.HAS_BAOSTOCK
    choices = query.catalog()
    assert "日历" in choices["online_groups"]["reference"]
    assert "复权因子" in choices["online_groups"]["prices"]
    assert len(set().union(*choices["online_groups"].values())) == 95
    for market in ("SH", "SZ"):
        assert catalog.candidates("auto", "复权因子", market) == ["baostock", "eastmoney"]
        assert catalog.candidates("baostock", "复权因子", market) == ["baostock"]
        assert len([
            ds for ds in OWNER if ds not in catalog.PUBLIC and market in choices["options"][ds].get("auto", [])
        ]) == 37

    prices = {0: ["2024-01-02,10,10", "2024-01-03,10,11"], 2: ["2024-01-03,10,33", "2024-01-02,10,20"]}
    code = "000001"

    def call(url, params):
        assert params["secid"] == "0.000001"
        return response({"data": {"market": 0, "code": code, "klines": prices[params["fqt"]]}})

    def read():
        return list(feeds.eastmoney(
            call, "复权因子", "SZ", ["SZ.000001"], date(2024, 1, 2), date(2024, 1, 3), {}
        ))

    assert [row["factor"] for row in read()] == ["2", "3"]
    prices[2].pop()
    with pytest.raises(ValueError, match="incomplete"):
        read()
    prices[0][0] = "2024-01-02,10,0"
    with pytest.raises(ValueError, match="invalid_bar"):
        read()
    code = "000002"
    with pytest.raises(ValueError, match="identity"):
        read()


@pytest.mark.parametrize("failure", ["timeout", "invalid_factor_date"])
def test_adjust_factor_fallback(cfg, browser, monkeypatch, failure):
    """模拟 SDK 超时或子进程拒收异常日期，验证后备水位与正式因子隔离。"""
    import subprocess

    from guanlan.collection import engine

    plan = {"source": "auto", "datasets": ["复权因子"], "years": 1, "symbols": [SYMBOL]}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success

    def reject(*args):
        if failure == "timeout":
            raise TimeoutError
        raise subprocess.CalledProcessError(1, "bao_worker.py")

    def fetch(self, method, url, **kwargs):
        params = kwargs["params"]
        price = 20 if params["fqt"] == 2 else 10
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "data": {"code": "600519", "market": 1, "klines": [f"{DAY},10,{price}"]}
        })

    monkeypatch.setitem(feeds.ADAPTERS, "baostock", reject)
    monkeypatch.setattr(engine.CollectionClient, "request", fetch)
    monkeypatch.setattr(engine, "gate", lambda *a: None)
    assert browser.post("schedules/prices/run", headers={"Idempotency-Key": "factor"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["state"] == "succeeded", log
    assert [a["provider"] for a in log["result"][0]["attempts"]] == ["baostock", "eastmoney"]
    row = browser.get("datasets/复权因子").json()["rows"][0]
    assert row["body"]["method"] == "back_close_ratio" and float(row["body"]["factor"]) == 2
    with cfg.db() as db:
        assert not db.facts("daily_bar", "SELECT 1 FROM daily_bar").fetchone()
        assert db.execute("SELECT dataset FROM sync_cursor").fetchall() == [
            {"dataset": "复权因子:back_close_ratio"}
        ]


def test_baostock_adjustment_row():
    """验证正式后复权因子的字段、证券校验及正值约束。"""
    class Sample:
        error_code = "0"
        fields = ("code", "dividOperateDate", "backAdjustFactor")
        code = "sh.600519"
        factor = "1.3456"

        def query_adjust_factor(self, **kwargs):
            assert kwargs["code"] == "sh.600519"
            return self

        def next(self):
            return True

        def get_row_data(self):
            return [self.code, "2024-01-02", self.factor]

    sample = Sample()

    def read():
        return next(bao_worker.query(sample, "复权因子", "SH", SYMBOL, "2024-01-01", "2024-01-03"))

    row = read()
    assert row["method"] == "back" and row["factor"] == sample.factor
    sample.factor = "0"
    with pytest.raises(ValueError, match="invalid_factor"):
        read()
    sample.code = "sz.000001"
    with pytest.raises(ValueError, match="identity"):
        read()


@pytest.mark.parametrize("market", ["SH", "SZ"])
@pytest.mark.parametrize(
    ("days", "error"),
    [
        ([(4, "0"), (3, "1")], None),
        ([], "incomplete_calendar"),
        ([(3, "1")], "incomplete_calendar"),
        ([(3, "1"), (3, "1")], "invalid_calendar"),
        ([(3, "1"), (5, "0")], "invalid_calendar"),
        ([(3, "1"), (4, "")], "invalid_calendar"),
        ([(3, "1"), (4, "2")], "invalid_calendar"),
        ([(3, "1"), (4, "0")], "source_rejected"),
    ],
)
def test_bao_calendar(market, days, error):
    """即使首条有效，也必须等所有页通过校验才能输出。"""
    class Sample:
        error_code = "0"
        fields = ("calendar_date", "is_trading_day")

        def query_trade_dates(self, start_date, end_date):
            assert (start_date, end_date) == ("2025-01-03", "2025-01-04")
            self.rows = iter(days)
            return self

        def next(self):
            self.row = next(self.rows, None)
            if self.row is None and error == "source_rejected":
                self.error_code = "1"
            return self.row is not None

        def get_row_data(self):
            day, flag = self.row
            return [f"2025-01-{day:02}", flag]

    rows = bao_worker.query(Sample(), "日历", market, "", "2025-01-03", "2025-01-04")
    if error:
        with pytest.raises(ValueError, match=error):
            next(rows)
    else:
        assert list(rows) == [
            {"exchange": market, "calendar_date": "2025-01-03", "is_open": True},
            {"exchange": market, "calendar_date": "2025-01-04", "is_open": False},
        ]


@pytest.mark.parametrize("market", ["SH", "SZ"])
@pytest.mark.parametrize(
    "second",
    ["2024-01-01", "2024-01-03", "2023-12-31", "2024-01-04", "2024-02-30", ""],
)
def test_bao_factor_dates(market, second):
    """乱序、稀疏的两端事件有效，第二行异常时子进程无法生成完整结果。"""
    symbol = "SH.600519" if market == "SH" else "SZ.000001"

    class Sample:
        error_code = "0"
        fields = ("code", "dividOperateDate", "backAdjustFactor")

        def query_adjust_factor(self, code, start_date, end_date):
            assert code == symbol.lower()
            assert (start_date, end_date) == ("2024-01-01", "2024-01-03")
            self.rows = iter([("2024-01-03", "2"), (second, "1")])
            return self

        def next(self):
            self.row = next(self.rows, None)
            return self.row is not None

        def get_row_data(self):
            return [symbol.lower(), *self.row]

    rows = bao_worker.query(Sample(), "复权因子", market, symbol, "2024-01-01", "2024-01-03")
    if second == "2024-01-01":
        assert [(r["trade_date"], r["factor"]) for r in rows] == [
            ("2024-01-03", "2"), ("2024-01-01", "1")
        ]
    else:
        with pytest.raises(ValueError):
            list(rows)


@pytest.mark.parametrize("flag", ["0", "1", "", "2"])
def test_bao_status_flag(flag):
    """停牌、交易和无法判断三种情况不能混用。"""
    class Sample:
        error_code = "0"
        fields = ("code", "date", "tradestatus", "isST")

        def query_history_k_data_plus(self, code, fields, **kwargs):
            assert code == SYMBOL.lower() and "tradestatus" in fields
            return self

        def next(self):
            return True

        def get_row_data(self):
            return [SYMBOL.lower(), "2025-01-03", flag, "0"]

    rows = bao_worker.query(Sample(), "交易状态", "SH", SYMBOL, "2025-01-01", "2025-01-03")
    if flag in ("0", "1"):
        assert next(rows)["suspended"] is (flag == "0")
    else:
        with pytest.raises(ValueError, match="invalid_status"):
            next(rows)


def test_history_status_recovery(cfg, browser, monkeypatch, tmp_path):
    """同市场两股独立推进，腾讯回退后恢复历史窗口，已覆盖的股票不再重查。"""
    from guanlan.collection import catalog
    from guanlan.market.windows import start_date

    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", True)
    assert catalog.candidates("auto", "交易状态", "BJ") == ["tencent"]
    assert catalog.candidates("auto", "交易状态", "SZ") == ["baostock", "tencent"]
    assert catalog.candidates("tencent", "交易状态", "SH") == ["tencent"]
    other = "SH.600000"
    calls = {SYMBOL: [], other: []}

    def history(call, ds, market, symbols, start, end, cache):
        symbol, = symbols
        calls[symbol].append((start, end))
        if (symbol == other and len(calls[symbol]) == 1) or end < calls[symbol][0][1]:
            return []
        return [{"security_id": symbol, "trade_date": str(end), "suspended": True, "risk_tag": "1"}]

    def snapshot(call, ds, market, symbols, start, end, cache):
        assert symbols == [other] and start == end - timedelta(days=7)
        # 盘前执行时快照查询上界为今天，报价日期应与本用例的历史收盘日一致。
        quote_day = calls[other][0][1]
        assert start <= quote_day <= end
        return [{"security_id": other, "trade_date": str(quote_day), "suspended": False,
                 "limit_up": "11", "limit_down": "9", "source_status": "T"}]

    monkeypatch.setitem(feeds.ADAPTERS, "baostock", history)
    monkeypatch.setitem(feeds.ADAPTERS, "tencent", snapshot)
    url = "schedules/reference"
    plan = {"source": "auto", "datasets": ["交易状态"], "symbols": [SYMBOL, other], "years": 1}
    assert browser.patch(url, json={"collection": plan}).is_success
    for attempt in range(2):
        assert browser.post(url + "/run", headers={"Idempotency-Key": str(attempt)}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(url + "/logs").json()[0]
        assert log["state"] == "succeeded", log
        with cfg.db() as db:
            recorded = db.execute(
                "SELECT symbol FROM sync_cursor WHERE dataset='交易状态:baostock'"
            ).fetchall()
        assert {row["symbol"] for row in recorded} == ({SYMBOL} if not attempt else set(calls))
    end = calls[SYMBOL][0][1]
    full = (start_date(end, 1), end)
    assert calls[SYMBOL] == [full]
    assert calls[other] == [full, full]
    rows = browser.get("datasets/交易状态").json()["rows"]
    assert len(rows) == 2 and all(row["body"]["suspended"] for row in rows)

    for row in rows:
        assert row["body"]["risk_tag"] == "1"
        assert all(row["body"].get(k) is None for k in ("limit_up", "limit_down", "source_status"))

    # 扩大回溯年限，只请求缺少的前段。空响应不能改变原历史起点。
    plan["years"] = 2
    assert browser.patch(url, json={"collection": plan}).is_success
    assert browser.post(url + "/run", headers={"Idempotency-Key": "expand"}).is_success
    assert jobs.run_one(cfg)
    expanded = browser.get(url + "/logs").json()[0]
    assert expanded["state"] == "failed"
    assert all(item["error"] == "no_data" for item in expanded["result"])
    for windows in calls.values():
        assert windows[-1] == (start_date(end, 2), full[0] - timedelta(days=1))
    assert len(calls[SYMBOL]) == 2 and len(calls[other]) == 3
    with cfg.db() as db:
        dates = db.execute(
            "SELECT earliest_date FROM sync_cursor WHERE dataset='交易状态:baostock'"
        ).fetchall()
    assert {row["earliest_date"] for row in dates} == {full[0]}

    # 固定腾讯后，同日记录不能把此前的风险标志当成腾讯字段。
    plan.update(source="tencent", symbols=[other])
    assert browser.patch(url, json={"collection": plan}).is_success
    assert browser.post(url + "/run", headers={"Idempotency-Key": "fixed"}).is_success
    assert jobs.run_one(cfg)
    row, = browser.get("datasets/交易状态").json()["rows"]
    assert row["provider"] == "tencent" and row["body"]["source_status"] == "T"
    assert row["body"].get("risk_tag") is None

    cfg.inbox = str(tmp_path)
    (tmp_path / "交易状态-SH.csv").write_text(
        "security_id,trade_date,suspended,risk_tag\n"
        f"{other},{end},0,1\n"
    )
    plan.update(source="csv", markets=["SH"])
    assert browser.patch(url, json={"collection": plan}).is_success
    assert browser.post(url + "/run", headers={"Idempotency-Key": "patch"}).is_success
    assert jobs.run_one(cfg)
    row, = browser.get("datasets/交易状态").json()["rows"]
    assert row["provider"] == "csv" and row["body"]["risk_tag"] == "1"
    assert row["body"]["source_status"] == "T"


def test_interrupted_master_no_write(cfg, browser, monkeypatch):
    """模拟 SDK 子进程报告缺页，验证前页不能入库或推进市场水位。"""
    from unittest.mock import MagicMock

    from guanlan.collection import engine

    # 开启心跳时证券名录通过 Popen 读取。模拟子进程，避免测试访问真实来源。
    process = MagicMock()
    child = process.return_value.__enter__.return_value
    child.returncode = 43
    child.communicate.return_value = ("[]", "")
    monkeypatch.setattr(feeds.subprocess, "Popen", process)
    monkeypatch.setattr(engine, "gate", lambda *a: None)
    url = "schedules/reference"
    plan = {"source": "baostock", "datasets": ["证券"], "years": 1}
    assert browser.patch(url, json={"collection": plan}).is_success
    assert browser.post(url + "/run", headers={"Idempotency-Key": "master"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get(url + "/logs").json()[0]
    assert log["state"] == "failed"
    assert [item["error"] for item in log["result"]] == ["incomplete", "incomplete"]
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM security_master").fetchone()
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


@pytest.mark.parametrize("source", ["eastmoney", "tencent"])
def test_coverage_repair(cfg, browser, tmp_path, monkeypatch, source):
    """日历区分休市、停牌和未知日期，单日补采不扩展常规水位。"""
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    cfg.inbox = str(tmp_path)
    day = DAY - timedelta(days=7)
    days = [str(day + timedelta(days=i)) for i in range(5)]
    plan = {"source": "csv", "markets": ["SH"], "years": 1, "datasets": ["日历"]}
    assert browser.patch("schedules/reference", json={"collection": plan}).is_success
    (tmp_path / "日历-SH.csv").write_text(
        "exchange,calendar_date,is_open\n" +
        "".join(f"SH,{d},{int(i != 1)}\n" for i, d in enumerate(days[:4]))
    )
    job = browser.post("schedules/reference/run", headers={"Idempotency-Key": "calendar"}).json()
    assert jobs.run_one(cfg)
    assert browser.get("datasets/日历/coverage").json()["rows"][0]["records"] == 4
    with cfg.db() as db:
        db.merge(
            "security_status",
            [
                {
                    "market": "SH",
                    "symbol": SYMBOL,
                    "business_date": days[2],
                    "provider": "csv",
                    "identity_key": "test",
                    "job_id": job["id"],
                    "security_id": SYMBOL,
                    "trade_date": days[2],
                    "suspended": True,
                }
            ],
        )
    plan = {"source": source, "datasets": ["日线"], "years": 1, "symbols": [SYMBOL]}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    url = f"datasets/日线/coverage?symbol={SYMBOL}&lower={days[0]}&upper={days[4]}"
    report = browser.get(url).json()
    assert report["rows"][0]["records"] == 0
    assert report["gaps"]["missing"] == [days[3], days[0]]
    assert report["gaps"]["unknown"] == 1
    assert browser.get(url.replace(SYMBOL, "SH.600000")).json()["gaps"] is None

    def submit(d, symbol=SYMBOL, key="once"):
        return browser.post(f"market/{symbol}/repair/{d}/run", headers={"Idempotency-Key": key})

    for d in (days[1], days[2], days[4]):
        assert submit(d).status_code == 409
    assert submit(days[0], "SH.600000").status_code == 409
    task = submit(days[0])
    assert task.status_code == 202 and submit(days[0]).json() == task.json()
    calls = []

    def fetch(call, ds, market, symbols, start, end, cache):
        calls.append((symbols, start, end))
        return [{"security_id": SYMBOL, "trade_date": str(start), "adjust": "none",
                 "open": "5", "close": "6", "high": "7", "low": "4"}]

    def backup(client, symbol, start, end):
        calls.append(([symbol], start, end))
        return RawDaily(symbol, "样本", "CNY", [[str(start), "5", "6", "7", "4"]])

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    monkeypatch.setattr(tencent, "primary", backup)
    assert jobs.run_one(cfg)
    assert calls == [([SYMBOL], day, day)]
    after = browser.get(url).json()
    assert after["gaps"]["missing"] == [days[3]]
    assert after["rows"][0]["first"] == days[0]
    assert submit(days[0], key="again").status_code == 409
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM sync_cursor WHERE dataset='日线'").fetchone()
        assert db.execute("SELECT to_regclass('daily_source') AS old").fetchone()["old"] is None
    assert submit(days[3]).is_success
    # 入队后补入的退市信息应阻止已失效的请求。
    with cfg.db() as db:
        db.execute(
            """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,
               job_id,security_id,valid_from,list_date,delist_date)
               VALUES ('SH',%s,%s,'csv','master',%s,%s,%s,%s,%s)""",
            (SYMBOL, DAY, job["id"], SYMBOL, DAY, days[0], days[2]),
        )
    assert browser.get(url).json()["gaps"]["missing"] == []
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["result"][0]["skipped"] == "gap_unavailable"
    with cfg.db() as db:
        db.execute("DELETE FROM security_master WHERE identity_key='master'")
    assert submit(days[3], key="changed").is_success
    plan["symbols"] = ["SH.600000"]
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    assert jobs.run_one(cfg)
    assert len(calls) == 1


def test_gap_watchlist_revoked(cfg, browser, tmp_path, monkeypatch):
    """空自选不泄露范围，日历未知不臆测，退池后重加入不恢复排队授权。"""
    cfg.inbox = str(tmp_path)
    plan = {"source": "eastmoney", "datasets": ["日线"], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    day = DAY - timedelta(days=8)
    url = f"datasets/日线/coverage?symbol={SYMBOL}&lower={day}&upper={day}"
    assert browser.get(url).json()["gaps"] is None
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    gaps = browser.get(url).json()["gaps"]
    assert gaps["unknown"] == 1 and gaps["missing"] == []
    (tmp_path / "日历-SH.csv").write_text(f"exchange,calendar_date,is_open\nSH,{day},1\n")
    calendar = {"source": "csv", "markets": ["SH"], "years": 1, "datasets": ["日历"]}
    assert browser.patch("schedules/reference", json={"collection": calendar}).is_success
    assert browser.post("schedules/reference/run", headers={"Idempotency-Key": "dates"}).is_success
    assert jobs.run_one(cfg)
    assert browser.post(
        f"market/{SYMBOL}/repair/{day}/run", headers={"Idempotency-Key": "repair"}
    ).is_success
    assert browser.delete(f"watchlist/items/{SYMBOL}").is_success
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", lambda *a: pytest.fail("unexpected request"))
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["result"][0]["error"] == "scope_changed"


def test_effective_directory(cfg, browser, tmp_path):
    """按业务日恢复曾用名、重新挂牌和分组权重，不能把一次观测延展成历史。"""
    cfg.inbox = str(tmp_path)
    days = [str(DAY - timedelta(days=20 - i)) for i in range(10)]
    plan = {"source": "csv", "markets": ["SH"], "years": 1, "datasets": ["证券", "历史成分", "日历"]}
    assert browser.patch("schedules/reference", json={"collection": plan}).is_success
    (tmp_path / "证券-SH.csv").write_text(
        "security_id,name,valid_from,valid_to,list_date,delist_date,observation_only\n"
        f"{SYMBOL},曾用名,{days[0]},,{days[0]},{days[3]},\n"
        f"{SYMBOL},更名后,{days[2]},{days[4]},{days[0]},{days[3]},\n"
        f"{SYMBOL},另一发行人,{days[6]},,{days[6]},,\n"
        f"SH.600000,仅观测,{days[2]},,,,true\n"
    )
    (tmp_path / "历史成分-SH.csv").write_text(
        "security_id,group_id,valid_from,valid_to,weight\n"
        f"{SYMBOL},A,{days[0]},,0.1\n"
        f"{SYMBOL},A,{days[1]},{days[3]},0.2\n"
        f"{SYMBOL},B,{days[1]},,0.3\n"
    )
    (tmp_path / "日历-SH.csv").write_text(
        "exchange,calendar_date,is_open\n" + "".join(f"SH,{day},1\n" for day in days)
    )
    assert browser.post("schedules/reference/run", headers={"Idempotency-Key": "history"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/reference/logs").json()[0]
    assert log["state"] == "succeeded", log

    def snapshot(i, ds="证券"):
        data = browser.get(f"datasets/{ds}?effective_on={days[i]}").json()
        return [row["body"] for row in data["rows"]]

    assert [r["name"] for r in snapshot(1)] == ["曾用名"]
    assert {r["name"] for r in snapshot(2)} == {"更名后", "仅观测"}
    assert [r["name"] for r in snapshot(3)] == ["更名后"]
    assert not snapshot(4)
    assert [r["name"] for r in snapshot(6)] == ["另一发行人"]
    assert {r["group_id"]: float(r["weight"]) for r in snapshot(1, "历史成分")} == {"A": 0.2, "B": 0.3}
    assert [r["group_id"] for r in snapshot(3, "历史成分")] == ["B"]
    assert browser.get(f"datasets/证券?lower={days[0]}&effective_on={days[1]}").status_code == 422
    assert browser.get(f"datasets/日线?effective_on={days[0]}").status_code == 422
    prices = {"source": "auto", "datasets": ["日线"], "years": 1, "symbols": [SYMBOL]}
    assert browser.patch("schedules/prices", json={"collection": prices}).is_success
    report = browser.get(f"datasets/日线/coverage?symbol={SYMBOL}&lower={days[0]}&upper={days[-1]}").json()
    assert report["gaps"]["missing"] == (days[:4] + days[6:])[::-1]
    assert report["gaps"]["unknown"] == 0


@pytest.mark.parametrize("dataset", ["证券", "历史成分"])
def test_invalid_validity(dataset):
    from guanlan.collection.engine import normalize

    row = {"security_id": SYMBOL, "group_id": "A", "valid_from": str(DAY), "valid_to": str(DAY)}
    with pytest.raises(ValueError, match="invalid_period"):
        normalize(dataset, "SH", row)


def test_local_exchange_sessions():
    """固定规则核对半日、节假日、正常午休与不能推断的市场。"""
    from guanlan.collection.calendars import exchange_days

    def read(market):
        return list(exchange_days(None, "日历", market, [], date(2025, 12, 24), date(2025, 12, 29), {}))

    hk = read("HK")
    assert len(hk) == 6 and hk[0]["half_day"] and hk[0]["sessions"] == [["09:30", "12:00"]]
    assert all(not row["is_open"] and row["sessions"] == [] for row in hk[1:-1])
    assert hk[-1]["prev_trade_date"] == "2025-12-24"
    assert hk[-1]["sessions"] == [["09:30", "12:00"], ["13:00", "16:00"]]
    assert hk[-1]["timezone"] == "Asia/Hong_Kong"
    sh = read("SH")
    assert sh[1]["is_open"] and sh[1]["sessions"] == [["09:30", "11:30"], ["13:00", "15:00"]]
    with pytest.raises(ValueError, match="unsupported_source"):
        read("BJ")
    with pytest.raises(ValueError, match="calendar_out_of_range"):
        list(exchange_days(None, "日历", "SH", [], date(2099, 1, 1), date(2099, 1, 2), {}))


def test_local_calendar_recovery(cfg, browser, monkeypatch):
    """使用真实日历库与隔离数据库，不请求外部接口。"""
    from guanlan.collection import calendars, engine
    from guanlan.market.windows import ZONE

    # 测试已知交易日的缺口恢复。越界保护由 test_local_exchange_sessions 单独验证。
    enqueue = engine.enqueue

    def enqueue_sample(*args, **kwargs):
        kwargs["now"] = datetime(2026, 1, 8, 19, tzinfo=ZONE)
        return enqueue(*args, **kwargs)

    monkeypatch.setattr(engine, "enqueue", enqueue_sample)
    plan = {"source": "exchange_calendars", "datasets": ["日历"], "years": 1}
    assert browser.patch("schedules/reference", json={"collection": plan}).is_success
    calls = []

    def fetch(call, ds, market, symbols, start, end, cache):
        calls.append((market, start, end))
        return calendars.exchange_days(None, ds, market, symbols, start, end, cache)

    monkeypatch.setitem(feeds.ADAPTERS, "exchange_calendars", fetch)

    def run(key):
        assert browser.post("schedules/reference/run", headers={"Idempotency-Key": key}).is_success
        assert jobs.run_one(cfg)
        log = browser.get("schedules/reference/logs").json()[0]
        assert log["state"] == "succeeded", (calls, log["result"])

    run("first")
    assert {m for m, _, _ in calls} == {"SH", "HK"}
    target = calls[0][1] + timedelta(days=15)
    calls.clear()
    run("repeat")
    assert not calls
    with cfg.db() as db:
        db.execute("DELETE FROM trade_calendar WHERE market='HK' AND calendar_date=%s", (target,))
        db.execute("UPDATE trade_calendar SET provider='csv' WHERE market='SH' AND calendar_date=%s", (target,))
    run("repair")
    assert set(calls) == {("SH", target, target), ("HK", target, target)}
    calls.clear()
    run("done")
    assert not calls


def test_bao_dividend_units():
    """验证年度协议、每股字段、空值、范围与重复事件约束。"""
    from guanlan.collection.catalog import candidates

    class Sample:
        error_code = "0"
        fields = ("code", "dividOperateDate", "dividRegistDate", "dividPayDate",
                  "dividCashPsBeforeTax", "dividStocksPs", "dividReserveToStockPs", "dividCashStock")

        def query_dividend_data(self, code, year, yearType):
            assert (code, year, yearType) == ("sz.000001", "2025", "operate")
            return self

        def next(self):
            return bool(self.rows)

        def get_row_data(self):
            return self.rows.pop(0)

    def read(*rows):
        sample = Sample()
        sample.rows = list(rows)
        return list(bao_worker.query(sample, "公司行动", "SZ", "SZ.000001", "2025-01-01", "2025-06-30"))

    assert candidates("auto", "公司行动", "HK") == ["eastmoney"]
    assert candidates("auto", "公司行动", "SH") == ["baostock"]
    assert candidates("auto", "公司行动", "BJ") == []
    row = ["sz.000001", "2025-06-30", "2025-06-27", "2025-06-30", "0.515", "", "0.1", "10转1派5.15元"]
    event, = read(row, [row[0], "2025-07-01", *row[2:]])
    assert event["cash_per_share"] == "0.515" and event["transfer_ratio"] == "0.1"
    assert "bonus_ratio" not in event and event["plan"] == row[-1]
    assert read() == []
    with pytest.raises(ValueError, match="identity"):
        read(["sh.600519", *row[1:]])
    with pytest.raises(ValueError, match="incomplete"):
        read(row, row)
    for value in ("NaN", "-1", "Infinity"):
        with pytest.raises(ValueError, match="invalid_dividend"):
            read([*row[:4], value, *row[5:]])


def test_bao_dividend_years(cfg, browser, monkeypatch):
    """跨年中断整股拒收，成功空年和其他证券独立推进。"""
    from guanlan.collection.tables import table_name

    symbols = [SYMBOL, "SH.600000", "SH.600001"]
    plan = {"source": "baostock", "datasets": ["公司行动"], "years": 1, "symbols": symbols}
    assert browser.patch("schedules/events", json={"collection": plan}).is_success
    calls = {symbol: [] for symbol in symbols}

    def fetch(call, ds, market, members, start, end, cache):
        symbol, = members
        calls[symbol].append((start, end))
        if symbol == symbols[1]:
            return []
        if symbol == symbols[2] and len(calls[symbol]) == 2:
            raise ValueError("incomplete")
        return [{"security_id": symbol, "event_id": str(end), "ex_date": str(end),
                 "record_date": str(end - timedelta(days=1)), "cash_per_share": "0.515"}]

    monkeypatch.setitem(feeds.ADAPTERS, "baostock", fetch)
    assert browser.post("schedules/events/run", headers={"Idempotency-Key": "dividend"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/events/logs").json()[0]
    assert log["state"] == "partial", log
    for ranges in calls.values():
        assert len(ranges) == 2
        assert all(lo.year == hi.year for lo, hi in ranges)
        assert ranges[0][1] + timedelta(days=1) == ranges[1][0]
    with cfg.db() as db:
        cursors = db.execute("SELECT symbol FROM sync_cursor WHERE dataset='公司行动'").fetchall()
        assert {r["symbol"] for r in cursors} == set(symbols[:2])
        actual = db.execute(f'SELECT symbol,business_date,ex_date FROM "{table_name("公司行动")}"').fetchall()
        assert len(actual) == 2 and all(
            r["symbol"] == SYMBOL and r["business_date"] == r["ex_date"] for r in actual
        )


def test_member_snapshot_guard():
    """指定指数按名单条数、证券唯一性与来源更新日约束验收。"""
    class Sample:
        error_code = "0"
        fields = ("code", "code_name", "updateDate", "industryClassification", "industry")

        def query_hs300_stocks(self, date):
            assert date == "2025-02-05"
            return self

        query_stock_industry = query_hs300_stocks

        def next(self):
            return bool(self.rows)

        def get_row_data(self):
            return self.rows.pop()

    def read(group, *rows):
        sample = Sample()
        sample.rows = list(rows)
        return list(bao_worker.query(sample, "历史成分", "", group, "2025-02-05", "2025-02-05"))

    row = ["sz.000001", "样本", "2025-01-03", "标准 A", "银行"]
    with pytest.raises(ValueError, match="incomplete"):
        read("SH.000300", row)
    with pytest.raises(ValueError, match="incomplete"):
        read("industry", row, row)
    with pytest.raises(ValueError, match="incomplete"):
        read("industry", [*row[:2], "2025-02-06", *row[3:]])
    with pytest.raises(ValueError, match="identity"):
        read("industry", ["hk.00700", *row[1:]])
    groups = read("industry", row, [*row[:3], "标准 B", "银行"])
    assert len({r["group_id"] for r in groups}) == 2
    assert all(r["valid_to"] == "2025-02-06" and r["source_updated"] == row[2] for r in groups)


def test_member_snapshot_job(cfg, browser, monkeypatch):
    """无自选、范围限制、逐次授权、跨市场原子性与单日查询。"""
    import subprocess

    from guanlan.collection import engine

    day = DAY - timedelta(days=15)
    path = f"members/{day}/run"
    headers = {"Idempotency-Key": "members"}
    assert browser.post(path, headers=headers).status_code == 409
    plan = {"source": "auto", "datasets": ["历史成分", "日历"], "years": 1}
    assert browser.patch("schedules/reference", json={"collection": plan}).is_success
    assert browser.post(f"members/{day - timedelta(days=400)}/run", headers=headers).status_code == 409
    assert browser.post(f"members/{DAY + timedelta(days=2)}/run", headers=headers).status_code == 409
    calls = []
    gates = []
    fail = False

    def fetch(args, **kwargs):
        ds, _market, group, start, end = json.loads(kwargs["input"])
        assert ds == "历史成分" and start == end == str(day)
        calls.append(group)
        if fail and group == "industry":
            return subprocess.CompletedProcess(args, 43)
        rows = [{"security_id": s, "group_id": "baostock:" + group, "valid_from": start,
                 "valid_to": str(day + timedelta(days=1)), "source_updated": start}
                for s in [SYMBOL, "SZ.000001"]]
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(rows))

    monkeypatch.setattr(feeds.subprocess, "run", fetch)
    monkeypatch.setattr(engine, "gate", lambda *args: gates.append(args[-1]))
    first = browser.post(path, headers=headers)
    assert first.status_code == 202 and browser.post(path, headers=headers).json() == first.json()
    assert jobs.run_one(cfg)
    log = browser.get("schedules/reference/logs").json()[0]
    assert log["state"] == "succeeded", log
    assert calls == list(bao_worker.MEMBERS) and gates == ["baostock"] * 4
    url = "datasets/历史成分?effective_on="
    assert browser.get(url + str(day)).json()["total"] == 8
    assert browser.get(url + str(day + timedelta(days=1))).json()["total"] == 0
    fail = True
    assert browser.post(path, headers={"Idempotency-Key": "interrupted"}).is_success
    assert jobs.run_one(cfg)
    assert browser.get("schedules/reference/logs").json()[0]["state"] == "failed"
    assert browser.get(url + str(day)).json()["total"] == 8


def test_breadth_partial_amount_and_stale_quotes():
    """跨日旧报价和缺字段计入未知，不能伪造停牌或完整成交额。"""
    stamp = int(datetime.combine(DAY, datetime.min.time(), UTC).timestamp())
    rows = [
        {"f12": "00700", "f124": stamp, "f2": 12, "f3": 0, "f6": "100.50"},
        {"f12": "00001", "f124": stamp, "f2": "-", "f3": "-", "f6": "-"},
        {"f12": "00002", "f124": stamp - 86400, "f2": 5, "f3": 2, "f6": 999},
    ]

    def read():
        def call(url, params):
            assert "f124" in params["fields"]
            return response({"data": {"total": len(rows), "diff": rows}})
        return next(feeds.eastmoney(call, "市场汇总", "HK", [], DAY, DAY, {}))

    result = read()
    assert result["total"] == 3 and result["flat"] == 1 and result["unknown"] == 2
    assert not result.get("suspended") and result["amount"] is None
    assert result["known_amount"] == "100.50" and result["amount_count"] == 1
    rows[0]["f12"] = "600519"
    with pytest.raises(ValueError, match="identity"):
        read()
    rows.pop(0)
    with pytest.raises(ValueError, match="no_data"):
        read()


@pytest.mark.parametrize("fault", ["identity", "duplicate", "empty", "invalid_bar"])
def test_index_rejects_invalid_series(fault):
    """后一个基准失败时不能把已收到的部分基准当成完整市场。"""
    from guanlan.collection.engine import normalize

    def call(url, params):
        market, code = params["secid"].split(".")
        lines = [f"{DAY},4,5,6,3,100,200"]
        if code == "399006":
            if fault == "identity":
                market = "1"
            elif fault == "duplicate":
                lines *= 2
            elif fault == "empty":
                lines.clear()
            else:
                lines = [f"{DAY},4,8,6,3,100,200"]
        return response({"data": {"code": code, "market": market, "klines": lines}})

    expected = {"empty": "incomplete", "duplicate": "invalid_bar"}.get(fault, fault)
    with pytest.raises(ValueError, match=expected):
        for row in feeds.eastmoney(call, "指数", "SZ", [], DAY, DAY, {}):
            normalize("指数", "SZ", row)


def test_index_close_cutoff(cfg, browser, monkeypatch):
    """公开指数也遵守冻结的收盘截止日，不随执行时间改变。"""
    plan = {"source": "eastmoney", "datasets": ["指数"], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    result = browser.post("schedules/prices/run", headers={"Idempotency-Key": "indices"}).json()
    cutoff_day = DAY - timedelta(days=2)
    with cfg.db() as db:
        db.execute("UPDATE job SET payload=jsonb_set(payload,'{daily_end}',to_jsonb(%s::text)) WHERE id=%s",
                   (str(cutoff_day), result["id"]))
    calls = []

    def index(call, ds, market, symbols, start, end, cache):
        calls.append((market, end))
        return [{"index_id": market, "trade_date": str(end), "close": 5}]

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", index)
    assert jobs.run_one(cfg)
    assert set(calls) == {(m, cutoff_day) for m in ("SH", "SZ", "HK")}
    assert browser.get("datasets/指数").json()["total"] == 3


def test_limit_pool_date_guard():
    """逐池确认响应日、总数、唯一性和当日时间，缓存不能跨查询日。"""
    cache = {}
    calls = []
    entry = {"c": "600519", "p": 12300, "fbt": 93100, "lbt": 141530,
             "ylbc": 2, "zttj": {"days": 3, "ct": 2}}

    def fetch(url, params):
        assert params["ut"] == "7eea3edcaed734bea9cbfc24409ed989"
        calls.append(params["date"])
        return response({"rc": 0, "data": {"qdate": params["date"], "tc": 1, "pool": [entry]}})

    rows = list(feeds.pools(fetch, "SH", DAY, cache))
    assert rows[0]["first_seal"].endswith("09:31:00+08:00")
    assert rows[0]["last_seal"].endswith("14:15:30+08:00")
    assert rows[0]["limit_stats"] == "3/2" and rows[1]["prev_streak"] == 2
    assert not list(feeds.pools(fetch, "SZ", DAY, cache))
    assert len(calls) == 6
    list(feeds.pools(fetch, "SH", DAY - timedelta(days=1), cache))
    assert len(calls) == 12
    for change in ({"qdate": "20000101"}, {"tc": 2}, {"tc": 2, "pool": [entry, entry]}):
        data = {"qdate": DAY.strftime("%Y%m%d"), "tc": 1, "pool": [entry], **change}
        with pytest.raises(ValueError, match="incomplete"):
            list(feeds.pools(lambda *a, data=data, **kw: response({"rc": 0, "data": data}), "", DAY, {}))


def test_pool_job_atomic(cfg, browser, monkeypatch):
    """验证按日回采不启动其他任务，错日不清旧榜，成功重采移除落榜证券。"""
    from guanlan.collection import engine

    day = DAY - timedelta(days=10)
    plan = {"source": "auto", "datasets": ["六类池", "大宗交易"], "years": 1}
    assert browser.patch("schedules/flows", json={"collection": plan}).is_success
    calls = []
    phase = "first"

    def fetch(self, method, url, **kwargs):
        assert "push2ex" in url
        requested = kwargs["params"]["date"]
        assert requested == day.strftime("%Y%m%d")
        calls.append(url)
        entries = [{"c": "600519", "p": 13500}]
        if phase == "first":
            entries.append({"c": "920001", "p": 10100})
        if phase == "bad" and "getTopicDTPool" in url:
            requested = "20000101"
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "rc": 0, "data": {"qdate": requested, "tc": len(entries), "pool": entries}
        })

    monkeypatch.setattr(engine.CollectionClient, "request", fetch)
    monkeypatch.setattr(engine, "gate", lambda *a: None)
    for phase, expected, state in [("first", 12, "succeeded"), ("bad", 12, "failed"), ("correct", 6, "succeeded")]:
        calls.clear()
        req = browser.post(f"limit-pools/{day}/run", headers={"Idempotency-Key": phase})
        assert req.status_code == 202 and jobs.run_one(cfg)
        log = browser.get("schedules/flows/logs").json()[0]
        assert log["state"] == state, log
        assert len(calls) == 6
        assert browser.get("datasets/六类池").json()["total"] == expected
        report = browser.get(f"sentiment/{day}?market=SH").json()
        assert report["boards"]["pools"]["涨停"][0]["security_id"] == "SH.600519"
        assert report["boards"]["seal_ratio"] is None
        assert browser.get(f"sentiment/{day}?market=HK").json()["boards"] is None
        assert browser.get(f"sentiment/{day}?market=SZ").json()["boards"]["pools"]["涨停"] == []
        assert browser.get(f"sentiment/{day}?market=US").status_code == 422
        assert len(calls) == 6
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


@pytest.mark.parametrize("source,closing", [("eastmoney", "6"), ("eastmoney", "7"), ("auto", "7")])
def test_duplicate_daily_window(cfg, browser, monkeypatch, source, closing):
    """窗口内重复使整批失效，自动模式只保留备用来源的行情。"""
    from guanlan.collection import catalog
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", False)
    plan = {"source": source, "datasets": ["日线"], "symbols": [SYMBOL], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success

    def duplicate(call, ds, market, symbols, start, end, cache):
        for day, close in [(start, "5"), (end, "6"), (end, closing)]:
            yield {"security_id": SYMBOL, "trade_date": str(day), "adjust": "none",
                   "open": "5", "close": close, "high": "7", "low": "4"}

    def backup(client, symbol, start, end):
        return RawDaily(symbol, "样本", "CNY", [[str(end), "10", "11", "12", "9"]])

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", duplicate)
    monkeypatch.setattr(tencent, "primary", backup)
    assert browser.post("schedules/prices/run", headers={"Idempotency-Key": "dup"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["result"][0]["attempts"][0] == {"provider": "eastmoney", "error": "invalid_bar"}
    with cfg.db() as db:
        rows = db.facts("daily_bar", "SELECT provider FROM daily_bar").fetchall()
        if source == "auto":
            assert log["state"] == "succeeded"
            assert rows == [{"provider": "tencent"}]
        else:
            assert log["state"] == "failed"
            assert not rows
            assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


@pytest.mark.parametrize("field", ["raw_volume", "volume", "amount", "turnover", "amplitude"])
def test_daily_nonnegative_fields(field):
    """可选量额缺失不补零，负涨跌字段不影响非负检查。"""
    from guanlan.collection.engine import normalize

    bar = {"security_id": SYMBOL, "trade_date": str(DAY), "adjust": "none",
           "open": "6", "close": "5", "high": "7", "low": "4",
           "change": "-1", "change_pct": "-0.16"}
    for value in ("0", "1.25", "--"):
        body = normalize("日线", "SH", {**bar, field: value})[3]
        assert body.get(field) == (None if value == "--" else value)
    with pytest.raises(ValueError, match="invalid_bar"):
        normalize("日线", "SH", {**bar, field: "-0.001"})


@pytest.mark.parametrize("source", ["eastmoney", "csv"])
def test_negative_daily_batch(cfg, browser, monkeypatch, tmp_path, source):
    """同批第二行异常，第一行也不能提交或推进日线水位。"""
    cfg.inbox = str(tmp_path)
    plan = {"source": source, "datasets": ["日线"], "symbols": [SYMBOL],
            "markets": ["SH"], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    rows = [{"security_id": SYMBOL, "trade_date": str(DAY - timedelta(days=i)),
             "adjust": "none", "open": "5", "close": "6", "high": "7", "low": "4",
             "amount": amount} for i, amount in [(3, "100"), (2, "-1")]]
    if source == "csv":
        import csv

        with (tmp_path / "日线-SH.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    else:
        monkeypatch.setitem(feeds.ADAPTERS, source, lambda *_: rows)
    assert browser.post("schedules/prices/run", headers={"Idempotency-Key": "negative"}).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["state"] == "failed"
    assert log["result"][0]["error"] == "invalid_bar"
    with cfg.db() as db:
        assert not db.facts("daily_bar", "SELECT 1 FROM daily_bar").fetchone()
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


@pytest.mark.parametrize("source", ["eastmoney", "tencent"])
def test_daily_metadata_revision(cfg, browser, monkeypatch, source):
    """价格未变时，重采仍可逐项纠正历史口径。"""
    from guanlan.market.contracts import RawDaily
    from guanlan.market.providers import tencent

    day = DAY - timedelta(days=2)
    plan = {"source": source, "datasets": ["日线"], "symbols": [SYMBOL], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success

    def fetch(*args):
        return [{"security_id": SYMBOL, "trade_date": str(day), "as_of": str(DAY),
                 "adjust": "none", "open": "5", "high": "7", "low": "4", "close": "6",
                 "raw_volume": "10", "volume_unit": "lot_100", "volume": "1000"}]

    def backup(client, symbol, start, end):
        return RawDaily(symbol, "样本", "CNY", [[str(day), "5", "6", "7", "4", "10"]])

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    monkeypatch.setattr(tencent, "primary", backup)
    for i, change in enumerate((None, "currency='HKD'", "adjust='qfq'", "volume_unit='share'")):
        if change:
            with cfg.db() as db:
                revise(db, "UPDATE daily_bar SET " + change)
        assert browser.post("schedules/prices/run", headers={"Idempotency-Key": str(i)}).is_success
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            rows = db.facts(
                "daily_bar", "SELECT day,currency,adjust,volume_unit FROM daily_bar"
            ).fetchall()
            assert rows == [{"day": day, "currency": "CNY", "adjust": "none", "volume_unit": "lot_100"}]


def test_daily_group_replacement(cfg, browser):
    """部分重采替换整组，缺值和孤立标签不会抹去已知数据。"""
    from guanlan.collection.engine import store_daily
    from guanlan.market.contracts import Page
    from guanlan.market.repository import save

    plan = {"source": "eastmoney", "datasets": ["日线"], "symbols": [SYMBOL], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    task = browser.post("schedules/prices/run", headers={"Idempotency-Key": "group"}).json()
    day = str(DAY - timedelta(days=2))
    prices = {"open": "5", "high": "7", "low": "4", "close": "6"}
    with cfg.db() as db:
        def write(**fields):
            rows = [{"s": SYMBOL, "d": day, "b": {**prices, **fields}}]
            return store_daily(db, task, "SH", "csv", rows)

        def check(raw, unit, shares, rate, basis):
            row = db.facts(
                "daily_bar",
                "SELECT raw_volume,volume_unit,volume,turnover,turnover_basis FROM daily_bar",
            ).fetchone()
            assert tuple(row.values()) == (raw, unit, shares, rate, basis)

        assert write(volume_unit="share", turnover_basis="total") == 1
        check(None, None, None, None, None)
        assert write(raw_volume=10, volume_unit="lot_100", volume=1000,
                     turnover=1, turnover_basis="total") == 1
        assert write(volume_unit="share", turnover_basis="float") == 0
        check(10, "lot_100", 1000, 1, "total")
        assert write(turnover=1, turnover_basis="float") == 1
        check(10, "lot_100", 1000, 1, "float")
        assert write(volume=0, turnover=0) == 1
        check(None, None, 0, 0, None)
        assert write(raw_volume=12) == 1
        check(12, None, None, 0, None)
        row = {"day": day, "opening": "5", "closing": "6", "high": "7", "low": "4",
               "volume": "1200", "raw_volume": "12", "volume_unit": "lot_100"}
        page = Page("样本", [row], datetime.now(UTC), "tencent", "CNY")
        assert save(db, task["id"], SYMBOL, None, page) == 1
        assert save(db, task["id"], SYMBOL, None, page) == 0
        check(12, "lot_100", 1200, 0, None)
        assert write(volume=1200) == 1
        check(None, None, 1200, 0, None)


def test_daily_cursor_isolation(cfg, browser, monkeypatch):
    """固定来源逐股重试，空历史段与有效尾段使用独立的水位判断。"""
    other = "SH.600000"
    plan = {"source": "eastmoney", "datasets": ["日线"], "years": 1,
            "symbols": [SYMBOL, other]}
    calls = []
    phase = 0

    def fetch(call, ds, market, symbols, start, end, cache):
        symbol, = symbols
        calls.append((symbol, start, end))
        if symbol == other and phase == 0:
            return []
        # 模拟来源忽略截止日，历史段只给出已有边界行。
        day = first if phase == 1 and end < first else end
        return [{"security_id": symbol, "trade_date": str(day), "adjust": "none",
                 "open": "5", "close": "6", "high": "7", "low": "4"}]

    def run():
        calls.clear()
        assert browser.patch("schedules/prices", json={"collection": plan}).is_success
        assert browser.post("schedules/prices/run", headers={"Idempotency-Key": f"cursor-{phase}"}).is_success
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            rows = db.execute(
                "SELECT symbol, earliest_date FROM sync_cursor WHERE dataset='日线'"
            ).fetchall()
        log = browser.get("schedules/prices/logs").json()[0]
        return log, {row["symbol"]: row["earliest_date"] for row in rows}

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    log, dates = run()
    assert log["state"] == "partial"
    assert {item["symbol"]: item.get("error") for item in log["result"]} == {
        SYMBOL: None, other: "no_data"
    }
    assert set(dates) == {SYMBOL}
    first = dates[SYMBOL]
    phase = 1
    plan["years"] = 2
    log, dates = run()
    # 已覆盖的尾段不再请求，缺失段没有有效记录时必须如实标记失败。
    assert log["state"] == "partial"
    assert dates[SYMBOL] == first and dates[other] < first
    history = (SYMBOL, dates[other], first - timedelta(days=1))
    assert history in calls
    phase = 2
    log, dates = run()
    assert history in calls and log["state"] == "succeeded"
    assert dates[SYMBOL] == dates[other] == history[1]


def test_calendar_coverage_ranges(cfg, browser, tmp_path):
    """已知休市计入覆盖，未知标记与相邻空白合并，零记录市场保留。"""
    cfg.inbox = str(tmp_path)
    plan = {"source": "csv", "markets": ["SH", "HK"], "years": 1, "datasets": ["日历"]}
    assert browser.patch("schedules/reference", json={"collection": plan}).is_success
    days = [str(DAY - timedelta(days=i)) for i in range(9, 1, -1)]
    (tmp_path / "日历-SH.csv").write_text(
        "exchange,calendar_date,is_open\n"
        f"SH,{days[1]},1\nSH,{days[2]},0\nSH,{days[3]},\nSH,{days[5]},1\n"
    )
    assert browser.post("schedules/reference/run", headers={"Idempotency-Key": "cal"}).is_success
    assert jobs.run_one(cfg)
    url = f"datasets/日历/coverage?lower={days[0]}&upper={days[-1]}"
    report = browser.get(url).json()
    assert report["total"] == 2
    hk, sh = report["rows"]
    assert hk["market"] == "HK" and hk["records"] == 0
    assert hk["unknown_days"] == 8 and hk["missing_ranges"] == [[days[0], days[-1]]]
    assert sh["market"] == "SH" and sh["records"] == 4
    assert (sh["open_days"], sh["closed_days"], sh["unknown_days"]) == (2, 1, 5)
    assert sh["missing_ranges"] == [[days[0], days[0]], [days[3], days[4]], [days[6], days[7]]]
    assert browser.get(url + "&symbol=SH.600519").json()["rows"] == []
    narrowed = browser.get(f"datasets/日历/coverage?lower={days[1]}&upper={days[2]}").json()
    assert narrowed["rows"][1]["missing_ranges"] == []


def test_grouped_indicators(cfg, browser, monkeypatch):
    """日线在指标之前执行，评分和指标同步可见，筹码复用本地输入。"""
    from guanlan.market.windows import ZONE

    def fetch(call, ds, market, symbols, start, end, cache):
        assert ds == "日线" and symbols == [SYMBOL]
        for i in range(40):
            yield {
                "security_id": SYMBOL,
                "trade_date": str(end - timedelta(days=39 - i)),
                "adjust": "none",
                "open": 10 + i,
                "low": 9 + i,
                "high": 11 + i,
                "close": 10 + i,
                "volume": 100,
                "turnover": "0.1",
            }

    def run(group, datasets):
        path = "schedules/" + group
        plan = {"source": "eastmoney", "datasets": datasets, "years": 1}
        assert browser.patch(path, json={"collection": plan}).is_success
        assert browser.post(
            path + "/run", headers={"Idempotency-Key": datasets[0].encode().hex()}
        ).is_success
        assert jobs.run_one(cfg)
        last = browser.get(path + "/logs").json()[0]
        assert last["state"] == "succeeded", last

    today = datetime.now(ZONE)
    rows = [
        {
            "f12": code,
            "f14": "板块",
            "f3": change,
            "f128": "甲",
            "f136": 9,
            "f124": int(today.timestamp()),
            "f104": 7,
            "f105": 4,
        }
        for code, change in [("BK1", 2), ("BK2", 5)]
    ]

    def request(self, method, url, **kwargs):
        assert kwargs["params"]["fs"] == "m:90+t:3+f:!50"
        return httpx.Response(
            200,
            json={"data": {"total": 2, "diff": rows}},
            request=httpx.Request(method, url),
        )

    from guanlan.collection.engine import CollectionClient

    monkeypatch.setattr(CollectionClient, "request", request)
    run("realtime", ["热门题材榜"])
    run("flows", ["题材龙头"])
    for dataset in ("热门题材榜", "题材龙头"):
        records = browser.get("datasets/" + dataset).json()["rows"]
        assert [r["body"]["theme_id"] for r in records] == ["BK2", "BK1"]
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", fetch)
    run("prices", ["技术指标", "日线"])
    assert browser.get("datasets/技术指标").json()["total"] == 36
    with cfg.db() as db:
        assert db.facts("technical_score", "SELECT count(*) n FROM technical_score")[0]["n"] == 40
    run("flows", ["筹码分布"])
    with cfg.db() as db:
        for table in ("theme_rank", "theme_leader"):
            assert (
                db.execute(
                    f"SELECT theme_id FROM {table} WHERE heat_rank=1"
                ).fetchone()["theme_id"]
                == "BK2"
            )
        latest = db.facts(
            "technical_daily",
            "SELECT * FROM technical_daily ORDER BY trade_date DESC LIMIT 1",
        ).fetchone()
        assert (
            latest["ma5"] == 47
            and latest["boll_mid"] == 39.5
            and latest["rsi14"] == 100
        )
        assert latest["macd"] is not None and latest["k"] > 50
        chip = db.facts(
            "chip_daily", "SELECT * FROM chip_daily ORDER BY trade_date DESC LIMIT 1"
        ).fetchone()
        assert chip["sample_days"] == 40 and 0 < chip["profit_ratio"] < 1
        assert chip["extra"]["algorithm"] == "cyq150-v1"
        assert chip["extra"]["concentration70"] <= float(chip["concentration"])
        assert not db.execute("SELECT 1 FROM research_revision").fetchone()


def test_auto_fallback_per_symbol(cfg, browser, monkeypatch):
    """主源只返回同市场第一只股票时，另一只股票必须单独回退。"""
    stocks = [SYMBOL, "SH.600000"]
    calls = []

    def primary(call, ds, market, symbols, start, end, cache):
        calls.append(("eastmoney", symbols))
        if SYMBOL in symbols:
            yield {"security_id": SYMBOL, "trade_date": str(end), "basis": "ttm", "pe": 20}

    def backup(call, ds, market, symbols, start, end, cache):
        calls.append(("baostock", symbols))
        for stock in symbols:
            yield {"security_id": stock, "trade_date": str(end), "basis": "ttm", "pe": 10}

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", primary)
    monkeypatch.setitem(feeds.ADAPTERS, "baostock", backup)
    plan = {"source": "auto", "markets": ["SH"], "symbols": stocks, "datasets": ["估值"], "years": 1}
    path = "schedules/reports"
    assert browser.patch(path, json={"collection": plan}).is_success
    assert browser.post(path + "/run", headers={"Idempotency-Key": "mixed"}).is_success
    assert jobs.run_one(cfg)
    rows = browser.get("datasets/估值").json()["rows"]
    assert {r["symbol"]: r["provider"] for r in rows} == {SYMBOL: "eastmoney", stocks[1]: "baostock"}
    assert [syms for provider, syms in calls if provider == "baostock"] == [[stocks[1]]]
    log = browser.get(path + "/logs").json()[0]
    assert log["state"] == "succeeded"
    assert next(r for r in log["result"] if r["symbol"] == stocks[1])["attempts"] == [
        {"provider": "eastmoney", "error": "no_data"}, {"provider": "baostock", "error": None}
    ]


def test_auto_routes_follow_execution(monkeypatch):
    """配置候选顺序跟随 SDK 可用性，单源及本地派生项不虚构备用入口。"""
    from guanlan.collection import catalog, query

    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", True)
    routes = query.catalog()["auto_routes"]
    assert routes["日线"]["SH"] == ["eastmoney", "baostock", "tencent", "sina"]
    assert routes["日线"]["BJ"] == ["tencent"]
    assert routes["行业日线"]["SH"] == ["akshare", "ths"]
    assert routes["技术指标"]["SH"] == ["local"]
    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", False)
    assert query.catalog()["auto_routes"]["日线"]["SH"] == ["eastmoney", "tencent", "sina"]


def test_auto_disabled_and_empty_backup(cfg, browser, monkeypatch):
    """固定来源不回退，停用主源后备用无数据不写水位。"""
    calls = []

    def empty(call, ds, market, symbols, start, end, cache):
        calls.append(symbols)
        return []

    monkeypatch.setitem(feeds.ADAPTERS, "eastmoney", empty)
    monkeypatch.setitem(feeds.ADAPTERS, "baostock", empty)
    path = "schedules/reports"
    for source in ("eastmoney", "auto"):
        if source == "auto":
            assert browser.put("research/options", json={"disabled": ["eastmoney"]}).is_success
        plan = {"source": source, "symbols": [SYMBOL], "datasets": ["估值"], "years": 1}
        assert browser.patch(path, json={"collection": plan}).is_success
        assert browser.post(path + "/run", headers={"Idempotency-Key": source}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(path + "/logs").json()[0]
        assert log["state"] == "failed"
        attempts = log["result"][0]["attempts"]
        if source == "auto":
            assert attempts == [
                {"provider": "eastmoney", "error": "source_disabled"},
                {"provider": "baostock", "error": "no_data"},
            ]
        else:
            assert attempts == [{"provider": "eastmoney", "error": "no_data"}]
    assert calls == [[SYMBOL], [SYMBOL]]
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM sync_cursor WHERE dataset='估值'").fetchone()


def test_watchlist_only_technicals(cfg, browser, monkeypatch):
    """仅勾选技术指标时，使用已有自选日线，无需等待全市场或外部请求。"""
    from fact_seed import bars
    from guanlan.market.windows import ZONE, cutoff

    def reject(*args, **kwargs):
        raise AssertionError("unexpected network request")

    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    end = cutoff(datetime.now(ZONE))
    with cfg.db() as db:
        job = db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','bars','{}','succeeded') RETURNING id"
        ).fetchone()
        bars(db, SYMBOL, end - timedelta(days=69), 70, volume=100, job_id=job["id"])
    plan = {"source": "auto", "datasets": ["技术指标"], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    monkeypatch.setattr("guanlan.collection.engine.CollectionClient.request", reject)
    assert browser.post(
        "schedules/prices/run", headers={"Idempotency-Key": "only-indicators"}
    ).is_success
    assert jobs.run_one(cfg)
    log = browser.get("schedules/prices/logs").json()[0]
    assert log["state"] == "succeeded"
    assert log["result"][0]["written"] == 66
    assert browser.get("datasets/技术指标").json()["total"] == 66
    with cfg.db() as db:
        assert db.facts(
            "technical_score", "SELECT total FROM technical_score WHERE day=?", (end,)
        ).fetchone()["total"] is not None


def test_stock_price_sync_technicals(cfg, browser, monkeypatch):
    """单股只同步计划中勾选的日线和指标，不带入未勾选的分钟线。"""
    from guanlan.collection.tet import Fetcher

    def fetch(window, *args):
        if window.dataset != "日线":
            return
        for i in range(40):
            yield {
                "security_id": SYMBOL, "trade_date": str(window.end - timedelta(days=39 - i)),
                "adjust": "none", "open": 10 + i, "low": 9 + i, "high": 11 + i,
                "close": 10 + i, "volume": 100,
            }

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    for group, datasets in (("prices", ["日线", "技术指标"]), ("realtime", ["分钟"])):
        assert browser.patch("schedules/" + group, json={"collection": {
            "source": "auto", "datasets": datasets, "years": 3,
        }}).is_success
    task = browser.post("watchlist/items/" + SYMBOL + "/collect", json={"groups": ["prices"]})
    assert task.status_code == 202
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        results = db.execute(
            "SELECT result FROM job WHERE id=%s", (task.json()["job_id"],)
        ).fetchone()["result"]
        assert [r["dataset"] for r in results] == ["日线", "技术指标"]
        technical = next(r for r in results if r["dataset"] == "技术指标")
        assert technical["written"] == 36
        assert db.facts(
            "technical_daily", "SELECT max(ma5::DOUBLE) AS ma FROM technical_daily"
        ).fetchone()["ma"] == 47


def test_single_incremental_and_force(cfg, browser, monkeypatch):
    """只补共享日线中间的漏日。低频同日跳过，强制刷新重读已覆盖记录。"""
    from fact_seed import bars
    from guanlan.collection.tet import Fetcher
    from guanlan.market.windows import ZONE, cutoff

    end = cutoff(datetime.now(ZONE))
    first, gap = end - timedelta(days=2), end - timedelta(days=1)
    calls = []

    def fetch(q, *args):
        calls.append((q.dataset, q.start, q.end))
        if q.dataset == "日线":
            for day in (first, gap, end):
                if q.start <= day <= q.end:
                    yield {"security_id": SYMBOL, "trade_date": str(day), "adjust": "none",
                           "open": 10, "low": 8, "high": 18, "close": 16, "volume": 100}
        elif q.dataset == "股本":
            yield {"security_id": SYMBOL, "effective_date": str(first),
                   "total_shares": 100, "tradable_shares": 80}
        elif q.dataset == "指标":
            yield {"security_id": SYMBOL, "report_period": str(first), "basis": "年报", "roe": 0.12}
        else:
            raise AssertionError(q)

    monkeypatch.setattr(Fetcher, "extract_data", staticmethod(fetch))
    assert browser.post("watchlist/items", json={"symbols": [SYMBOL]}).is_success
    for code, ds in (("prices", "日线"), ("reports", "指标"), ("reference", "股本")):
        assert browser.patch("schedules/" + code, json={"collection": {
            "source": "auto", "datasets": [ds], "years": 5,
        }}).is_success
    with cfg.db() as db:
        job = db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','seed','{}','succeeded') RETURNING id"
        ).fetchone()
        db.execute("INSERT INTO shared_security VALUES (%s)", (SYMBOL,))
        db.execute("INSERT INTO shared_dataset VALUES (%s,'日线')", (SYMBOL,))
        for day in (first, gap, end):
            db.execute("""INSERT INTO trade_calendar
                (market,business_date,calendar_date,provider,identity_key,job_id,is_open)
                VALUES ('SH',%s,%s,'csv',%s,%s,true)""", (day, day, str(day), job["id"]))
        for day in (first, end):
            bars(db, SYMBOL, day, 1, volume=100, job_id=job["id"])

    path = "watchlist/items/" + SYMBOL + "/collect"
    for step, force in enumerate((False, False, True)):
        calls.clear()
        request = {"groups": ["prices", "reports", "reference"], "force": force}
        resp = browser.post(path, json=request)
        assert resp.status_code == 202, resp.text
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            result = db.execute("SELECT state,result FROM job WHERE id=%s",
                                (resp.json()["job_id"],)).fetchone()
            assert result["state"] == "succeeded", result
            rows = db.facts("daily_bar", "SELECT day,closing FROM daily_bar ORDER BY day")
            assert [int(r["closing"]) for r in rows] == ([16]*3 if force else [12, 16, 12])
        if force:
            assert ("日线", first, end) in calls
            assert sorted(q[0] for q in calls) == ["指标", "日线", "股本"]
        elif step == 0:
            assert ("日线", gap, gap) in calls
            assert len(calls) == 3
        else:
            assert not calls


@pytest.mark.parametrize("provider", ["ifind", "tushare_pro"])
def test_licensed_daily(cfg, browser, monkeypatch, provider):
    """凭据加密、手动探测、计划取数和停用均走独立库与替身接口。"""
    from guanlan.collection.catalog import candidates

    assert provider not in candidates("auto", "日线", "SH")
    assert candidates(provider, "日线", "HK") == ([provider] if provider == "tushare_pro" else [])
    assert browser.post("research/probe/" + provider).json()["status"] == "credential_missing"
    day = str(DAY - timedelta(days=2))
    calls = []

    def respond(self, request, **kwargs):
        if request.url.host == "testserver":
            return original(self, request, **kwargs)
        calls.append(request.url.host)
        assert request.method == "POST"
        body = json.loads(request.content)
        if provider == "ifind":
            assert request.url.host == "quantapi.51ifind.com"
            if request.url.path.endswith("/get_access_token"):
                assert request.headers["refresh_token"] == "sample-secret"
                return httpx.Response(200, request=request, json={"data": {"access_token": "short-token"}})
            assert request.headers["access_token"] == "short-token"
            assert body["codes"] == "600519.SH" and body["functionpara"]["CPS"] == "1"
            data = {"errorcode": 0, "tables": [{"thscode": "600519.SH", "time": [day],
                    "table": {"open": [5], "high": [7], "low": [4], "close": [6],
                              "volume": [10000], "amount": [56000]}}]}
        else:
            assert request.url.host == "api.tushare.pro"
            assert body["token"] == "sample-secret" and body["params"]["ts_code"] == "600519.SH"
            data = {"code": 0, "data": {"fields": body["fields"].split(","),
                    "items": [["600519.SH", day.replace("-", ""), 5, 7, 4, 6, 100, 56]]}}
        return httpx.Response(200, request=request, json=data)

    original = httpx.Client.send
    monkeypatch.setattr(httpx.Client, "send", respond)
    secret = {"name": provider, "value": "sample-secret"}
    assert browser.post("credentials", json=secret).is_success
    assert not calls
    report = browser.get("research")
    assert report.json()["licensed"][provider]["configured"]
    assert "sample-secret" not in report.text
    with cfg.db() as db:
        assert b"sample-secret" not in bytes(db.execute("SELECT encrypted FROM provider_secret").fetchone()["encrypted"])
        db.execute("DELETE FROM collection_pace")
    assert browser.post("research/probe/" + provider).json()["status"] == "ok"
    assert len(calls) == (2 if provider == "ifind" else 1)
    plan = {"source": provider, "datasets": ["日线"], "symbols": [SYMBOL], "markets": ["SH"], "years": 1}
    assert browser.patch("schedules/prices", json={"collection": plan}).is_success
    assert browser.post("schedules/prices/run", headers={"Idempotency-Key": provider}).is_success
    assert jobs.run_one(cfg)
    rows = browser.get("datasets/日线").json()["rows"]
    assert rows, browser.get("schedules/prices/logs").json()
    assert rows[0]["provider"] == provider
    assert float(rows[0]["body"]["amount"]) == 56000
    assert float(rows[0]["body"]["volume"]) == 10000
    assert "sample-secret" not in browser.get("workspace").text
    assert browser.post("credentials", json={**secret, "value": "replacement"}).is_success
    assert not browser.get("research").json()["health"][provider].get("probe")
    assert browser.put("research/options", json={"disabled": [provider]}).is_success
    assert browser.post("research/probe/" + provider).status_code == 409


@pytest.mark.parametrize("provider", ["ifind", "tushare_pro"])
def test_licensed_errors(provider):
    """平台拒绝不得暴露响应正文；跨证券返回不能冒充当前股票。"""
    from guanlan.collection.licensed import daily

    cache = {"provider": provider, "token": "sample", "access": "sample"}
    for payload, error in [
        ({"code": -1, "errorcode": -1, "msg": "private"}, "source_rejected"),
        ({"code": 0, "errorcode": 0, "tables": [{"thscode": "000001.SZ"}],
          "data": {"fields": ["ts_code"], "items": [["000001.SZ"]]}}, "identity"),
    ]:
        with pytest.raises(ValueError, match=f"^{error}$"):
            list(daily(lambda *a, data=payload, **kw: response(data), "日线", "SH", [SYMBOL], DAY, DAY, cache))


def test_sentiment_summary(cfg, browser, tmp_path):
    """汇总仅在所属交易所和日期可见，切换后不能沿用上一份数据。"""
    cfg.inbox = str(tmp_path)
    plan = {"datasets": ["市场汇总"], "source": "csv", "years": 1, "markets": ["SH"]}
    url = "schedules/realtime"
    assert browser.patch(url, json={"collection": plan}).is_success
    (tmp_path / "市场汇总-SH.csv").write_text(
        f"universe_id,trade_date,total,up,flat,down,amount\nSH_ALL,{DAY},6,3,1,1,200\n"
    )
    assert browser.post(url + "/run", headers={"Idempotency-Key": "breadth"}).is_success
    assert jobs.run_one(cfg)
    result = browser.get(f"sentiment/{DAY}?market=SH").json()["breadth"]
    assert result and result["up_ratio"] == 0.6, browser.get(url + "/logs").json()
    assert browser.get(f"sentiment/{DAY}?market=SZ").json()["breadth"] is None
    yesterday = DAY - timedelta(days=1)
    assert browser.get(f"sentiment/{yesterday}?market=SH").json()["breadth"] is None


def test_sentiment_previous_session(cfg, browser, tmp_path):
    """逐日开市标记跨过休市，缺少中间日时不跨缺口。"""
    cfg.inbox = str(tmp_path)
    prior, closed = DAY - timedelta(days=2), DAY - timedelta(days=1)
    for group, dataset, content in [
        (
            "reference",
            "日历",
            f"exchange,calendar_date,is_open\nSH,{prior},1\nSH,{closed},0\nSH,{DAY},1\n",
        ),
        (
            "flows",
            "六类池",
            f"security_id,trade_date,pool,streak,change_pct\nSH.600001,{prior},涨停,2,0.1\nSH.600001,{DAY},涨停,3,0.1\n",
        ),
    ]:
        plan = {"datasets": [dataset], "source": "csv", "years": 1, "markets": ["SH"]}
        url = "schedules/" + group
        assert browser.patch(url, json={"collection": plan}).is_success
        (tmp_path / f"{dataset}-SH.csv").write_text(content)
        assert browser.post(url + "/run", headers={"Idempotency-Key": group}).is_success
        assert jobs.run_one(cfg)
    path = f"sentiment/{DAY}?market=SH"
    result = browser.get(path).json()["progress"]
    assert result["previous"] == str(prior), result
    assert result["groups"][0]["rate"] == 1
    assert (
        browser.get(f"sentiment/{closed}?market=SH").json()["progress"]["gap"]
        == "当日休市"
    )
    with cfg.db() as db:
        db.execute("DELETE FROM trade_calendar WHERE business_date=%s", (closed,))
    assert not browser.get(path).json()["progress"]["groups"]


def test_review_history(cfg, browser):
    """空库不隐式采集，重复冻结幂等，完整市场在证据不足时拒绝发布。"""
    spec = {"market": "SH", "day": str(DAY)}
    first = browser.post("reviews/generate", json=spec)
    assert first.is_success, first.text
    report = first.json()
    assert report["id"] and report["payload"]["gaps"]
    assert browser.post("reviews/generate", json=spec).json() == report
    assert browser.get("reviews/" + str(report["id"])).json() == report
    assert (
        browser.post("reviews/generate", json=dict(spec, mode="full")).json()["id"]
        is None
    )
    assert (
        browser.post("reviews/generate", json=dict(spec, mode="pool")).status_code
        == 422
    )
    other = browser.post(
        "reviews/generate", json=dict(spec, mode="pool", symbols=[SYMBOL])
    ).json()
    assert other["id"] != report["id"]
    assert other["payload"]["budget"]["missing"] == [SYMBOL]
    assert (
        browser.post("reviews/generate", json=dict(spec, market="HK")).json()[
            "payload"
        ]["seats"]
        == []
    )
    assert browser.post(
        "reviews/records", json={"kind": "watch", "label": "A"}
    ).is_success
    assert browser.get("reviews").json()["records"][0]["label"] == "A"
    assert browser.post("reviews/cases/55/reveal").status_code == 404
    with cfg.db() as db:
        assert not db.execute("SELECT 1 FROM job").fetchone()


def test_review_revisions(cfg, browser, tmp_path):
    """当日榜单迟到后能追溯原版；提醒、双侧净额与判断揭晓各自幂等。"""
    cfg.inbox = str(tmp_path)
    spec = {"day": str(DAY), "market": "SH"}
    earlier = browser.post("reviews/generate", json=spec).json()
    assert browser.post(
        "reviews/records", json={"kind": "watch", "label": "A", "threshold": 10}
    ).is_success
    files = {
        "六类池": f"security_id,trade_date,pool,streak,change_pct,amount\n{SYMBOL},{DAY},涨停,1,0.1,100\n",
        "龙虎榜": f"security_id,trade_date,event_id,reason,amount\n{SYMBOL},{DAY},event,换手,1000000000\n",
        "席位": f"security_id,trade_date,event_id,side,rank,dept_code,dept_name,buy,sell\n{SYMBOL},{DAY},event,buy,1,A,样本,85000000,32000000\n{SYMBOL},{DAY},event,sell,3,A,样本,85000000,32000000\n",
    }
    for ds, content in files.items():
        (tmp_path / f"{ds}-SH.csv").write_text(content)
    plan = {"datasets": list(files), "source": "csv", "years": 1, "markets": ["SH"]}
    assert browser.patch("schedules/flows", json={"collection": plan}).is_success
    assert browser.post(
        "schedules/flows/run", headers={"Idempotency-Key": "sample"}
    ).is_success
    assert jobs.run_one(cfg)
    result = browser.post("reviews/generate", json=spec).json()
    assert result["id"] != earlier["id"]
    assert browser.get("reviews/" + str(earlier["id"])).json() == earlier
    frozen = browser.get(f"reviews/{result['id']}").json()
    assert browser.post("reviews/generate", json=frozen["payload"]["spec"]).json() == frozen
    seats = result["payload"]["seats"]
    assert len(seats) == 1 and seats[0]["net"] == 53000000, browser.get(
        "schedules/flows/logs"
    ).json()
    assert len(result["payload"]["profiles"][0]["styles"]) == 13
    assert browser.post("reviews/generate", json=spec).json() == result
    assert len(browser.get("reviews").json()["alerts"]) == 1
    from guanlan.review.automatic import after_close

    after_close(cfg, datetime.now(UTC) + timedelta(days=1))
    assert len(browser.get("reviews").json()["versions"]) == 2
    with cfg.db() as db:
        assert not db.execute("SELECT * FROM review_pending").fetchone()
    path = f"reviews/{result['id']}/cases"
    assert (
        browser.post(
            path, json={"judgment": "样本外", "symbols": ["SH.600001"]}
        ).status_code
        == 422
    )
    case = browser.post(
        path, json={"judgment": "观察次日分歧", "symbols": [SYMBOL]}
    ).json()
    assert "outcome" not in browser.get("reviews").json()["cases"][0]
    reveal = f"reviews/cases/{case['id']}/reveal"
    out = browser.post(reveal).json()
    assert len(out["samples"]) == 4 and all(r["gain"] is None for r in out["samples"])
    assert browser.post(reveal).json() == out


def test_review_market_window(cfg, browser, tmp_path):
    """60 个交易日中途换股。旧股不能消失，新股在纳入前不能占分母。"""
    cfg.inbox = str(tmp_path)
    days = [DAY - timedelta(days=i) for i in reversed(range(60))]
    pairs = [(SYMBOL if i >= 30 else "SH.600001", d) for i, d in enumerate(days)]
    data = {
        "reference": {
            "日历": "exchange,calendar_date,is_open\n"
            + "".join(f"SH,{d},1\n" for d in days),
            "证券": f"security_id,valid_from,valid_to\nSH.600001,{days[0]},{days[30]}\n{SYMBOL},{days[30]},\n",
            "交易状态": "security_id,trade_date,suspended\n"
            + "".join(f"{s},{d},0\n" for s, d in pairs),
        },
        "realtime": {
            "市场汇总": "universe_id,trade_date,total,up,flat,down\n"
            + "".join(f"SH_ALL,{d},1,1,0,0\n" for d in days)
        },
        "prices": {
            "日线": "security_id,trade_date,open,high,low,close,adjust,volume,change_pct,amount\n"
            + "".join(f"{s},{d},10,11,9,10,none,100,0.01,1000\n" for s, d in pairs)
        },
    }
    for code, files in data.items():
        for ds, content in files.items():
            (tmp_path / f"{ds}-SH.csv").write_text(content)
        plan = {"source": "csv", "datasets": list(files), "markets": ["SH"], "years": 1}
        url = "schedules/" + code
        assert browser.patch(url, json={"collection": plan}).is_success
        assert browser.post(url + "/run", headers={"Idempotency-Key": code}).is_success
        assert jobs.run_one(cfg)
        log = browser.get(url + "/logs").json()[0]
        assert log["state"] == "succeeded", log
    spec = {"market": "SH", "day": str(DAY), "mode": "full"}
    result = browser.post("reviews/generate", json=spec).json()
    report = result["payload"]
    assert result["id"], report
    assert report["budget"]["valid"] == report["budget"]["expected"] == 1
    assert report["trend"][0]["samples"] == 1 and report["trend"][1]["samples"] == 0
    assert all(row["valid"] == 1 for row in report["cycle"]["history"])
    with cfg.db() as db:
        db.execute(
            "UPDATE market_summary SET total=2 WHERE business_date=%s", (days[0],)
        )
    assert browser.post("reviews/generate", json=spec).json()["id"] is None


def test_review_event_cutoff(browser, cfg):
    """延期、撤销以实际登记时刻为边界，生成新版本不能改写原快照。"""
    from guanlan.review.api import records
    from guanlan.review.metrics import WEIGHTS

    spec = {"market": "SH", "day": str(DAY)}
    body = {
        "kind": "event",
        "label": "发布会",
        "scheduled": str(DAY + timedelta(days=7)),
        "symbol": SYMBOL,
    }
    row_id = browser.post("reviews/records", json=body).json()["id"]
    with cfg.db() as db:
        db.execute(
            "UPDATE review_record SET created_at=created_at-interval '1 day' WHERE id=%s",
            (row_id,),
        )
    first = browser.post("reviews/generate", json=spec).json()
    assert first["payload"]["calendar"][0]["status"] == "预计"
    for status in ("延期", "取消"):
        assert browser.post(
            "reviews/records", json=dict(body, status=status)
        ).is_success
        revised = browser.post("reviews/generate", json=spec).json()
        assert revised["id"] != first["id"]
        assert revised["payload"]["calendar"][0]["status"] == status
    with cfg.db() as db:
        assert records(db, DAY - timedelta(days=1))[0]["status"] == "预计"
    assert browser.get(f"reviews/{first['id']}").json() == first
    assert (
        browser.post(
            "reviews/generate", json=dict(spec, weights={"广度": 1})
        ).status_code
        == 422
    )
    custom = browser.post(
        "reviews/generate", json=dict(spec, weights={**WEIGHTS, "广度": 25})
    ).json()
    assert custom["id"] != revised["id"]
    assert (
        browser.post("reviews/generate", json=revised["payload"]["spec"]).json()
        == revised
    )


def test_review_legacy_upgrade(cfg, browser):
    """旧采集断点版 029 已登记版本号，但没有复盘表。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "028")
    command.stamp(config, "029")
    command.upgrade(config, "head")
    assert browser.get("reviews").json()["versions"] == []
    assert browser.post("reviews/records", json={"kind": "watch", "label": "A"}).is_success
    command.downgrade(config, "031")
    command.upgrade(config, "head")
    assert browser.get("reviews").json()["records"][0]["label"] == "A"


def test_review_directory_recovery(cfg, browser):
    """用隔离 schema 临时改名模拟缺表，恢复后同一会话可重试。"""
    assert browser.get("reviews").json()["versions"] == []
    with cfg.db() as db:
        db.execute("ALTER TABLE review_snapshot RENAME TO unavailable_snapshot")
    response = browser.get("reviews")
    assert response.status_code == 503
    assert response.json() == {"detail": "review_schema_unavailable"}
    assert response.headers["X-Request-Id"]
    with cfg.db() as db:
        db.execute("ALTER TABLE unavailable_snapshot RENAME TO review_snapshot")
    assert browser.get("reviews").json()["versions"] == []


@pytest.mark.parametrize(
    "symbol,stamp,field46,expected",
    [
        ("HK.00700", "2026/12/31 09:55:43", "TENCENT", None),
        ("SH.600519", "20261231101032", "2.52", "2.52"),
    ],
)
def test_tencent_quote_pb_by_market(symbol, stamp, field46, expected):
    """港股英文名不参与数值校验，沪市市净率正常保留。"""
    from guanlan.collection.engine import normalize

    market, code = symbol.split(".")
    parts = ["1"] * 50
    parts[2], parts[30], parts[46] = code, stamp, field46
    body = f'v_{market.lower()}{code}="{"~".join(parts)}";'
    quote = httpx.Response(200, text=body)
    row = next(feeds.tencent(lambda url: quote, "行情快照", market, [symbol], DAY, DAY, {}))
    normalize("行情快照", market, row)
    assert row["last"] == "1"
    assert row.get("pb") == expected


@pytest.mark.parametrize("dataset", ["风险事件", "文件"])
def test_cninfo_full_pages(dataset):
    def call(url, **kwargs):
        assert kwargs["headers"]["Referer"] == "https://www.cninfo.com.cn/"
        if url.endswith(".json"):
            return response({"stockList": [{"code": "600519", "category": "A股", "orgId": "x"}]})
        page = kwargs["data"]["pageNum"]
        return response({"totalAnnouncement": 2, "announcements": [{
            "announcementId": page, "secCode": "600519", "announcementTime": 1704067200000,
            "announcementTitle": "公告" if page == 1 else "处罚公告",
            "adjunctUrl": "" if page == 1 else "final/2024/doc.pdf",
        }]})

    cache = {}
    rows = list(feeds.cninfo(call, dataset, "SH", [SYMBOL], DAY, DAY, cache))
    assert len(rows) == 1 and rows[0]["document_id"] == "2"
    assert not cache.get("confirmed_empty")


def test_confirmed_empty_jobs(cfg, browser, monkeypatch):
    plan = {"datasets": ["研报预测", "股份质押", "调研", "风险事件"], "markets": ["SH"],
            "source": "auto", "years": 1, "symbols": [SYMBOL]}
    assert browser.patch("schedules/events", json={"collection": plan}).is_success

    def respond(self, method, url, **kwargs):
        if url.endswith(".json"):
            data = {"stockList": [{"code": "600519", "category": "A股", "orgId": "x"}]}
        elif "cninfo" in url:
            data = {"totalAnnouncement": 0, "announcements": None}
        elif "reportapi" in url:
            data = {"hits": 0, "data": []}
        else:
            data = {"code": 9201, "result": None}
        return httpx.Response(200, request=httpx.Request(method, url), json=data)

    monkeypatch.setattr(httpx.Client, "request", respond)
    with cfg.db() as db:
        assert jobs.run_schedule_now(db, "events", "empty")
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        job = db.execute("SELECT state,result FROM job ORDER BY id DESC LIMIT 1").fetchone()
        assert job["state"] == "succeeded", job["result"]
        assert len(job["result"]) == 4
        assert all(row["skipped"] == "confirmed_empty" for row in job["result"])
        assert not db.execute("SELECT 1 FROM sync_cursor").fetchone()


@pytest.mark.parametrize("dataset", ["股份质押", "研报预测"])
def test_invalid_empty_response(dataset):
    cache = {}
    with pytest.raises(ValueError, match="invalid_response"):
        list(feeds.eastmoney(lambda *a, **kw: response({"error": "bad"}), dataset,
                             "SH", [SYMBOL], DAY, DAY, cache))
    assert not cache.get("confirmed_empty")


def test_report_pages_and_incomplete():
    def call(url, params):
        page = params["pageNo"]
        return response({"hits": 2, "data": [{
            "stockCode": "600519", "infoCode": str(page), "publishDate": str(DAY),
        }]})

    args = ("研报预测", "SH", [SYMBOL], DAY, DAY, {})
    assert [row["report_id"] for row in feeds.eastmoney(call, *args)] == ["1", "2"]
    with pytest.raises(ValueError, match="incomplete"):
        list(feeds.eastmoney(lambda url, params: call(url, {"pageNo": 1}), *args))


def test_vote_rejection_scoped_to_job(cfg, browser, monkeypatch):
    """一次明确拒绝阻止同一任务重复出站，新任务重新探测。"""
    plan = {"datasets": ["个股投票"], "markets": ["SH"], "source": "akshare",
            "years": 1, "symbols": [SYMBOL, "SH.600000"]}
    assert browser.patch("schedules/media", json={"collection": plan}).is_success
    calls = []

    def denied(*args):
        calls.append(1)
        raise ValueError("source_rejected")

    monkeypatch.setitem(feeds.ADAPTERS, "akshare", denied)
    for count in (1, 2):
        with cfg.db() as db:
            assert jobs.run_schedule_now(db, "media", f"vote-{count}")
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            job = db.execute("SELECT state,result FROM job ORDER BY id DESC LIMIT 1").fetchone()
            assert job["state"] == "failed"
            assert len(job["result"]) == 2
            assert all(row["error"] == "source_rejected" for row in job["result"])
        assert len(calls) == count
