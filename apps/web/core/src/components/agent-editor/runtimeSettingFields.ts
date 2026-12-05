/** Managed runtime fields removed when an agent follows global policy. */
export const RUNTIME_BUDGET_KEYS = ['max_rounds', 'max_tokens', 'max_output_tokens', 'max_seconds',
  'model_timeout_seconds', 'max_errors', 'max_model_attempts'] as const
export const RUNTIME_BEHAVIOR_KEYS = ['model_retries', 'empty_retries', 'max_continuations',
  'retry_delay_seconds', 'max_retry_delay_seconds', 'tool_repeat_warn_at', 'tool_repeat_stop_at',
  'tool_failure_stop_at', 'tool_turn_budget_chars', 'tool_output_inline_limit', 'tool_preview_chars',
  'tool_output_page_chars', 'compact_high_ratio', 'compact_low_ratio', 'compact_threshold_tokens', 'summary_max_chars', 'compact_budget_version', 'summary_timeout_seconds'] as const
