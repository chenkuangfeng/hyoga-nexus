"""六个适配器和分组采集闭环仅使用本地样本与隔离 PostgreSQL。"""

import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import bao_worker, feeds
from guanlan.collection.catalog import OWNER, SCHEMA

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

    class Sample:
        error_code = "0"
        fields = ("calendar_date", "is_trading_day")

        def query_trade_dates(self, **kwargs):
            return self

        def next(self):
            return True

        def get_row_data(self):
            return [str(DAY), "0"]

    assert not next(bao_worker.query(Sample(), "日历", "SH", "", "", ""))["is_open"]
    assert len(OWNER) == 56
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
    assert c.get("datasets/日历?history=true").json()["total"] == 2
    assert c.patch(url, json={"enabled": True}).is_success
    with cfg.db() as db:
        jobs.schedule(db, datetime.now(UTC) + timedelta(days=3))
    assert c.patch(
        url, json={"collection": {**plan, "markets": ["HK"]}, "enabled": False}
    ).is_success
    assert jobs.run_one(cfg)
    assert c.get(url + "/logs").json()[0]["result"][0]["error"] == "scope_changed"
    assert c.get("datasets/日历").json()["total"] == 0


def test_verification_and_fallback(cfg, browser, monkeypatch):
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
    assert c.patch(url, json={"enabled": True}).status_code == 409
    assert c.post(url + "/run", headers={"Idempotency-Key": "a"}).status_code == 409
    assert not c.get(url + "/logs").json()
    cfg.verified_feeds = "sina:利润表:SH,ths:利润表:SH"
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
            db.execute("SELECT provider FROM collected").fetchone()["provider"] == "ths"
        )
        assert (
            db.execute("SELECT vendor FROM source_cooldown").fetchone()["vendor"]
            == "sina"
        )


def test_eastmoney_public_and_hk():
    """各榜单独立成键，验证 LPR 百分数与港股柜台。"""

    def call(url, params):
        if "push2ex" in url:
            return response({"data": {"tc": 1, "pool": [{"c": "600519", "p": 12300}]}})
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
        assert db.execute("SELECT count(*) n FROM schedule_task").fetchone()["n"] == 6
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
            == 6
        )


def test_all_dictionary_keys(cfg, browser, tmp_path):
    """所有 56 项用最小 CSV 经过计划、队列、落库和授权查询。"""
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
