"""移除快照授权和未完成任务，保留历史表和其他板块范围。"""

import json

from alembic import op
from sqlalchemy import text

revision = "051"
down_revision = "050"

_RETIRED = {"同花顺行业快照", "同花顺概念快照"}


def clean(selection):
    """只收窄旧配置，成员与日线共享的板块目标保持不变。"""
    names = [name for name in selection["datasets"] if name not in _RETIRED]
    if not names:
        return None
    result = dict(selection, datasets=names)
    if "all_boards" in result:
        result["all_boards"] = [name for name in result["all_boards"] if name in names]
    if "rules" in result:
        result["rules"] = {k: v for k, v in result["rules"].items() if k in names}
    return result


def upgrade():
    """成员沿用 boards 执行器，新调度按基础数据分片。"""
    db = op.get_bind()
    changed = False
    for code, config in db.execute(
        text(
            "SELECT code,schedule_config FROM schedule_task WHERE code='boards' AND schedule_config ? 'collection' FOR UPDATE"
        )
    ).all():
        old = config.get("collection")
        if not old:
            continue
        if set(old.get("datasets", [])) & {"同花顺个股行业", "同花顺个股概念"}:
            changed = True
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
        revision=revision+1 WHERE (:changed AND code IN ('base','capital','close'))
        OR revisions ?| CAST(:removed AS text[])"""),
        {"removed": sorted(_RETIRED), "changed": changed},
    )
    db.execute(
        text("""UPDATE job SET state='cancelled',generation=generation+1,lease_until=NULL,
        finished_at=now(),error='scope_changed' WHERE state IN ('queued','running')
        AND ((payload->'selection'->'datasets') ?| CAST(:removed AS text[]) OR (payload->>'plan_code'='capital' AND (payload->'selection'->'datasets') ?| ARRAY['同花顺个股行业','同花顺个股概念']))"""),
        {"removed": sorted(_RETIRED)},
    )


def downgrade():
    """不自动重新授权已停用的来源。"""
