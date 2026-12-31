"""验证来源路由边界、候选协议和真实数据库中的来源记录。"""

from datetime import date

import httpx
import pytest
from guanlan import jobs
from guanlan.market import routing
from guanlan.market.contracts import RawDaily, Source, SourceError
from guanlan.market.providers import eastmoney, tencent
from guanlan.market.registry import daily_sources

DAY = date(2025, 1, 2)


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(routing, "sleep", lambda _: None)


def test_limit_and_independent_provider():
    requests = []

    def respond(req):
        requests.append(req.url.host)
        if req.url.host != "push2his.eastmoney.com":
            return httpx.Response(429)
        assert (
            dict(req.url.params).items()
            >= {
                "beg": "20250102",
                "end": "20250102",
                "secid": "1.600519",
                "klt": "101",
                "fqt": "0",
            }.items()
        )
        return httpx.Response(
            200,
            json={
                "rc": 0,
                "data": {
                    "market": 1,
                    "code": "600519",
                    "name": "样本",
                    "klines": ["2025-01-02,5,6,7,4"],
                },
            },
        )

    assert all(s.vendor != "eastmoney" for s in daily_sources())
    candidate = Source(
        "eastmoney", "eastmoney", frozenset({"SH", "SZ"}), eastmoney.fetch
    )
    router = routing.DailyRouter((*daily_sources(), candidate))
    checks, attempts = [], []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for _ in range(2):
            page = router.fetch(
                client, "SH.600519", DAY, DAY, lambda: checks.append(1), attempts
            )
            assert page.provider == "eastmoney" and page.rows[0]["closing"] == "6"
        with pytest.raises(SourceError, match="rate_limited"):
            router.fetch(client, "HK.00700", DAY, DAY, lambda: None, attempts)
    assert len(checks) == 3 and attempts[0]["error"] == "rate_limited"
    assert requests == [
        "proxy.finance.qq.com",
        "push2his.eastmoney.com",
        "push2his.eastmoney.com",
    ]


@pytest.mark.parametrize(
    "symbol,error",
    [
        ("BJ.920001", "network_error"),
        ("HK.00700", "unsupported_currency"),
        ("SH.600519", "invalid_symbol"),
    ],
)
def test_terminal(monkeypatch, symbol, error):
    def fail(*args):
        raise SourceError(error)

    monkeypatch.setattr(tencent, "primary", fail)
    attempts = []
    with (
        httpx.Client(
            transport=httpx.MockTransport(lambda req: pytest.fail("意外请求"))
        ) as client,
        pytest.raises(SourceError, match=error),
    ):
        routing.DailyRouter().fetch(client, symbol, DAY, DAY, lambda: None, attempts)
    assert len(attempts) == 1


@pytest.mark.parametrize("remove", [False, True])
def test_fallback_job(cfg, monkeypatch, remove, daily_plan):
    with cfg.db() as db:
        job = jobs.run_schedule_now(db, "prices", "case")

    def primary(*args):
        if remove:
            with cfg.db() as db:
                db.execute(
                    "UPDATE schedule_task SET schedule_config=schedule_config-'collection' WHERE code='prices'"
                )
        raise httpx.ReadTimeout("private data")

    def alternate(client, symbol, start, end):
        assert not remove
        return RawDaily(symbol, "测试", "HKD", [[end.isoformat(), "1", "2", "3", "1"]])

    monkeypatch.setattr(tencent, "primary", primary)
    monkeypatch.setattr(tencent, "secondary", alternate)
    assert jobs.run_one(cfg)
    with cfg.db() as db:
        row = db.execute("SELECT result,state FROM job WHERE id=%s", (job,)).fetchone()
        result = row["result"][0]
        assert "private data" not in str(result)
        assert result["attempts"][0]["error"] == "network_error"
        bars = db.facts(
            "daily_bar", "SELECT DISTINCT provider FROM daily_bar"
        ).fetchall()
        if remove:
            assert result["error"] == "scope_changed" and not bars
        else:
            assert row["state"] == "succeeded"
            assert result["attempts"][1]["provider"] == "tencent_web"
            assert bars == [{"provider": "tencent_web"}]


def test_persistent_vendor_limit(cfg, monkeypatch, daily_plan):
    """同源不同入口、不同任务共享 429，服务器要求的较长冷却优先。"""
    from guanlan import schedules
    from guanlan.collection import engine

    slots = []
    reserve = engine.reserve

    def track(db, vendor, rate):
        acquired = reserve(db, vendor, rate)
        if acquired:
            slots.append((vendor, rate))
        return acquired

    monkeypatch.setattr(engine, "reserve", track)
    monkeypatch.setattr(routing, "sleep", lambda _: pytest.fail("重复等待时隙"))

    def throttle(*args):
        httpx.Response(
            429,
            headers={"Retry-After": "720"},
            request=httpx.Request("GET", "https://example.invalid"),
        ).raise_for_status()

    monkeypatch.setattr(tencent, "primary", throttle)
    monkeypatch.setattr(
        tencent, "secondary", lambda *args: pytest.fail("同源备用入口不应被调用")
    )
    with cfg.db() as db:
        schedules.update_task(
            db,
            "prices",
            requests_per_minute=30,
        )
    for key in ["manual:test1", "manual:test2"]:
        with cfg.db() as db:
            assert jobs.run_schedule_now(db, "prices", key)
        assert jobs.run_one(cfg)
    assert slots == [("tencent", 30)]
    with cfg.db() as db:
        assert db.execute(
            "SELECT retry_at > now()+interval '10 minutes' AS ok FROM source_cooldown WHERE vendor='tencent'"
        ).fetchone()["ok"]
