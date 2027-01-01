"""隔离数据库验证合并后的时钟、原计划授权及执行切片。"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection.catalog import GROUPS
from guanlan.collection.plans import NAMES, members
from guanlan.market.windows import ZONE


def test_directory():
    assert set(members("base")["boards"]) >= {
        "同花顺行业成员",
        "同花顺概念成员",
        "同花顺个股行业",
        "同花顺个股概念",
    }
    assert not any(
        "同花顺" in ds and ds.endswith("快照")
        for group in GROUPS.values()
        for ds in group.split()
    )
    for owner, ds in GROUPS.items():
        assert sorted(
            d for group in NAMES for d in members(group).get(owner, [])
        ) == sorted(ds.split())


def test_plan_api(cfg):
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("plans").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert len(c.get("plans").json()) == 6
        for flag in (True, False):
            assert c.put(
                "dragon/following", json={"code": "A", "enabled": flag}
            ).is_success
            assert c.get("dragon/following").json() == (["A"] if flag else [])
        assert c.get("dragon/plans").status_code == 404
        for code in ("daily", "evaluation"):
            assert c.post(f"dragon/plans/{code}/run").status_code == 404
            assert c.put(f"dragon/plans/{code}", json={}).status_code == 404

        def save(code, parts, enabled=True, revision=0):
            return c.put(
                "plans/" + code,
                json={
                    "enabled": enabled,
                    "revision": revision,
                    "parts": parts,
                    "schedule_type": "daily",
                    "config": {"time": "17:00"},
                },
            )

        def part(ds):
            return {"source": "auto", "datasets": [ds], "years": 2}

        assert (
            save(
                "capital", {"flows": part("六类池"), "realtime": part("热榜")}
            ).status_code
            == 422
        )
        assert save(
            "capital",
            {
                "flows": part("六类池"),
                "media": {
                    **part("个股投票"),
                    "rules": {"个股投票": {"scope": "stocks", "stocks": ["SH.600519"]}},
                },
            },
        ).is_success
        assert save("capital", {}).status_code == 409
        assert (
            save(
                "live",
                {
                    "realtime": part("行情快照"),
                    "quotes": {**part("行情快照"), "exchanges": ["SH"]},
                },
            ).status_code
            == 422
        )
        assert save("base", {"boards": part("同花顺行业成员")}, False).is_success
        current = c.get("plans").json()
        assert [x["code"] for x in current if x["enabled"]] == ["capital"]
        result = c.post("plans/capital/run", headers={"Idempotency-Key": "test-run"})
        assert result.is_success, result.text
        assert len(result.json()["ids"]) == 2
        assert (
            c.post("plans/capital/run", headers={"Idempotency-Key": "test-run"}).json()
            == result.json()
        )
        with cfg.db() as db:
            payloads = [
                r["payload"] for r in db.execute("SELECT payload FROM job ORDER BY id")
            ]
            assert [p["selection"]["datasets"] for p in payloads] == [
                ["六类池"],
                ["个股投票"],
            ]
            assert "同花顺行业成员" not in payloads[-1]["authorization"]["datasets"]
        logs = c.get("plans/capital/logs").json()
        assert [r["id"] for r in logs] == sorted(result.json()["ids"], reverse=True)
        assert all(r["plan_codes"] == ["capital"] for r in logs)
        assert c.get("plans/base/logs").json() == []
        assert c.get("plans/boards/logs").status_code == 404
        assert c.post("plans/capital/stop").is_success
        now = datetime(2026, 12, 29, 17, 1, tzinfo=ZONE)
        with cfg.db() as db:
            db.execute(
                "UPDATE collection_plan SET next_run_at=%s WHERE code='capital'",
                (now - timedelta(minutes=1),),
            )
            jobs.schedule(db, now)
            jobs.schedule(db, now)
            assert (
                db.execute(
                    "SELECT count(*) n FROM job WHERE state='queued'"
                ).fetchone()["n"]
                == 2
            )
        assert (
            len(
                next(r for r in c.get("plans").json() if r["code"] == "capital")[
                    "active"
                ]
            )
            == 2
        )
        assert c.post("plans/capital/stop").is_success
        with cfg.db() as db:
            for minute in (30, 50):
                jobs.schedule(db, now.replace(minute=minute))
                jobs.schedule(db, now.replace(minute=minute))
                rows = db.execute(
                    "SELECT payload FROM job WHERE state='queued'"
                ).fetchall()
                assert [r["payload"]["selection"]["datasets"] for r in rows] == [
                    ["六类池"]
                ]
                db.execute("UPDATE job SET state='cancelled' WHERE state='queued'")

        # 原板块任务同时采集成员与日线，归入两个计划，全部日志仅出现一次。
        with cfg.db() as db:
            db.execute(
                """UPDATE job SET schedule_code='boards',payload=jsonb_set(payload-'plan_code',
                '{selection,datasets}', '["同花顺行业成员","同花顺行业日线"]')
                WHERE id=%s""",
                (logs[0]["id"],),
            )
        records = c.get("plans/base/logs").json()
        assert len(records) == 1
        assert records[0]["plan_codes"] == ["base"]
        assert records[0]["dataset_plans"] == {"同花顺行业成员": "base"}
        workspace = c.get("workspace").json()["jobs"]
        record, = [r for r in workspace if r["id"] == logs[0]["id"]]
        assert record["plan_codes"] == ["base", "close"]
        assert c.get("plans/close/logs").json()


def test_legacy_and_auction(cfg):
    from guanlan import schedules
    from guanlan.collection.catalog import Selection
    from guanlan.collection.plans import schedule

    now = datetime(2026, 12, 29, 9, 25, tzinfo=ZONE)
    with cfg.db() as db:
        scheduled = Selection(
            source="csv", datasets=["集合竞价", "市场汇总"], markets=["SH"], years=1
        )
        schedules.update_task(db, "realtime", enabled=True, collection=scheduled)
        db.execute(
            "UPDATE collection_plan SET enabled=true,managed=true,next_run_at=%s WHERE code='live'",
            (now,),
        )
        db.execute(
            "UPDATE schedule_task SET next_run_at=%s WHERE code='realtime'", (now,)
        )
        jobs.schedule(db, now)
        rows = db.execute("SELECT payload FROM job WHERE state='queued'").fetchall()
        assert [r["payload"]["selection"]["datasets"] for r in rows] == [["集合竞价"]]
        db.execute("UPDATE job SET state='cancelled'")
        schedule(db, now.replace(minute=30))
        rows = db.execute("SELECT payload FROM job WHERE state='queued'").fetchall()
        assert [r["payload"]["selection"]["datasets"] for r in rows] == [["市场汇总"]]


def test_default_plan_selection(cfg):
    """六个时钟全选联网项目后可依次保存，不启动采集。"""
    from guanlan.collection.catalog import PUBLIC, available_markets

    times = {
        "base": "07:00",
        "live": "*/5 9-11,13-15 * * 1-5",
        "close": "16:00",
        "capital": "17:00",
        "finance": "20:00",
        "other": "21:00",
    }
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        for plan in c.get("plans").json():
            config = plan["config"]
            assert config.get("time", config.get("expression")) == times[plan["code"]]
            parts = {}
            wide = {"行情快照", "日线", "复权因子", "交易状态", "估值"}
            for owner, names in plan["owners"].items():
                dedicated = owner in ("quotes", "universe")
                datasets = [
                    d
                    for d in names
                    if available_markets("auto", d)
                    and (owner, d) != ("prices", "分钟")
                    and (d in wide) == dedicated
                ]
                if not datasets:
                    continue
                part = {"source": "auto", "years": 3, "datasets": datasets}
                if dedicated:
                    part["exchanges"] = ["SH", "SZ", "BJ"]
                else:
                    part["rules"] = {
                        d: (
                            {"scope": "inherit"}
                            if d in PUBLIC
                            else {"scope": "mix", "pools": ["watch", "dragon", "picks"]}
                            if plan["code"] == "finance"
                            else {"scope": "market"}
                        )
                        for d in datasets
                    }
                parts[owner] = part
            result = c.put(
                "plans/" + plan["code"],
                json={
                    "enabled": False,
                    "revision": 0,
                    "parts": parts,
                    "schedule_type": plan["schedule_type"],
                    "config": config,
                },
            )
            assert result.is_success, (plan["code"], result.text)
        assert all(p["managed"] and not p["enabled"] for p in c.get("plans").json())


def test_watchlist_plan_selection(cfg):
    """同一执行器中仅提交选中计划的单股项目，日志按计划可查。"""
    path = "watchlist/items/SH.600519"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.get(path + "/plans").status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.get(path + "/plans").status_code == 404
        assert c.post("watchlist/items", json={"symbols": ["SH.600519"]}).is_success
        assert c.patch(
            "schedules/prices",
            json={
                "collection": {
                    "source": "auto",
                    "datasets": ["日线", "分钟"],
                    "years": 1,
                    "rules": {"日线": {"years": 4, "source": "eastmoney"}},
                }
            },
        ).is_success
        rows = c.get(path + "/plans").json()
        assert [p["name"] for p in rows] == list(NAMES.values())
        assert rows[1]["items"][0]["dataset"] == "分钟"
        daily = rows[2]["items"][0]
        assert (
            daily["dataset"] == "日线"
            and daily["source"] == "eastmoney"
            and daily["years"] == 4
        )
        for data in (
            {"plans": ["daily"]},
            {"plans": ["base"]},
            {"plans": ["close"], "groups": ["prices"]},
        ):
            assert c.post(path + "/collect", json=data).status_code == 422
        result = c.post(path + "/collect", json={"plans": ["close"]})
        assert result.status_code == 202
        assert c.get("plans/live/logs").json() == []
        assert c.get("plans/close/logs").json()[0]["plan_codes"] == ["close"]
        with cfg.db() as db:
            task = jobs.claim(db)
            assert task["payload"]["selection"]["datasets"] == ["日线"]
            assert task["payload"]["stock_policies"]["日线"]["years"] == 4


def test_directory_precedes_members(cfg):
    """同批目录未完成不能领取成员；失败时不能用旧目录或样例。"""
    from guanlan import schedules
    from guanlan.collection import engine
    from guanlan.collection.catalog import Selection
    from guanlan.collection.plans import dispatch

    with cfg.db() as db:
        for owner, dataset in (("reference", "同花顺板块目录"), ("boards", "同花顺行业成员")):
            schedules.update_task(
                db,
                owner,
                collection=Selection(
                    source="auto",
                    years=1,
                    datasets=[dataset],
                    all_boards=[dataset] if owner == "boards" else [],
                ),
            )
        now = datetime.now(ZONE)
        ids = dispatch(db, "base", "initial", now, manual=True)
        assert len(ids) == 2
        parent = jobs.claim(db)
        assert parent["schedule_code"] == "reference"
        assert jobs.claim(db) is None
        db.execute(
            """INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id,name,board_type,board_code)
            VALUES('SH',%s,'ths','board',%s,'银行','industry','881155')""",
            (now.date(), parent["id"]),
        )
        from guanlan.collection import query

        assert "银行" in query.catalog(db)["target_choices"]["ths_industry"]
        assert jobs.publish(db, parent, 100, [{"dataset": "同花顺板块目录", "written": 1}])
        child = jobs.claim(db)
        assert child["payload"]["member_targets"] == {"同花顺行业成员": ["银行"]}
        assert jobs.publish(db, child, 100, [])
        dispatch(db, "base", "failed", now, manual=True)
        parent = jobs.claim(db)
        assert jobs.publish(db, parent, 100, error="network_error")
        failed = jobs.claim(db)
        assert failed["payload"]["member_targets"] == {"同花顺行业成员": []}
    engine.run(cfg, failed)
    with cfg.db() as db:
        row = db.execute(
            "SELECT state,result FROM job WHERE id=%s", (failed["id"],)
        ).fetchone()
        assert row["state"] == "failed"
        assert row["result"][0]["error"] == "directory_unavailable"


def test_legacy_board_slots(cfg):
    """旧资金计划仅补选中且缺失的榜单，停用或交给统一计划后不再派发。"""
    from guanlan import schedules
    from guanlan.collection.catalog import Selection
    from guanlan.collection.plans import schedule

    now = datetime(2026, 12, 30, 17, 30, tzinfo=ZONE)
    with cfg.db() as db:
        schedules.update_task(db, "flows", enabled=True, collection=Selection(
            source="eastmoney", datasets=["龙虎榜", "席位", "资金分档"], years=1,
        ))
        db.execute("UPDATE collection_plan SET managed=false, enabled=false WHERE code='capital'")
        schedule(db, now)
        job = db.execute("SELECT payload FROM job WHERE schedule_code='flows'").fetchone()
        assert job["payload"]["selection"]["datasets"] == ["龙虎榜", "席位"]
        db.execute("UPDATE job SET state='cancelled'")
        schedule(db, now)
        later = now.replace(minute=50)
        db.execute("UPDATE schedule_task SET enabled=false WHERE code='flows'")
        schedule(db, later)
        db.execute("UPDATE schedule_task SET enabled=true WHERE code='flows'")
        db.execute("UPDATE collection_plan SET managed=true WHERE code='capital'")
        schedule(db, later)
        assert db.execute("SELECT count(*) n FROM job WHERE schedule_code='flows'").fetchone()["n"] == 1
        db.execute("UPDATE collection_plan SET managed=false WHERE code='capital'")
        schedule(db, later)
        assert db.execute("SELECT count(*) n FROM job WHERE schedule_code='flows'").fetchone()["n"] == 2


def test_remove_research_plans(cfg):
    """下线计划的迁移不影响已保存的报告、实验和六项采集时钟。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "045")
    with cfg.db() as db:
        db.execute("UPDATE dragon_schedule SET enabled=true")
        db.execute("INSERT INTO dragon_run VALUES ('daily','old','SH','完成','旧记录',now())")
        db.execute("INSERT INTO dragon_report VALUES ('SH',current_date,'18:00',now(),'{}')")
        db.execute("INSERT INTO dragon_experiment(market,day,result) VALUES ('SH',current_date,'{}')")
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert db.execute("SELECT to_regclass('dragon_schedule') s, to_regclass('dragon_run') r").fetchone() == {
            "s": None, "r": None,
        }
        assert db.execute("SELECT count(*) n FROM dragon_report").fetchone()["n"] == 1
        assert db.execute("SELECT count(*) n FROM dragon_experiment").fetchone()["n"] == 1
        assert db.execute("SELECT count(*) n FROM collection_plan").fetchone()["n"] == 6
