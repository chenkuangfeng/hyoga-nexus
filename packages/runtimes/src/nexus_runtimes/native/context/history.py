"""Native 旧导入路径。共享实现见 nexus_context.history。"""
from nexus_context.history import (
    is_user_boundary,
    compact_history,
    resolve_incomplete_exchanges,
)

__all__ = ['is_user_boundary', 'compact_history', 'resolve_incomplete_exchanges']
