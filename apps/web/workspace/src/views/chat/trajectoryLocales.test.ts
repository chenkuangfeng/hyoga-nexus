import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'

const keys = ['compaction_summary_output_incomplete', 'compaction_summary_snapshot_stale', 'compaction_checkpoint_not_saved', 'compaction_source_records', 'compaction_complete_records', 'compaction_partial_records', 'compaction_omitted_records', 'compaction_summary_attempts', 'compaction_summary_target_tokens', 'compaction_summary_output_tokens', 'compaction_summary_cooldown', 'compaction_summary_probe_in_progress', 'phase_tool','phase_model','phase_history','phase_unknown','toolPruneHint','modelSummaryHint','historyExcerptHint','compaction_hermes_tool_prune','compaction_summary_not_smaller','compaction_summary_above_budget','compaction_summary_output_too_large','compaction_protected_context_above_budget','compaction_summary_result_tokens','compaction_summary_acceptance_tokens','compaction_protected_tokens','compaction_tool_results_changed','summaryDiscarded',"contextCompaction", "summaryRequest", "compactionRunning", "compactionFailed", "compactionCompleted", "compaction_tokens_before", "compaction_tokens_after", "compaction_trigger_tokens", "compaction_target_tokens", "compaction_omitted_messages", "compactionReason", "compactionStrategy", "compactionEstimateHint", "compactionDegraded", "compactionUnchanged", "compactionResult", "compaction_threshold", "compaction_provider_overflow", "compaction_input_budget", "compaction_model_summary", "compaction_bounded_excerpts", "compaction_tool_trim_and_excerpts", "compaction_no_older_exchange", "compaction_summary_budget_insufficient", "compaction_summary_input_exceeds_window", "compaction_compaction_model_unavailable", "compaction_model_timeout", "compaction_model_response_unusable", "compaction_model_context_exceeded", 'toolCalls', 'returnedResult', 'systemRole', 'developerRole', 'unknownRole', 'parameterDefinition', 'emptyMessages', 'emptyToolCalls', 'emptyDefinitions', 'requestInfo', 'responseInfo', 'toolCallContent', 'requestUnavailable', 'artifacts', 'requests', 'resultEstimateShort', 'resultEstimate', 'resultCarried', 'resultSending', 'resultSendFailed',
  'resultPending', 'resultNotObserved', 'originRequest', 'resultRequest', 'toolUsageHint', 'requestUsageHint', 'legacyUsageSubtotal']

test('tool result relationship and cost labels exist in all six locales', () => {
  for (const locale of ['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'ru-RU']) {
    const source = readFileSync(new URL(`../../../../core/src/i18n/locales/${locale}.ts`, import.meta.url), 'utf8')
    const trajectory = source.split('    trajectory: {')[1]?.split('    placeholder:')[0] ?? ''
    for (const key of keys) assert.match(trajectory, new RegExp(`\\b${key}:`), `${locale}: ${key}`)
  }
})
