"""七组计划与探测共享来源禁用策略。"""


def allowed(db, source: str) -> bool:
    """事务内锁定来源策略，撤权与事实提交串行化。"""
    return source not in db.execute(
        "SELECT options FROM collection_sources FOR SHARE"
    ).fetchone()["options"].get("disabled", [])
