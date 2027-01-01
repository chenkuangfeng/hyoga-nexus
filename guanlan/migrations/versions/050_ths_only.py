"""撤销已下线板块的授权，保留独立历史表和无关任务。"""

import json

from alembic import op
from sqlalchemy import text

revision = "050"
down_revision = "049"

_RETIRED = {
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
}


def clean(selection):
    """不跨平台猜测同名映射。旧板块股票池撤销该项，避免退回默认范围。"""
    rules = selection.get("rules", {})

    def active(name):
        rule = rules.get(name, {})
        if rule.get("scope") == "board" and rule.get("kind", "行业成员") in _RETIRED:
            return False
        source = rule.get("source") or selection.get("source")
        return name not in _RETIRED and (
            not name.startswith("同花顺") or source in ("auto", "ths")
        )

    names = [ds for ds in selection["datasets"] if active(ds)]
    if not names:
        return None
    result = dict(selection, datasets=names)
    result.pop("all_members", None)
    if "all_boards" in result:
        result["all_boards"] = [ds for ds in result["all_boards"] if ds in names]
    if "targets" in result:
        result["targets"] = {
            k: v
            for k, v in result["targets"].items()
            if k not in ("industry", "concept")
        }
    if rules:
        kept = {ds: dict(rule) for ds, rule in rules.items() if ds in names}
        for rule in kept.values():
            if rule.get("kind") in _RETIRED:
                rule.pop("kind")
        result["rules"] = kept
    return result


def upgrade():
    """失效的授权不继续执行。计划下次保存须基于新修订号。"""
    from guanlan.collection.tables import create_table_ddl

    op.execute(create_table_ddl("同花顺个股行业"))
    db = op.get_bind()
    changed = False
    for code, config in db.execute(
        text(
            "SELECT code,schedule_config FROM schedule_task WHERE schedule_config ? 'collection' FOR UPDATE"
        )
    ).all():
        old = config.get("collection")
        if not old:
            continue
        new = clean(old)
        if new == old:
            continue
        changed = True
        if new:
            config["collection"] = new
        else:
            config.pop("collection")
        db.execute(
            text("""UPDATE schedule_task SET schedule_config=CAST(:config AS jsonb),
            enabled=enabled AND :keep, next_run_at=CASE WHEN :keep THEN next_run_at END,
            updated_at=now() WHERE code=:code"""),
            {"config": json.dumps(config), "keep": bool(new), "code": code},
        )
    db.execute(
        text("""UPDATE collection_plan SET revisions=revisions-CAST(:removed AS text[]),
        revision=revision+1 WHERE :changed OR revisions ?| CAST(:removed AS text[])"""),
        {"removed": sorted(_RETIRED), "changed": changed},
    )
    db.execute(
        text("""UPDATE job SET state='cancelled',generation=generation+1,lease_until=NULL,
        finished_at=now(),error='scope_changed' WHERE state IN ('queued','running')
        AND (payload->'selection'->'datasets') ?| CAST(:removed AS text[])"""),
        {"removed": sorted(_RETIRED)},
    )


def downgrade():
    """不自动重新授权已停用的来源。"""
