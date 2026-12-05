/**
 * Context-window usage for the Native composer, derived from durable Run facts.
 *
 * The window is the effective `max_context_tokens` already resolved by the platform; the used
 * amount is the request input estimate. `run_total_tokens` is cumulative billing, not context
 * occupancy, so it is deliberately ignored here.
 */
import type { RunEvent, RunTrajectoryRecord } from '@nexus-web/core/api/native-run-types'

export type ContextUsageLevel = 'normal' | 'warning' | 'danger'

export interface ContextUsage {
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

/** Latest valid request estimate from the live event log, or null when none carries a window. */
export function usageFromEvents(events: readonly RunEvent[]): ContextUsage | null {
  let latest: ContextUsage | null = null
  for (const event of events) {
    if (event.event_type !== 'model.started' && event.event_type !== 'model.completed') continue
    const windowTokens = integer(event.payload.max_context_tokens, 1)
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
    const derived = usage(integer(row.input_estimate_tokens, 0), integer(snapshot.max_context_tokens, 1))
    if (!derived) continue
    const key = `${row.started_at}\u0000${String(row.sequence).padStart(12, '0')}`
    if (key >= latestKey) {
      latest = derived
      latestKey = key
    }
  }
  return latest
}
