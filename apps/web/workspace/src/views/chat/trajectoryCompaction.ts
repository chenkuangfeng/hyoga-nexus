import type { RunContextStatus, RunEvent, RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'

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

/** 只显示当前 Run 的来源数量和已确认序号，不回显来源正文或线程 ID。 */
export function contextStatus(runId: string, events: readonly RunEvent[]): RunContextStatus {
  const status: RunContextStatus = { sourceCount: null, rebuilt: false, confirmedSequence: null }
  for (const event of events) {
    if (event.run_id !== runId) continue
    if (event.event_type === 'context.assembled' && Array.isArray(event.payload.blocks)) {
      status.sourceCount = event.payload.blocks.length
    } else if (event.event_type === 'runtime.thread_restarted') {
      status.rebuilt = true
      status.confirmedSequence = null
    } else if (event.event_type === 'runtime.thread_synced') {
      status.confirmedSequence = compactionNumber(event.payload, 'sequence')
    }
  }
  return status
}

/** 使用固定类别，忽略未知插件标识、无效数量和无权查看的来源。 */
export function contextSourceRows(record: RunTrajectoryRecord) {
  const counts = record.context_sources
  if (!counts || typeof counts !== 'object' || Array.isArray(counts)) return []
  return ['agent', 'channel', 'memory', 'skills', 'knowledge', 'session', 'plugin'].flatMap(key => {
    const count = compactionNumber(counts, key)
    return count ? [{ key, count }] : []
  })
}
