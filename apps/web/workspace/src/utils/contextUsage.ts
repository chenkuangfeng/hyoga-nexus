/** Native 使用请求估算，Codex 使用最近一次调用实测。累计计费不代表窗口占用。 */
import type { RunEvent, RunTrajectoryRecord } from '@nexus-web/core/api/native-run-types'

export type ContextUsageLevel = 'normal' | 'warning' | 'danger'

export type ContextUsage = {
  source: 'unknown'
  windowTokens: number
  usedTokens: null
  percent: null
  level: 'normal'
} | {
  source?: 'measured' | 'estimated'
  usedTokens: number
  windowTokens: number
  /** Rounded and clamped to 0-100 for display. */
  percent: number
  level: ContextUsageLevel
}

/** Small windows compact at 75%, so warn before the runtime starts rewriting history. */
const WARNING_PERCENT = 75
const DANGER_PERCENT = 90

function integer(value: unknown, minimum: number): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= minimum ? value : null
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function levelOf(percent: number): ContextUsageLevel {
  if (percent >= DANGER_PERCENT) return 'danger'
  if (percent >= WARNING_PERCENT) return 'warning'
  return 'normal'
}

function usage(usedTokens: number | null, windowTokens: number | null): ContextUsage | null {
  if (usedTokens === null || windowTokens === null || windowTokens <= 0) return null
  const percent = Math.min(100, Math.max(0, Math.round((usedTokens / windowTokens) * 100)))
  return { usedTokens, windowTokens, percent, level: levelOf(percent) }
}

function measured(value: unknown, windowTokens: number | null): ContextUsage | null {
  if (!windowTokens) return null
  const result = usage(integer(value, 0), windowTokens)
  return result && result.percent !== null
    ? { ...result, source: 'measured' }
    : { source: 'unknown', usedTokens: null, windowTokens, percent: null, level: 'normal' }
}

/** Latest valid request estimate from the live event log, or null when none carries a window. */
export function usageFromEvents(events: readonly RunEvent[]): ContextUsage | null {
  let latest: ContextUsage | null = null
  for (const event of events) {
    if (event.event_type !== 'model.started' && event.event_type !== 'model.completed') continue
    const windowTokens = integer(event.payload.max_context_tokens, 1)
    if ('context_input_tokens' in event.payload) {
      latest = measured(event.payload.context_input_tokens, windowTokens)
      continue
    }
    const usedTokens = integer(
      event.event_type === 'model.started'
        ? event.payload.input_estimate_tokens
        : event.payload.request_input_estimate_tokens,
      0,
    )
    latest = usage(usedTokens, windowTokens) ?? latest
  }
  return latest
}

/**
 * Rebuild usage for a reloaded session from persisted model-request records. Compaction
 * operations are skipped; only assistant requests carry a context window and input estimate.
 */
export function usageFromTrajectory(records: readonly RunTrajectoryRecord[]): ContextUsage | null {
  let latest: ContextUsage | null = null
  let latestKey = ''
  for (const row of records) {
    if (row.purpose === 'context_compaction' || row.purpose === 'context_summary') continue
    const snapshot = record(row.request_snapshot)
    if (!snapshot) continue
    const windowTokens = integer(snapshot.max_context_tokens, 1)
    const response = record(row.response_snapshot)
    const derived = snapshot.runtime === 'codex' || (response && 'context_input_tokens' in response)
      ? measured(response?.context_input_tokens, windowTokens)
      : usage(integer(row.input_estimate_tokens, 0), windowTokens)
    if (!derived) continue
    const key = `${row.started_at}\u0000${String(row.sequence).padStart(12, '0')}`
    if (key >= latestKey) {
      latest = derived
      latestKey = key
    }
  }
  return latest
}
