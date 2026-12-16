"""Native 旧导入路径。共享实现见 nexus_context.summary_text。"""
from nexus_context.summary_text import (
    SUMMARY_PREFIX,
    clean,
    bounded,
    is_summary,
    record,
    HistoryProjection,
    project_history,
    summary_source,
    fallback_projection,
    fallback_handoff,
)

__all__ = ['SUMMARY_PREFIX', 'clean', 'bounded', 'is_summary', 'record', 'HistoryProjection', 'project_history', 'summary_source', 'fallback_projection', 'fallback_handoff']
