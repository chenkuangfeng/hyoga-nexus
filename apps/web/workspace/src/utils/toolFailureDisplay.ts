import { toolFailuresEn } from '@nexus-web/core/i18n/toolFailureMessages'

export interface ToolFailureEventLike {
  type?: string
  pending?: boolean
  success?: boolean
  output?: unknown
  error?: unknown
  tool_data?: {
    summary?: unknown
    error_code?: unknown
    error?: unknown
  } | null
}

export interface ToolFailureView {
  /** Human-readable explanation for a known error code or fallback summary. */
  headline: string
  /** Raw public failure message or remaining context after stripping a leading error code. */
  detail: string
  /** Stable error code displayed as a compact badge when informative. */
  code: string
  /** True when detail exceeds inline preview budget and offers expand/collapse. */
  expandable: boolean
}

type Translate = (key: string) => string
type Exists = (key: string) => boolean

const KNOWN_CODES = new Set(Object.keys(toolFailuresEn.codes))
const SAFE_CODE_RE = /^[a-z][a-z0-9_]{0,79}$/
const INLINE_MAX_CHARS = 220
const INLINE_MAX_LINES = 3

function nonEmptyString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function isLongDetail(text: string): boolean {
  if (!text) return false
  if (text.length > INLINE_MAX_CHARS) return true
  return text.split(/\r?\n/).length > INLINE_MAX_LINES
}

function lookupCodeMessage(code: string, t: Translate, te: Exists): string {
  if (!code || !KNOWN_CODES.has(code)) return ''
  const key = `toolFailures.codes.${code}`
  return te(key) ? t(key) : ''
}

/**
 * Extract structured inline failure display data for a failed tool call.
 *
 * Returns null for non-failed or still-pending events. Safe for untrusted public
 * tool output: callers render all returned strings as plain text (never `v-html`).
 */
export function buildToolFailureView(
  event: ToolFailureEventLike | null | undefined,
  t: Translate,
  te: Exists,
): ToolFailureView | null {
  if (!event || event.pending || event.success !== false) return null

  const rawCode = nonEmptyString(event.tool_data?.error_code)
  const safeCode = SAFE_CODE_RE.test(rawCode) ? rawCode : ''
  const rawMessage = nonEmptyString(event.tool_data?.summary)
    || nonEmptyString(event.output)
    || nonEmptyString(event.tool_data?.error)
    || nonEmptyString(event.error)

  // Prefer the explicit error_code; fall back to a leading stable code token in rawMessage.
  let code = safeCode
  if (!code && rawMessage) {
    const firstToken = rawMessage.split(/[:\r\n]/, 1)[0]?.trim() ?? ''
    if (SAFE_CODE_RE.test(firstToken) && KNOWN_CODES.has(firstToken)) {
      code = firstToken
    }
  }

  const knownHeadline = lookupCodeMessage(code, t, te)

  let headline = ''
  let detail = rawMessage

  if (!rawMessage || rawMessage === code) {
    detail = ''
    headline = knownHeadline || rawCode || (te('toolFailures.unknown') ? t('toolFailures.unknown') : toolFailuresEn.unknown)
  } else if (code && (rawMessage.startsWith(`${code}:`) || rawMessage.startsWith(`${code}\n`) || rawMessage.startsWith(`${code}\r\n`))) {
    const remainder = rawMessage.slice(code.length).replace(/^[:：\s]+/, '').trim()
    if (knownHeadline) {
      headline = knownHeadline
      detail = remainder
    } else {
      detail = remainder || rawMessage
    }
  } else if (knownHeadline && rawMessage === rawCode) {
    headline = knownHeadline
    detail = ''
  }

  const badgeCode = code && headline !== code && detail !== code ? code : ''

  return {
    headline,
    detail,
    code: badgeCode,
    expandable: isLongDetail(detail),
  }
}
