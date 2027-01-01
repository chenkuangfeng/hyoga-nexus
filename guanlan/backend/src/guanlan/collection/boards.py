"""公开数据按授权主体限制浏览范围。"""

from .public_catalog import DATASETS, DEFAULTS


def subjects(name, plan):
    """全目录项目不限名称，指定项目仅可读所选目标。"""
    if name not in DATASETS or plan["source"] == "csv" or name in plan.get("all_boards", []):
        return None
    scope = DATASETS[name].scope
    return plan.get("targets", {}).get(scope, DEFAULTS.get(scope))
