import type { RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'

export interface ToolResultDelivery {
  record: RunTrajectoryRecord
  content: string
  estimatedTokens: number
}

/** New snapshots retain the protocol-normalized total, including additive cache input.
 * Legacy snapshots can only expose the recorded input/output subtotal; never infer cache semantics.
 */
export function requestTokens(record: RunTrajectoryRecord): number | null {
  const total: unknown = record.response_snapshot.total_tokens
  return typeof total === 'number' && Number.isSafeInteger(total) && total >= 0 ? total : null
}

/** Estimate only the sent result text, never a provider-billed allocation of request usage.
 * CJK characters are counted individually; other text uses a conservative four-char heuristic.
 */
export function estimateResultTokens(content: string): number {
  const cjk = content.match(/[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]/gu)?.length ?? 0
  return cjk + Math.ceil((Array.from(content).length - cjk) / 4)
}

/** Find actual subsequent request snapshots carrying this call's result, including retries.
 * IDs are scoped to a Run. Missing legacy IDs and mere timestamp proximity are not evidence.
 * A failed/running request is a send attempt, not evidence that the model consumed the result.
 */
export function toolResultDeliveries(
  records: readonly RunTrajectoryRecord[], origin: RunTrajectoryRecord, callId: string,
): ToolResultDelivery[] {
  return records
    .filter(record => record.run_id === origin.run_id && record.sequence > origin.sequence)
    .slice().sort((a, b) => a.sequence - b.sequence)
    .flatMap(record => {
      const messages: unknown = record.request_snapshot.messages
      if (!Array.isArray(messages)) return []
      const content = messages.flatMap((value: unknown) => {
        if (typeof value !== 'object' || value === null) return []
        const message = value as Record<string, unknown>
        return message.role === 'tool' && message.tool_call_id === callId && typeof message.content === 'string'
          ? [message.content] : []
      })
      // One result per call is expected. Malformed duplicate entries do not multiply request usage.
      return content.length ? [{ record, content: content.join('\n'), estimatedTokens: estimateResultTokens(content.join('\n')) }] : []
    })
}
