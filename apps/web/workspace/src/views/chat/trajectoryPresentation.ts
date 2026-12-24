import { toolCallPresentation } from './trajectoryRelations'

export interface PresentedToolCall {
  id: string
  name: string
  arguments: unknown
}
export type RequestSegment =
  | { kind: 'conversation'; role: string; content: unknown }
  | { kind: 'call'; call: PresentedToolCall; result?: { content: unknown } }
  | { kind: 'result'; id: string; name: string; content: unknown }

export interface PresentedToolDefinition {
  name: string
  description: string
  parameters: unknown
  metadata: Record<string, unknown>
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null
}

/** Decode object/array text for read-only fields; preserve ordinary text and malformed JSON verbatim.
 * Scalar text is not coerced: a tool parameter that contains the string "false" stays a string.
 */
export function readableValue(value: unknown): unknown {
  if (typeof value !== 'string' || !/^[\s]*[\[{]/.test(value)) return value
  try {
    const parsed: unknown = JSON.parse(value)
    return typeof parsed === 'object' && parsed !== null ? parsed : value
  } catch { return value }
}

/** Normalize model tool calls for presentation without changing their IDs or saved snapshots. */
export function presentedToolCalls(value: unknown): PresentedToolCall[] {
  if (!Array.isArray(value)) return []
  return value.flatMap(item => {
    const call = record(item)
    if (!call || typeof call.name !== 'string') return []
    const shown = typeof call.arguments === 'string' ? toolCallPresentation(call.name, call.arguments) : null
    return [{ id: typeof call.id === 'string' ? call.id : '', name: shown?.name ?? call.name,
      arguments: readableValue(shown ? shown.arguments : call.arguments) }]
  })
}

/** Keep conversations and calls in saved order, grouping each unambiguous later result into its call.
 * Only non-empty call IDs pair results. Orphans and ambiguous IDs stay visible as standalone results;
 * the saved snapshot and model context are never rewritten by this presentation projection.
 */
export function requestSegments(snapshot: Record<string, unknown>): RequestSegment[] {
  const messages = Array.isArray(snapshot.messages) ? snapshot.messages : []
  const segments: RequestSegment[] = []
  const pending = new Map<string, Array<Extract<RequestSegment, { kind: 'call' }>>>()
  for (const item of messages) {
    const message = record(item)
    if (!message) continue
    if (message.role === 'tool') {
      const id = typeof message.tool_call_id === 'string' ? message.tool_call_id : ''
      const candidates = id ? pending.get(id) : undefined
      const content = readableValue(message.content)
      if (candidates?.length === 1) {
        candidates[0]!.result = { content }
        pending.delete(id)
      } else {
        segments.push({ kind: 'result', id, name: '', content })
      }
      continue
    }
    const calls = presentedToolCalls(message.tool_calls)
    const content = message.content
    if ((content !== '' && content !== undefined && content !== null) || calls.length === 0) {
      segments.push({ kind: 'conversation', role: typeof message.role === 'string' ? message.role : '', content })
    }
    for (const call of calls) {
      const segment: Extract<RequestSegment, { kind: 'call' }> = { kind: 'call', call }
      segments.push(segment)
      if (call.id) pending.set(call.id, [...(pending.get(call.id) ?? []), segment])
    }
  }
  return segments
}

export type RequestGroup =
  | Extract<RequestSegment, { kind: 'conversation' }>
  | Extract<RequestSegment, { kind: 'result' }>
  | { kind: 'calls'; calls: Array<Extract<RequestSegment, { kind: 'call' }>> }

/** Collapse each run of consecutive tool calls into one boxed group, keeping conversation and
 * orphan-result segments in place. Call/result pairing and saved order are untouched; this only
 * changes how the request inspector lays them out. */
export function groupRequestSegments(segments: readonly RequestSegment[]): RequestGroup[] {
  const groups: RequestGroup[] = []
  let pending: Array<Extract<RequestSegment, { kind: 'call' }>> = []
  const flush = () => {
    if (pending.length) { groups.push({ kind: 'calls', calls: pending }); pending = [] }
  }
  for (const segment of segments) {
    if (segment.kind === 'call') { pending.push(segment); continue }
    flush()
    groups.push(segment)
  }
  flush()
  return groups
}

/** Separate frozen tool definitions from message content, retaining schemas and extra metadata as fields. */
export function toolDefinitions(snapshot: Record<string, unknown>): PresentedToolDefinition[] {
  const tools = Array.isArray(snapshot.tools) ? snapshot.tools : []
  return tools.flatMap(item => {
    const tool = record(item)
    if (!tool || typeof tool.name !== 'string') return []
    return [{ name: tool.name, description: typeof tool.description === 'string' ? tool.description : '',
      parameters: tool.parameters,
      metadata: Object.fromEntries(Object.entries(tool).filter(([key]) => !['name', 'description', 'parameters'].includes(key))) }]
  })
}

const STANDARD_HTML_TAGS = new Set([
  'a', 'abbr', 'article', 'aside', 'b', 'blockquote', 'br', 'button', 'caption', 'code', 'col', 'colgroup',
  'dd', 'del', 'details', 'div', 'dl', 'dt', 'em', 'figcaption', 'figure', 'footer', 'h1', 'h2', 'h3', 'h4',
  'h5', 'h6', 'header', 'hr', 'i', 'img', 'ins', 'kbd', 'li', 'main', 'mark', 'math', 'nav', 'ol', 'p', 'pre',
  'q', 's', 'section', 'small', 'span', 'strong', 'sub', 'summary', 'sup', 'svg', 'table', 'tbody', 'td',
  'tfoot', 'th', 'thead', 'time', 'tr', 'u', 'ul',
])

const FENCE_TOGGLE_RE = /^\s*(```+|~~~+)/
const STANDALONE_XML_TAG_RE = /^<\/?([a-zA-Z][a-zA-Z0-9_:-]*)(?:\s[^<>]*)?\/?>$/
const SINGLE_LINE_XML_LEAF_RE = /^<([a-zA-Z][a-zA-Z0-9_:-]*)(?:\s[^<>]*)?>([^<]*)<\/\1>$/

function inlineCodeToken(raw: string): string {
  const runs = raw.match(/`+/g)
  const fence = '`'.repeat((runs ? Math.max(...runs.map(r => r.length)) : 0) + 1)
  const pad = raw.startsWith('`') || raw.endsWith('`') ? ' ' : ''
  return `${fence}${pad}${raw}${pad}${fence}`
}

/**
 * Prevent custom prompt/context XML fences (e.g. `<prior_conversation_transcript>`,
 * `<reference_data>`, `<user_memory>`, `<environment_context>`) from being swallowed as raw HTML
 * blocks by marked and subsequently stripped by DOMPurify, which otherwise collapses all newlines
 * inside the block into a single paragraph. Display-only; saved snapshots stay untouched.
 */
export function prepareTrajectoryMarkdown(text: string): string {
  if (!text || !text.includes('<')) return text
  const lines = text.split('\n')
  const out: string[] = []
  let activeFence = ''

  for (const line of lines) {
    const fenceMatch = FENCE_TOGGLE_RE.exec(line)
    if (fenceMatch) {
      const marker = fenceMatch[1]
      if (!activeFence) {
        activeFence = marker[0]
      } else if (marker[0] === activeFence) {
        activeFence = ''
      }
      out.push(line)
      continue
    }
    if (activeFence) {
      out.push(line)
      continue
    }

    const trimmed = line.trim()
    const standalone = STANDALONE_XML_TAG_RE.exec(trimmed)
    if (standalone && !STANDARD_HTML_TAGS.has(standalone[1].toLowerCase())) {
      if (out.length && out[out.length - 1] !== '') out.push('')
      out.push(inlineCodeToken(trimmed))
      out.push('')
      continue
    }

    const leaf = SINGLE_LINE_XML_LEAF_RE.exec(trimmed)
    if (leaf && !STANDARD_HTML_TAGS.has(leaf[1].toLowerCase())) {
      out.push(inlineCodeToken(trimmed))
      continue
    }

    out.push(line)
  }

  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
