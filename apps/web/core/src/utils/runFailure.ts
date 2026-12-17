import { runtimeFailuresEn } from '../i18n/runtimeFailureMessages'

type Translate = (key: string, values?: Record<string, string | number>) => string
const reasons = new Set(Object.keys(runtimeFailuresEn.reasons))
const errors = new Set(Object.keys(runtimeFailuresEn.errors))
/** Explain only known classifications and finite counters; ignore legacy free-text messages and unknown details. */
export function describeRunFailure(code: string, details: unknown, t: Translate): string {
  const safeCode = /^[a-z][a-z0-9_]{0,79}$/.test(code) ? code : 'unknown_error'
  const data = typeof details === 'object' && details !== null ? details as Record<string, unknown> : {}
  const reason = typeof data.reason === 'string' && reasons.has(data.reason) ? data.reason : ''
  const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0
  const used = finite(data.used) ? data.used : undefined, limit = finite(data.limit) ? data.limit : undefined
  const needsCounts = reason !== 'model_timeout' && !reason.startsWith('worker_') && !reason.startsWith('codex_')
  let message: string
  if (reason && (!needsCounts || (used !== undefined && limit !== undefined))
    && (reason !== 'model_timeout' || limit !== undefined)) {
    const minutes = reason === 'max_seconds'
    const number = (value: number | undefined) => value === undefined ? '' : Number((value / (minutes ? 60 : 1)).toFixed(2))
    message = t(`runtimeFailures.reasons.${reason}`, { used: number(used), limit: number(limit) })
  } else message = t(errors.has(safeCode) ? `runtimeFailures.errors.${safeCode}` : 'runtimeFailures.unknown')
  if (reason === 'codex_process_exited' || reason === 'codex_stream_closed') {
    if (typeof data.phase === 'string' && ['initialize', 'thread', 'turn_start', 'turn'].includes(data.phase)) {
      message += ' ' + t(`runtimeFailures.codex.${data.phase}`)
    }
    if (typeof data.exit_code === 'number' && Number.isInteger(data.exit_code)
      && data.exit_code >= -2147483648 && data.exit_code <= 4294967295) {
      message += ' ' + t('runtimeFailures.codex.exit', { code: data.exit_code })
    }
    if (typeof data.diagnostic === 'string' && ['configuration', 'permission', 'disk_full', 'line_limit'].includes(data.diagnostic)) {
      message += ' ' + t(`runtimeFailures.codex.${data.diagnostic}`)
    }
  }
  return `${message} (${t('runtimeFailures.code', { code: safeCode })})`
}
