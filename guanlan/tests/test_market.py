"""清单内联网授权、日线解析和可恢复的分页写入。"""

from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from guanlan import jobs, market
from guanlan.api import create_app
from guanlan.market import routing
from guanlan.market.contracts import RawDaily
from guanlan.market.providers import tencent
from guanlan.market.registry import daily_sources


def test_contract():
    rows = [["2024-12-31", "1", "2", "2", "1"], ["2025-01-02", "3", "4", "5", "2"]]

    quote = ["100", "腾讯控股", "00700"] + [""] * 72 + ["HKD"]

    def source(request):
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "hk00700": {
                        "qt": {"hk00700": quote},
                        "day": rows,
                    }
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(source)) as client:
        args = (client, "HK.00700", date(2025, 1, 1), date(2025, 1, 2))
        assert routing.read_page(daily_sources()[0], *args).rows == [
            {
                "day": "2025-01-02",
                "opening": "3",
                "closing": "4",
                "high": "5",
                "low": "2",
            }
        ]
        # 六列腾讯日线保留原成交量并按市场换算为股数
        rows[1] = ["2025-01-02", "3", "4", "5", "2", "1500"]
        assert routing.read_page(daily_sources()[0], *args).rows == [
            {
                "day": "2025-01-02",
                "opening": "3",
                "closing": "4",
                "high": "5",
                "low": "2",
                "raw_volume": "1500",
                "volume_unit": "share",
                "volume": "1500",
            }
        ]
        rows[1] = ["2025-01-02", "3", "4", "5", "2"]
        quote[75] = "USD"
        with pytest.raises(market.SourceError, match="unsupported_currency"):
            routing.read_page(daily_sources()[0], *args)
        quote[75] = "HKD"
        rows[1][3] = "2"
        with pytest.raises(market.SourceError, match="invalid_bar"):
            routing.read_page(daily_sources()[0], *args)
        rows.clear()
        with pytest.raises(market.SourceError, match="no_data"):
            routing.read_page(daily_sources()[0], *args)


def test_windows():
    start = date(2018, 1, 1)
    end = date(2026, 12, 1)
    pages = list(market.windows(start, end, None, None))
    assert pages[0][1] == end and pages[-1][0] == start
    assert sum((b - a).days + 1 for a, b in pages) == (end - start).days + 1
    assert all((b - a).days < 600 for a, b in pages)
    assert list(market.windows(start, end, start, end)) == [
        (end - timedelta(days=6), end)
    ]
    assert market.cutoff(datetime(2024, 3, 1, 17, tzinfo=market.ZONE)) == date(
        2024, 2, 29
    )
    assert market.start_date(date(2024, 2, 29), 3) == date(2021, 2, 28)


def test_daily(cfg, monkeypatch):
    calls = []
    close = "2"

    def source(client, symbol, start, end):
        calls.append(symbol)
        if symbol == "SH.600519":
            raise market.SourceError("no_data")
        return RawDaily(
            symbol, "腾讯控股", "HKD", [[end.isoformat(), "2", close, "3", "1"]]
        )

    monkeypatch.setattr(tencent, "primary", source)
    monkeypatch.setattr(tencent, "secondary", source)
    monkeypatch.setattr(routing, "sleep", lambda _: None)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers.update({"X-Guanlan": "1", "Idempotency-Key": "a"})
        assert c.get("market").status_code == 401
        assert c.post("schedules/prices/run").status_code == 401
        c.post("login", json={"password": "test-password"})
        assert c.post("schedules/prices/run").status_code == 409
        plan = {
            "source": "tencent",
            "markets": ["HK", "SH"],
            "symbols": ["HK.00700", "SH.600519"],
            "years": 3,
            "datasets": ["日线"],
        }
        assert c.patch("schedules/prices", json={"collection": plan}).is_success
        assert not c.get("market").json()["automatic"]
        assert not calls
        for key in ["a", "b", "c"]:
            c.headers["Idempotency-Key"] = key
            job = c.post("schedules/prices/run").json()["id"]
            assert c.post("schedules/prices/run").json()["id"] == job
            assert (
                c.post(
                    "schedules/prices/run", headers={"Idempotency-Key": "busy"}
                ).status_code
                == 409
            )
            assert jobs.run_one(cfg)
            result = c.get(f"jobs/{job}").json()
            assert result["state"] == "partial"
            assert result["result"][0]["written"] == {"a": 2, "b": 0, "c": 1}[key]
            if key == "b":
                # 同配置的部分完成任务复用已提交港股。变更配置后才能重新核对修订。
                assert result["result"][0]["skipped"] == "committed"
                close = "3"
                plan["retries"] = 0
                assert c.patch("schedules/prices", json={"collection": plan}).is_success
        assert c.get("datasets/日线").json()["total"] == 2
        assert c.get("market").json()["rows"][0]["bars"] == 2
        assert c.get("market/HK.00700").json()[0]["closing"] == 3
        assert c.get("market/HK.00001").status_code == 404
        with cfg.db() as db:
            assert (
                db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()[
                    "n"
                ]
                == 2
            )


@pytest.mark.parametrize("action", ["cancel", "remove", "expire"])
def test_stop_in_flight(cfg, monkeypatch, action, daily_plan):
    with cfg.db() as db:
        job = jobs.run_schedule_now(db, "prices", "test")

    def source(client, symbol, start, end):
        with cfg.db() as db:
            if action == "remove":
                db.execute(
                    "UPDATE schedule_task SET schedule_config=schedule_config-'collection' WHERE code='prices'"
                )
            elif action == "cancel":
                db.execute("UPDATE job SET state='cancelled'")
            else:
                db.execute("UPDATE job SET lease_until=now()-interval '1 minute'")
        return RawDaily(symbol, "测试", "HKD", [[end.isoformat(), "1", "2", "2", "1"]])

    monkeypatch.setattr(tencent, "primary", source)
    monkeypatch.setattr(tencent, "secondary", source)
    jobs.run_one(cfg)
    with cfg.db() as db:
        assert not db.facts("daily_bar", "SELECT * FROM daily_bar").fetchall()
        assert (
            db.execute("SELECT state FROM job WHERE id=%s", (job,)).fetchone()["state"]
            == {"cancel": "cancelled", "remove": "failed", "expire": "running"}[action]
        )
