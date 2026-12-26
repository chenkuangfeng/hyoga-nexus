"""迁移汇率选择，保留各组调度和用户自定义说明。"""

import sqlalchemy as sa
from alembic import op

revision = "011"
down_revision = "010"

OLD = {
    "realtime": "独立承载行情快照、热榜、市场汇总与汇率等高频实时数据，按日覆盖最新一条。",
    "macro": "利率曲线与宏观经济指标发布。",
}
NEW = {
    "realtime": "行情快照、分钟线、热榜与市场汇总等实时数据。",
    "macro": "利率曲线、宏观经济指标发布与汇率。",
}


def _move(source, target, before, after):
    db = op.get_bind()
    for code in before:
        db.execute(sa.text("""
            UPDATE schedule_task SET description=:new WHERE code=:code AND description=:old
        """), {"code": code, "old": before[code], "new": after[code]})
    configs = dict(db.execute(sa.text("""
        SELECT code,schedule_config FROM schedule_task WHERE code IN ('realtime','macro') FOR UPDATE
    """)).all())
    old = configs[source].get("collection", {})
    if "汇率" not in old.get("datasets", []):
        return
    old["datasets"].remove("汇率")
    if not old["datasets"]:
        del configs[source]["collection"]
        db.execute(sa.text("""
            UPDATE schedule_task SET enabled=false,next_run_at=NULL WHERE code=:code
        """), {"code": source})

    dest = configs[target]
    plan = dest.get("collection")
    if not plan:
        dest["collection"] = dict(old, datasets=["汇率"])
        dest.setdefault("requests_per_minute", configs[source].get("requests_per_minute", 60))
    elif "汇率" not in plan["datasets"]:
        # 不擅自切换已有来源或把本地文件请求改为联网请求。
        online = {"auto", "chinamoney"}
        compatible_csv = (
            plan["source"] == old["source"] == "csv"
            and plan.get("markets") == old.get("markets")
            and plan.get("symbols") == old.get("symbols")
        )
        if compatible_csv or (plan["source"] in online and old["source"] in online):
            plan["datasets"].append("汇率")

    for code, config in configs.items():
        db.execute(sa.text("""
            UPDATE schedule_task SET schedule_config=:config WHERE code=:code
        """).bindparams(sa.bindparam("config", type_=sa.JSON)), {"code": code, "config": config})


def upgrade():
    _move("realtime", "macro", OLD, NEW)


def downgrade():
    _move("macro", "realtime", NEW, OLD)
