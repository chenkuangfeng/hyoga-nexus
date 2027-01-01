"""板块来源、计划升级及旧任务隔离。"""

import pytest
from alembic import command
from alembic.config import Config
from guanlan.collection import query
from guanlan.collection.catalog import Selection, candidates
from guanlan.collection.public_catalog import THS_DATASETS


def test_board_routes():
    """旧数据集不能以 CSV、自动、SDK 或直接来源重新启用。"""
    catalog = query.catalog()
    assert set(catalog["eastmoney_routes"]) == {"龙虎榜", "席位", "六类池"}
    assert set(catalog["target_defaults"]).isdisjoint({"industry", "concept"})
    for ds in [
        "板块目录",
        "行业成员",
        "概念成员",
        "行业日线",
        "概念日线",
        "行业资金历史",
        "概念资金历史",
        "北向板块排行",
        "行业市盈率",
        "热门题材榜",
        "题材龙头",
    ]:
        for key in (
            "tables",
            "options",
            "auto_routes",
            "fields",
            "target_kinds",
            "public",
        ):
            assert ds not in catalog[key]
        for source in ("auto", "akshare", "eastmoney", "ths", "csv"):
            assert not candidates(source, ds, "SH")
            with pytest.raises(ValueError):
                Selection(source=source, years=1, datasets=[ds])
    for ds in THS_DATASETS:
        assert set(catalog["options"][ds]) == {"auto", "ths"}
        with pytest.raises(ValueError):
            Selection(
                source="auto",
                years=1,
                datasets=[ds],
                rules={ds: {"source": "eastmoney"}},
            )


def test_upgrade_mixed_plan(cfg):
    """旧混合任务仅撤销失效项，保留龙虎榜、席位与历史表。"""
    config = Config("alembic.ini")
    command.downgrade(config, "049")
    with cfg.db() as db:
        db.execute("""UPDATE schedule_task SET schedule_config='{"collection":{"source":"auto","years":1,
            "datasets":["龙虎榜","题材龙头","席位"],"rules":{"题材龙头":{"source":"eastmoney"},
            "龙虎榜":{"kind":"行业成员","source":"eastmoney"}}}}' WHERE code='flows';
            UPDATE schedule_task SET schedule_config='{"collection":{"source":"auto","years":1,
            "datasets":["行业成员"],"targets":{"industry":["银行"]}}}' WHERE code='boards';
            UPDATE collection_plan SET revisions='{"题材龙头":1,"龙虎榜":2}' WHERE code='capital';
            CREATE TABLE IF NOT EXISTS theme_rank(id bigint);
            INSERT INTO job(kind,request_key,payload,state) VALUES
            ('collection','old','{"selection":{"datasets":["行业成员"]}}','queued'),
            ('collection','keep','{"selection":{"datasets":["龙虎榜"]}}','queued')""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        configs = {
            r["code"]: r["schedule_config"].get("collection")
            for r in db.execute("SELECT * FROM schedule_task")
        }
        assert configs["boards"] is None
        plan = Selection.model_validate(configs["flows"])
        assert plan.datasets == ["龙虎榜", "席位"] and list(plan.rules) == ["龙虎榜"]
        assert db.execute(
            "SELECT revisions FROM collection_plan WHERE code='capital'"
        ).fetchone()["revisions"] == {"龙虎榜": 2}
        assert db.execute("SELECT to_regclass('theme_rank') AS t").fetchone()["t"]
        assert {
            r["request_key"]: r["state"] for r in db.execute("SELECT * FROM job")
        } == {"old": "cancelled", "keep": "queued"}
