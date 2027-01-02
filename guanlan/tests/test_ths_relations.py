"""隔离数据库验证同花顺反查、正查与分批轮换，不访问外部站点。"""

from plan_data import configure
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection import pools
from guanlan.collection.catalog import Selection, candidates
from guanlan.collection.relations import member_snapshot, relations
from guanlan.market.windows import ZONE
from guanlan.screening.engine import board_members
from psycopg.types.json import Jsonb

CONCEPT = "同花顺个股概念"
INDUSTRY = "同花顺个股行业"


def _setup(db, day):
    db.execute("""INSERT INTO job(kind,request_key,payload,state)
        VALUES ('collection','relations','{}','succeeded')""")
    db.execute(
        """INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name,list_date)
        SELECT 'SH','SH.'||i,%s,'csv',i::text,1,'样本'||i,%s
        FROM generate_series(600001,600060) i""",
        (day, day),
    )


def _concept(db, symbol, day, name, code):
    raw = Jsonb({"original": {"概念映射": [{"name": name, "code": code}]}})
    db.execute(
        """INSERT INTO public_ths_stock_concepts
        (market,symbol,business_date,provider,identity_key,job_id,extra)
        VALUES('SH',%s,%s,'ths',%s,1,%s)
        ON CONFLICT (market,identity_key) DO UPDATE SET extra=excluded.extra""",
        (symbol, day, symbol + str(day), raw),
    )


def test_bidirectional(cfg):
    day = datetime.now(ZONE).date()
    old = day - timedelta(days=1)
    with cfg.db() as db:
        _setup(db, old)
        configure(db, collection=Selection(
                source="auto",
                datasets=[CONCEPT, INDUSTRY, "同花顺概念成员"],
                years=1,
                all_boards=["同花顺概念成员"],
                rules={
                    ds: {"scope": "stocks", "stocks": ["SH.600001", "SH.600002"]}
                    for ds in (CONCEPT, INDUSTRY)
                },
            ),
        )
        for s in ("SH.600001", "SH.600002", "SH.600003"):
            _concept(db, s, old, "绿色电力", "308760")
        assert len(member_snapshot(db, "概念", "绿色电力", old)["members"]) == 2
        _concept(db, "SH.600001", day, "其他", None)
        recent = member_snapshot(db, "概念", "绿色电力", day)
        from guanlan.dragon.boards import board_evidence

        (evidence,) = board_evidence(db, "SH.600002", day)
        assert evidence["member_day"] == old
        assert evidence["closing"] is None
        assert "gain_rank" not in evidence
        assert recent["coverage"] == "partial"
        assert [(r["symbol"], r["business_date"]) for r in recent["members"]] == [
            ("SH.600002", old)
        ]
        assert board_members(db, day)["概念成员 · 绿色电力"] == {"SH.600002"}
        assert board_members(db, old)["概念成员 · 绿色电力"] == {
            "SH.600001",
            "SH.600002",
        }
        db.execute(
            """INSERT INTO public_ths_concept_members
            (market,business_date,provider,identity_key,job_id,subject,stock_code,board_code)
            VALUES('SH',%s,'ths','x',1,'绿色电力','600002','308760')""",
            (day,),
        )
        _concept(db, "SH.600002", day, "绿色电力", "308760")
        snapshot = member_snapshot(db, "概念", "绿色电力", day)
        assert snapshot["coverage"] == "complete"
        assert [r["method"] for r in snapshot["members"]] == ["both"]
        _concept(db, "SH.600002", day, "绿色电力", "300000")
        assert member_snapshot(db, "概念", "绿色电力", day)["coverage"] == "conflict"
        assert (
            len(member_snapshot(db, "概念", "绿色电力", day, "308760")["members"]) == 1
        )
        assert not relations(
            db, "概念", day, day, at=datetime.now(ZONE) - timedelta(days=3)
        )
        db.execute(
            """INSERT INTO public_ths_stock_industry
          (market,business_date,provider,identity_key,job_id,symbol,sector_l2)
          VALUES ('SH',%s,'ths','industry',1,'SH.600001','白酒Ⅱ')""",
            (day,),
        )
        assert member_snapshot(db, "行业", "白酒", day)["coverage"] == "empty"
        assert not db.execute("SELECT 1 FROM public_ths_industry_members").fetchone()
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        path = f"dragon/board-members?kind=行业&subject=白酒Ⅱ&day={day}"
        assert client.get(path).status_code == 401
        assert client.post("login", json={"password": "test-password"}).is_success
        result = client.get(path).json()
        assert result["coverage"] == "partial"
        assert [(r["symbol"], r["name"]) for r in result["members"]] == [
            ("SH.600001", "样本600001")
        ]
        assert client.get(path + "&code=123456").json()["members"] == []
        with cfg.db() as db:
            # 替换整个计划，撤销行业授权。configure 只会合并已有选择。
            from guanlan.collection.plans import save_datasets

            save_datasets(db, "base", {CONCEPT: Selection(source="auto", years=1, datasets=[CONCEPT])})
        assert client.get(path).json()["members"] == []


def test_rotation(cfg):
    day = datetime.now(ZONE).date()
    rule = {"scope": "mix", "pools": ["watch", "rotation"]}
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
        assert len(first) == 51 and "SH.600001" in first and first == selected()
        assert len(selected(True)) == 60
        for symbol in first:
            _concept(db, symbol, day, "绿色电力", "308760")
        assert len(selected()) == 10 and selected() & first == {"SH.600001"}
        for offset, count in ((6, 10), (7, 51)):
            batch = pools.resolve(db, plan, ["SH.600001"], day + timedelta(days=offset))[0]
            assert len(batch[0][2]) == count
        assert len(selected(True)) == 60
        assert not relations(db, "概念", date.min, day, latest=True)
