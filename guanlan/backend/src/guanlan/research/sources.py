"""分组计划与探测共享来源禁用策略。"""

from ..collection.public_catalog import DATASETS


def allowed(db, source: str, dataset: str | None = None) -> bool:
    """事务内锁定来源策略。经 SDK 间接调用时也遵守已登记上游的停用开关。"""
    disabled = (
        db.execute("SELECT options FROM collection_sources FOR SHARE")
        .fetchone()["options"]
        .get("disabled", [])
    )
    if source == "ths" and dataset in ("行业日线", "概念日线") and "akshare" in disabled:
        return False
    if source in disabled:
        return False
    if source == "akshare" and dataset in DATASETS:
        fn = DATASETS[dataset].function
        if fn.endswith("_cninfo"):
            return "cninfo" not in disabled
        if fn.endswith("_csindex"):
            return "csindex" not in disabled
        if fn.endswith("_em") or dataset in {
            "转债正股比价",
            "转债价值序列",
            "全市场资金流",
            "行业资金历史",
            "概念资金历史",
        }:
            return "eastmoney" not in disabled
    return True
