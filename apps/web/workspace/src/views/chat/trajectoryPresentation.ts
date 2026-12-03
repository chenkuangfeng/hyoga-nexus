import { toolCallPresentation } from './trajectoryRelations'

export interface PresentedToolCall {
  id: string
  name: string
  arguments: unknown
}
export type RequestSegment =
  | { kind: 'conversation'; role: string; content: unknown }
  | { kind: 'call'; call: PresentedToolCall }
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

/** Keep conversation/call/result segments in original message order, including calls with no assistant text.
 * Result names come only from matching call IDs in this snapshot; missing IDs never imply a tool identity.
 */
export function requestSegments(snapshot: Record<string, unknown>): RequestSegment[] {
  const messages = Array.isArray(snapshot.messages) ? snapshot.messages : []
  const names = new Map<string, string>()
  for (const item of messages) {
    const message = record(item)
    for (const call of presentedToolCalls(message?.tool_calls)) if (call.id) names.set(call.id, call.name)
  }
  return messages.flatMap((item): RequestSegment[] => {
    const message = record(item)
    if (!message) return []
    if (message.role === 'tool') {
      const id = typeof message.tool_call_id === 'string' ? message.tool_call_id : ''
      return [{ kind: 'result', id, name: names.get(id) ?? '', content: readableValue(message.content) }]
    }
    const calls = presentedToolCalls(message.tool_calls)
    const content = message.content
    const hasContent = content !== '' && content !== undefined && content !== null
    const text: RequestSegment[] = hasContent || calls.length === 0
      ? [{ kind: 'conversation', role: typeof message.role === 'string' ? message.role : '', content }] : []
    return [...text, ...calls.map((call): RequestSegment => ({ kind: 'call', call }))]
  })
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
