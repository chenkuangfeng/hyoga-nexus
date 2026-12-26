"""按优先顺序注册已核验的日线入口，列表外不参与自动切换。"""

from .contracts import Source
from .providers import tencent


def daily_sources() -> tuple[Source, ...]:
    """每个任务固定一份已验证市场和入口顺序。"""
    return (
        Source(
            "tencent", "tencent", frozenset({"SH", "SZ", "BJ", "HK"}), tencent.primary
        ),
        Source(
            "tencent_web", "tencent", frozenset({"SH", "SZ", "HK"}), tencent.secondary
        ),
    )
