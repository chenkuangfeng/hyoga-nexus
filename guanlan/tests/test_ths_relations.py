"""隔离数据库验证同花顺逐股关系与分批刷新，不访问外部站点。"""

from board_data import member as _concept
from plan_data import configure
from datetime import date, datetime, timedelta

import pytest
from guanlan.collection import pools
from guanlan.collection.catalog import Selection, candidates
from guanlan.collection.relations import member_snapshot, relations
from guanlan.market.windows import ZONE

CONCEPT = "概念成员"
INDUSTRY = "行业成员"


def _setup(db, day):
    db.execute("""INSERT INTO job(kind,request_key,payload,state)
        VALUES ('collection','relations','{}','succeeded')""")
    db.execute(
        """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        SELECT 'SH','SH.'||i,%s,'csv',i::text,1,'样本'||i,%s
        FROM generate_series(600001,600060) i""",
        (day, day),
    )


def test_exit_history(cfg):
    """退出保留原观测，再加入重新计时，异常结果不修改关系。"""
    from guanlan.collection.membership import save

    day = datetime.now(ZONE).date()
    old = day - timedelta(days=1)
    with cfg.db() as db:
        _setup(db, old)
        configure(
            db,
            collection=Selection(
                source="auto",
                years=1,
                datasets=[CONCEPT],
                rules={CONCEPT: {"scope": "stocks", "stocks": ["SH.600001"]}},
            ),
        )
        s = "SH.600001"
        assert _concept(db, s, old, "A", "1") == 1
        assert _concept(db, s, old, "A", "1") == 0
        _concept(db, "SH.600002", old, "A", "1")
        assert len(member_snapshot(db, "概念", "A", old)["members"]) == 1
        with pytest.raises(ValueError), db.transaction():
            save(db, 1, CONCEPT, "ths", [dict(_s=s, security_id=s, _extra={})])
        with pytest.raises(RuntimeError), db.transaction():
            _concept(db, s, day, "B", "2")
            raise RuntimeError()
        assert (
            db.execute("SELECT count(*) n FROM board_membership_history").fetchone()[
                "n"
            ]
            == 0
        )
        assert _concept(db, s, day, "B", "2") == 2
        assert not member_snapshot(db, "概念", "A", day)["members"]
        from guanlan.collection.relations import changes

        assert changes(db, "concept", day, ["A"])[0]["codes"] == ["600002"]
        assert member_snapshot(db, "概念", "A", old)["coverage"] == "partial"
        assert _concept(db, s, day, "A", "1") == 2
        assert _concept(db, s, day, "B", "2") == 2
        assert (
            db.execute("SELECT count(*) n FROM board_membership_history").fetchone()[
                "n"
            ]
            == 3
        )
        assert (
            db.execute("SELECT count(*) n FROM board_membership").fetchone()["n"] == 2
        )


def test_rotation(cfg):
    day = datetime.now(ZONE).date()
    rule = {"scope": "market", "batch_limit": 50}
    with pytest.raises(ValueError):
        Selection(source="auto", years=1, datasets=["日线"], rules={"日线": rule})
    assert candidates("auto", INDUSTRY, "BJ") == ["ths"]
    assert candidates("auto", CONCEPT, "BJ") == ["ths"]
    with cfg.db() as db:
        _setup(db, day)
        plan = Selection(
            source="auto", years=1, datasets=[CONCEPT], rules={CONCEPT: rule}
        ).model_dump()

        def selected(browse=False):
            return set(
                pools.resolve(db, plan, ["SH.600001"], day, browse=browse)[0][0][2]
            )

        first = selected()
        assert len(first) == 50 and first == selected()
        assert len(selected(True)) == 60
        for symbol in first:
            _concept(db, symbol, day, "绿色电力", "308760")
        from guanlan.collection import cursors

        cursors.refreshed(
            db,
            CONCEPT,
            "SH",
            sorted(first),
            "ths",
            day,
            day,
            [{"d": day, "s": s, "b": {"subject": s}} for s in first],
        )
        assert len(selected()) == 10 and not selected() & first
        for offset, count in ((6, 10), (7, 50)):
            batch = pools.resolve(
                db, plan, ["SH.600001"], day + timedelta(days=offset)
            )[0]
            assert len(batch[0][2]) == count
        assert len(selected(True)) == 60
        assert not relations(db, "概念", date.min, day, latest=True)


def test_upgrade_plans(cfg):
    """旧整板授权不扩展为逐股采集，逐股授权和间隔按新名称保留。"""
    from alembic import command
    from alembic.config import Config
    from psycopg.types.json import Jsonb

    config = Config("alembic.ini")
    command.downgrade(config, "061")
    with cfg.db() as db:
        for name in ("同花顺概念成员", "同花顺个股概念", "同花顺行业成员"):
            plan = dict(source="auto", years=1, datasets=[name])
            if "个股" in name:
                plan["rules"] = {name: {"scope": "stocks", "stocks": ["SH.600001"]}}
            else:
                plan["all_boards"] = [name]
            db.execute(
                """INSERT INTO collection_dataset(plan_code,dataset,settings)
                VALUES ('base',%s,%s)""",
                (name, Jsonb({"collection": plan})),
            )
        db.execute(
            """UPDATE collection_plan SET refresh_minutes='{"同花顺个股概念":4320}' WHERE code='base'"""
        )
        _setup(db, datetime.now(ZONE).date())
        db.execute("""INSERT INTO public_ths_directory(market,business_date,provider,identity_key,job_id)
            VALUES('SH',current_date,'ths','old',1)""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        (row,) = db.execute("SELECT code,settings FROM collection_dataset").fetchall()
        assert row["code"] == "base/概念成员"
        assert Selection(**row["settings"]["collection"]).rules[CONCEPT].stocks == [
            "SH.600001"
        ]
        assert db.execute(
            "SELECT refresh_minutes FROM collection_plan WHERE code='base'"
        ).fetchone()["refresh_minutes"] == {CONCEPT: 4320}
        assert (
            db.execute("SELECT count(*) n FROM legacy_ths_directory").fetchone()["n"]
            == 1
        )


def test_current_coverage(cfg):
    """同一板块的每只证券都有独立浏览行，未变化时质量检查以关系存在为准。"""
    from guanlan.collection import cursors, query, source_snapshot

    day = datetime.now(ZONE).date()
    old = day - timedelta(days=2)
    symbols = ["SH.600001", "SH.600002"]
    with cfg.db() as db:
        _setup(db, old)
        configure(
            db,
            collection=Selection(
                source="auto",
                years=1,
                datasets=[INDUSTRY],
                rules={INDUSTRY: {"scope": "stocks", "stocks": symbols}},
            ),
        )
        for symbol in symbols:
            _concept(db, symbol, old, "银行")
        rows = query.records(db, INDUSTRY, "", None, None, 1)["rows"]
        assert len({r["id"] for r in rows}) == 2
        cursors.refreshed(
            db,
            INDUSTRY,
            "SH",
            symbols,
            "ths",
            day,
            day,
            [{"d": day, "s": s, "b": {"subject": s}} for s in symbols],
        )
        metrics = {
            INDUSTRY: db.execute(source_snapshot._statement(INDUSTRY)).fetchall()
        }
        source_snapshot._check_progress(db, metrics)
        assert not metrics[INDUSTRY][0].get("boundary_mismatch")
        db.execute("DELETE FROM board_membership WHERE symbol=%s", (symbols[0],))
        source_snapshot._check_progress(db, metrics)
        assert metrics[INDUSTRY][0]["missing_members"] == 1
