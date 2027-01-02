"""隔离数据库、无外网的龙虎榜研究验证。"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.dragon.data import outcome, visible
from guanlan.dragon.models import predict
from guanlan.dragon.study import walk
from guanlan.market.windows import ZONE


def test_walk_unsettled_seats_sort_after_losses():
    """新席位与已结算亏损席位同榜时，缺失收益不当作零收益。"""
    days = [1, 2, 3]
    events = {
        (d, "S"): {
            "buyers": {str(d): "席位"},
            "net": 10,
            "amount": 100,
            "turnover": 0.2,
            "change_pct": 0.1,
        }
        for d in days
    }
    bars = {
        ("S", d): {"opening": 10, "closing": 10, "high": 12, "low": 9, "volume": 10}
        for d in days
    }
    _, _, _, profiles, _ = walk(
        days, events, bars, defaultdict(Counter), defaultdict(dict), defaultdict(list)
    )
    assert [(r["code"], r["gain"]) for r in profiles] == [
        ("1", -0.25),
        ("2", None),
        ("3", None),
    ]


def test_walk():
    days = list(range(6))
    events = {
        (i, "S"): {
            "buyers": {"x": "甲", "y": "乙"},
            "net": 10,
            "amount": 100,
            "turnover": 0.2,
            "change_pct": 0.1,
        }
        for i in days
    }
    bars = {
        (i, j): {"opening": 10, "closing": 11, "high": 12, "low": 9, "volume": 10}
        for i, j in events
    }
    bars = {(s, d): b for (d, s), b in bars.items()}
    train, _results, today, profiles, edges = walk(
        days, events, bars, defaultdict(Counter), defaultdict(dict), defaultdict(list)
    )
    assert len(train) == 4 and len(today) == 1 and len(profiles) == 2
    assert edges[0]["n"] == 4 and train[0]["profit"] == 9.75
    assert train[1]["x"][9] == 0.5 and train[2]["x"][9] > 0.5
    bars["S", 2]["high"] = 9
    assert outcome(bars, "S", days)["status"] == "退出受限"
    assert outcome(bars, "S", days[1:])["status"] == "入场一价"
    assert (
        visible(
            [{"updated_at": datetime.now(ZONE)}], datetime.now(ZONE) - timedelta(days=1)
        )
        == []
    )


def test_models():
    pytest.importorskip("catboost")
    rows = [
        {
            "day": i // 5,
            "profit": float(i % 13 - 6),
            "features": [i % 7, i % 3, None, *([0.1] * 147)],
        }
        for i in range(400)
    ]
    today = [{"features": rows[0]["features"]}]
    info = predict(rows, today)
    assert info["fit"] == 290 and info["calibration"] == 100
    assert today[0]["drivers"] and 0 <= today[0]["estimate"]["win"] <= 100


def test_history_and_replay(cfg, local_plan):
    now = datetime.now(ZONE).replace(hour=18, minute=0)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        assert client.get("dragon?market=SH").status_code == 401
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.post(
            "schedules/reference/run", headers={"Idempotency-Key": "dragon"}
        ).is_success
        alias = {
            "code": "A",
            "since": "2026-01-01",
            "until_day": "2026-03-01",
            "label": "样本",
            "confidence": 70,
            "evidence": "测试记录",
        }
        assert client.put("dragon/alias", json=alias).status_code == 200
        assert (
            client.get("dragon/aliases?day=2026-02-01").json()["A"]["label"] == "样本"
        )
        assert not client.get("dragon/aliases?day=2026-03-02").json()
        assert (
            client.put(
                "dragon/alias", json={**alias, "until_day": "2025-01-01"}
            ).status_code
            == 422
        )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            db.execute(
                """INSERT INTO dragon_report(market,day,edition,payload)
                       SELECT 'SH',%s,edition,'{"selected":[],"warnings":["历史样本"]}'
                       FROM (VALUES ('18:00'),('18:15')) AS t(edition)""",
                (now.date(),),
            )
        rows = client.get("dragon?market=SH").json()["rows"]
        assert len(rows) == 2 and rows[0]["warnings"]
        assert (
            client.get(
                "dragon/report?market=SH&edition=replay&day="
                + str(now.date() - timedelta(days=1))
            ).json()["payload"]["selected"]
            == []
        )


def seed(db, day):
    """在隔离库写入跨分区行情、榜单、竞价与席位样本。"""
    from guanlan.collection.catalog import Selection
    from guanlan.collection.engine import normalize, store, store_daily
    from guanlan.schedules import update_task

    task = db.execute(
        "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','dragonfixture','{}','succeeded') RETURNING id"
    ).fetchone()
    symbol = "SH.600001"
    for group, ds in [
        ("reference", ["日历"]),
        ("prices", ["日线"]),
        ("flows", ["龙虎榜", "席位", "六类池"]),
        ("realtime", ["集合竞价"]),
        ("reports", ["指标"]),
    ]:
        update_task(
            db,
            group,
            collection=Selection(
                source="csv", datasets=ds, markets=["SH"], years=1, symbols=[]
            ),
        )
    data = defaultdict(list)

    def add(ds, **body):
        k, d, s, b = normalize(ds, "SH", body)
        data[ds].append({"k": k, "d": d, "s": s, "b": b})

    for i in range(42):
        d = str(day - timedelta(days=i))
        add("日历", calendar_date=d, exchange="SH", is_open="1")
        common = {"trade_date": d, "security_id": symbol}
        add(
            "日线",
            **common,
            open="10",
            high="12",
            low="9",
            close="11",
            adjust="none",
            volume="3000",
        )
        add(
            "龙虎榜",
            **common,
            event_id=d,
            reason="换手",
            amount="100000",
            net="20000",
            change_pct="0.1",
            turnover="0.2",
        )
        add("六类池", **common, pool="涨停", streak="1", reason="样本题材")
        for side, code in zip(("buy", "sell"), ("A", "B"), strict=True):
            add(
                "席位",
                **common,
                event_id=d,
                side=side,
                rank="1",
                dept_code=code,
                dept_name="样本" + code,
                buy="15000",
                sell="5000",
            )
    add(
        "集合竞价",
        security_id=symbol,
        auction_at=str(day - timedelta(days=1)) + "T09:25:00+08:00",
        phase="开盘",
        indicative_price="11.22",
    )
    add(
        "指标",
        security_id=symbol,
        report_period=str(day - timedelta(days=160)),
        basis="合并",
        roe="0.12",
        filing_date=str(day - timedelta(days=80)),
    )
    for name, rows in data.items():
        if name == "日线":
            store_daily(db, task, "SH", "csv", rows)
        else:
            store(db, task, name, "SH", "csv", rows)


def test_roundtrip(cfg):
    from fastapi.encoders import jsonable_encoder
    from guanlan.dragon.study import research
    from guanlan.review.source import Source
    from psycopg.types.json import Jsonb

    day = datetime.now(ZONE).date() - timedelta(days=1)
    with cfg.db() as db:
        seed(db, day)
    with cfg.db() as db:
        t = day - timedelta(days=2)
        report = research(Source(db, "SH", t))
        assert not report["warnings"], report["coverage"]
        assert report["selected"][0]["factors"]["ROE"] == 0.12
        assert report["edges"][0]["n"] == 38
        assert (
            len(report["lab"]["factors"])
            == len(report["observations"][0]["values"])
            == 150
        )
        assert len(report["branches"]) == 2 and report["branches"][0]["n"] == 40
        assert report["daily"][0]["bars"] == report["daily"][0]["usable"] == 1
        assert report["daily"][0]["rows"] == 2 and report["daily"][0]["incomplete"] == 0
        db.execute(
            "INSERT INTO dragon_report(market,day,edition,payload) VALUES('SH',%s,'18:00',%s)",
            (t, Jsonb(jsonable_encoder(report))),
        )
        row = db.execute("SELECT payload FROM dragon_report").fetchone()
        assert row["payload"]["selected"] == jsonable_encoder(report["selected"])


def test_performance():
    from guanlan.dragon.service import performance

    row = {
        "edition": "18:00",
        "model": "rule",
        "settlement": [{"profit": 1, "prediction": 70}, {"status": "入场一价"}],
    }
    result = performance([row, {**row, "edition": "18:15"}])
    assert len(result) == 2 and result[0]["brier"] == 0.09
    assert result[1]["n"] == result[1]["excluded"] == 1


def test_radar(cfg):
    """全榜按明确日期展示，跨日追踪不引用未来开市日。"""
    day = datetime.now(ZONE).date() - timedelta(days=1)
    with cfg.db() as db:
        seed(db, day)
        db.execute("""INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name)
            SELECT 'SH','SH.600001',%s,'csv','fixture',id,'样本甲' FROM job WHERE request_key='dragonfixture'""", (day,))
        db.execute("""INSERT INTO dragon_report(market,day,edition,payload,settlement)
            VALUES ('SH',%s,'18:00','{"model":{"name":"样本"},"selected":[{"symbol":"SH.600001","cases":[{"symbol":"SH.600002"}]}]}',
            '[{"symbol":"SH.600001","status":"未到期"}]')""", (day,))
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.get("dragon?market=SH").json()["latest"] == str(day)
        result = client.get("dragon/radar").json()
        assert result["day"] == str(day)
        assert result["picks"][0]["name"] == result["rows"][0]["name"] == "样本甲"
        entry = client.get("dragon?market=SH").json()["rows"][0]
        assert entry["settlement"][0]["stock_label"] == "样本甲 SH.600001"
        report = client.get(f"dragon/report?market=SH&day={day}&edition=18:00").json()
        pick = report["payload"]["selected"][0]
        assert pick["stock_label"] == "样本甲 SH.600001"
        assert pick["cases"][0]["stock_label"] == "名称缺失 SH.600002"
        assert len(result["rows"]) == 20
        last = result["rows"][-1]
        assert last["hits"] == 20 and last["repeat"] == ["A", "B"]
        assert last["net"] == 20000 and last["gains"] == [None] * 4
        empty = client.get(
            "dragon/radar?market=SH&day=" + str(day + timedelta(days=1))
        ).json()
        assert empty["coverage"]["SH"]["count"] == 0


def test_radar_totals():
    from guanlan.dragon.radar import summarize

    sale = dict(reason="换手", net=-100)
    multi = dict(reason="连续三个交易日", net=500)
    assert summarize([sale, sale, multi])["net"] == -100
    assert summarize([multi])["net"] is None
    assert summarize([sale, dict(sale, net=5)])["window"] == "金额冲突"


def test_anonymous_institution_days():
    """同日多条买榜不重复，买卖同日只记一个活跃日。"""
    from guanlan.overview.seats import institution_stocks

    day = datetime.now(ZONE).date()
    row = dict(name="机构专用", symbol="SH.600001", day=day, window="单日",
               conflict=False, details=[{"side": "buy"}])
    rows = [row, row, dict(row, details=[{"side": "sell"}]),
            dict(row, day=day - timedelta(days=1)), dict(row, symbol="SH.600002", window="区间")]
    assert institution_stocks(rows, {"SH.600001": "样本甲"}) == [
        dict(name="样本甲", symbol="SH.600001", day=day, active=2, buy_days=2, sell_days=1)
    ]
