"""清单内联网授权、日线解析和可恢复的分页写入。"""

from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from guanlan import jobs, market, sync
from guanlan.api import create_app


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
        assert market.fetch(*args).rows == [
            {
                "day": "2025-01-02",
                "opening": "3",
                "closing": "4",
                "high": "5",
                "low": "2",
            }
        ]
        quote[75] = "USD"
        with pytest.raises(market.SourceError, match="unsupported_currency"):
            market.fetch(*args)
        quote[75] = "HKD"
        rows[1][3] = "2"
        with pytest.raises(market.SourceError, match="invalid_bar"):
            market.fetch(*args)
        rows.clear()
        with pytest.raises(market.SourceError, match="no_data"):
            market.fetch(*args)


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
        return market.Page(
            "腾讯控股",
            [
                {
                    "day": end.isoformat(),
                    "opening": "2",
                    "closing": close,
                    "high": "3",
                    "low": "1",
                }
            ],
            datetime.now(market.ZONE),
        )

    monkeypatch.setattr(market, "fetch", source)
    monkeypatch.setattr(sync, "sleep", lambda _: None)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers.update({"X-Guanlan": "1", "Idempotency-Key": "a"})
        assert c.get("market").status_code == 401
        assert c.post("daily-sync").status_code == 401
        c.post("login", json={"password": "test-password"})
        assert c.post("daily-sync").status_code == 409
        c.post(
            "pools",
            json={
                "name": "日线",
                "mode": "light",
                "symbols": ["HK.00700", "SH.600519"],
            },
        )
        assert not c.get("market").json()["automatic"]
        assert c.put("daily-sync?enabled=true").json()["automatic"]
        assert not calls
        for key in ["a", "b", "c"]:
            c.headers["Idempotency-Key"] = key
            job = c.post("daily-sync").json()["id"]
            assert c.post("daily-sync").json()["id"] == job
            assert (
                c.post("daily-sync", headers={"Idempotency-Key": "busy"}).status_code
                == 409
            )
            assert jobs.run_one(cfg)
            result = c.get(f"jobs/{job}").json()
            assert result["state"] == "partial"
            assert result["result"][0]["written"] == {"a": 2, "b": 0, "c": 1}[key]
            if key == "b":
                close = "3"
        assert c.get("market").json()["rows"][0]["bars"] == 2
        assert c.get("market/HK.00700").json()[0]["closing"] == 3
        assert c.get("market/HK.00001").status_code == 404
        with cfg.db() as db:
            assert db.execute("SELECT count(*) n FROM daily_bar").fetchone()["n"] == 3


@pytest.mark.parametrize("action", ["cancel", "remove", "expire"])
def test_stop_in_flight(cfg, monkeypatch, action):
    with cfg.db() as db:
        db.execute(
            """INSERT INTO pool(name,mode,symbols) VALUES('关注','light','["HK.00700"]')"""
        )
        job = sync.enqueue(db, "test")

    def source(client, symbol, start, end):
        with cfg.db() as db:
            if action == "remove":
                db.execute("DELETE FROM pool")
            elif action == "cancel":
                db.execute("UPDATE job SET state='cancelled'")
            else:
                db.execute("UPDATE job SET lease_until=now()-interval '1 minute'")
        return market.Page(
            "测试",
            [
                {
                    "day": end.isoformat(),
                    "opening": "1",
                    "closing": "2",
                    "high": "2",
                    "low": "1",
                }
            ],
            datetime.now(market.ZONE),
        )

    monkeypatch.setattr(market, "fetch", source)
    jobs.run_one(cfg)
    with cfg.db() as db:
        assert not db.execute("SELECT * FROM daily_bar").fetchall()
        assert (
            db.execute("SELECT state FROM job WHERE id=%s", (job,)).fetchone()["state"]
            == {"cancel": "cancelled", "remove": "failed", "expire": "running"}[action]
        )
