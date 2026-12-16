"""Native 旧导入路径。共享实现见 nexus_context.budgeting。"""
from nexus_context.budgeting import (
    effective_input_window,
    compression_threshold,
    context_margin,
    request_input_allowance,
    output_token_cap,
)

__all__ = ['effective_input_window', 'compression_threshold', 'context_margin', 'request_input_allowance', 'output_token_cap']
