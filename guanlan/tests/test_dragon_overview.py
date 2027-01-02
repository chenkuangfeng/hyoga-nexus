"""在隔离库验证总览与追踪的窗口相互独立。"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE
from test_dragon import seed


def test_overview_range_and_history(cfg):
    day = datetime.now(ZONE).date() - timedelta(days=1)
    start = day - timedelta(days=30)
    with cfg.db() as db:
        seed(db, day)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        latest = client.get("dragon/radar?overview=true").json()
        assert latest["day"] == latest["days"][-1] == str(day)
        assert len(latest["days"]) == 42
        history = client.get("dragon/listing-days?symbol=SH.600001").json()
        assert history == latest["days"]
        assert client.get("dragon/listing-days?symbol=SH.600002").json() == []
        rows = client.get(f"dragon/radar?overview=true&start={start}&day={day}").json()[
            "rows"
        ]
        assert len(rows) == 31 and rows[-1]["hits"] == 31
        assert sum(r["net"] for r in rows) == 620000
        assert client.get(f"dragon/radar?start={day}&day={start}").status_code == 422


def test_complementary_seat_amounts():
    from guanlan.dragon.radar import seat_amounts

    buy = {"provider": "csv", "event_id": "x", "side": "buy", "buy": 30, "sell": None}
    sell = {"provider": "csv", "event_id": "x", "side": "sell", "buy": None, "sell": 18}
    seat = {"code": "A", "conflict": True, "details": [buy, sell], "net": None}
    assert seat_amounts(seat)["net"] == 12
    assert seat_amounts(dict(seat, code=None))["net"] is None
    for changed in (
        dict(sell, event_id="y"),
        dict(sell, buy=31),
        dict(sell, provider="other"),
    ):
        assert seat_amounts(dict(seat, details=[buy, changed]))["net"] is None
