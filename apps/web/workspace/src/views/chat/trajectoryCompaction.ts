import type { RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'

/** Only actual requests contribute request counts and cache statistics. Old purposes remain compatible. */
export function isModelRequest(record: RunTrajectoryRecord): boolean {
  return record.purpose !== 'context_compaction'
}

export function compactionInfo(record: RunTrajectoryRecord): Record<string, unknown> {
  const result: Record<string, unknown> = {}
  for (const snapshot of [record.request_snapshot, record.response_snapshot]) {
    const value = snapshot.compaction
    if (typeof value === 'object' && value !== null && !Array.isArray(value)) Object.assign(result, value)
  }
  return result
}

/** Guard optional legacy/running data before using it as a token count. */
export function compactionNumber(info: Record<string, unknown>, key: string): number | null {
  const value = info[key]
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null
}

/** New snapshots carry a phase. Legacy strategies are inferred only when unambiguous. */
export function compactionPhaseLabel(info: Record<string, unknown>): 'tool' | 'model' | 'history' | 'unknown' {
  const phase = info.phase
  if (phase === 'tool' || phase === 'model' || phase === 'history') return phase
  return info.strategy === 'model_summary' ? 'model' : info.strategy === 'bounded_excerpts' ? 'history' : 'unknown'
}
