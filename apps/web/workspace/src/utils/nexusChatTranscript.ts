/**
 * Build the WeKnora chat rows (`usermsg` / `botmsg` inputs) from Nexus conversation messages and Run events.
 *
 * WeKnora renders one assistant row per answer, with the whole agent timeline (`agentEventStream`).
 * Nexus persists one message per model or tool step, all tagged with the Run that produced them.
 * Rows are therefore grouped by Run: each Run has one assistant row after its last user input,
 * whose timeline comes from that Run's events (`GET .../runs/{id}/events`). Without events (still
 * loading, or the read failed) the row falls back to the persisted answer text, rendered as Markdown.
 *
 * Pure module (no Vue, no network) so the grouping rules are unit tested.
 */
import { TERMINAL_RUN_STATUSES, type ConversationMessage, type KnowledgeCitation, type RunEvent } from '@nexus-web/core/api/native-run-types'
import type { WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { toAgentEventStream, usedMemoriesFromEvents, type AgentEventStreamOptions, type AgentStreamEvent,
  type UsedMemoryRef } from './nexusAgentEvents'
import { parseUtcTimestamp } from './nexusRunReplies'

export interface ChatUserRow {
  role: 'user'
  id: string
  content: string
  created_at: string
  file_refs?: WorkspaceRef[]
}

/** An accepted correction keeps its receipt ID until the durable message is loaded. */
export interface PendingSteer {
  id: string
  runId: string
  content: string
}

/** A newly submitted user turn before the Run settles and reloads persisted messages. */
export interface PendingUserMessage {
  content: string
  file_refs?: WorkspaceRef[]
}

export type PendingUserEntry = string | PendingSteer | PendingUserMessage

/** Fields read by WeKnora `botmsg`, `AgentStreamDisplay` and the prompt dock. */
export interface ChatAssistantRow {
  role: 'assistant'
  /** Stable key: the Run id (one row per Run). */
  id: string
  run_id: string | null
  assistant_message_id: string
  request_id: string
  content: string
  created_at: string
  isAgentMode: boolean
  agentEventStream: AgentStreamEvent[]
  knowledge_references: []
  /** False only for the Run still streaming or waiting; settled rows are history. */
  is_completed: boolean
  /** Status used to close the timeline (terminal Runs close open answers and cards). */
  run_status: string
  /** Memories the Run injected or read, for WeKnora's "used N memories" row (`memory.used` events). */
  used_memories: UsedMemoryRef[]
  /** Knowledge sources cited by the answer (openspec 2026-11-06-knowledge-base K1.8). */
  citations: KnowledgeCitation[]
  /** Run start timestamp (ms) derived from Run events, used for live elapsed display. */
  started_at_ms?: number
  /** Run elapsed duration (ms) derived from Run events. */
  duration_ms?: number
}

export type ChatRow = ChatUserRow | ChatAssistantRow

export interface LiveRun {
  id: string
  status: string
  events: readonly RunEvent[]
  options?: AgentEventStreamOptions
}

/** Status of a finished Run from its terminal `run.<status>` event; `completed` when none is recorded. */
export function statusFromEvents(events: readonly RunEvent[]): string {
  for (let i = events.length - 1; i >= 0; i--) {
    const type = events[i].event_type
    if (type.startsWith('run.')) {
      const status = type.slice(4)
      if (TERMINAL_RUN_STATUSES.has(status)) return status
    }
  }
  return 'completed'
}

/** Derive Run start timestamp and elapsed duration (ms) from persisted or live Run events. */
export function runTimingFromEvents(events: readonly RunEvent[]): { startedAtMs?: number; durationMs?: number } {
  let startedAtMs: number | undefined
  let queuedAtMs: number | undefined
  let firstTimedMs: number | undefined
  let terminalAtMs: number | undefined
  let lastTimedMs: number | undefined

  for (const event of events) {
    const ms = parseUtcTimestamp(event.occurred_at)
    if (!Number.isFinite(ms)) continue
    if (firstTimedMs === undefined) firstTimedMs = ms
    lastTimedMs = ms
    if (event.event_type === 'run.started' && startedAtMs === undefined) {
      startedAtMs = ms
    } else if (event.event_type === 'run.queued' && queuedAtMs === undefined) {
      queuedAtMs = ms
    } else if (event.event_type.startsWith('run.') && TERMINAL_RUN_STATUSES.has(event.event_type.slice(4))) {
      terminalAtMs = ms
    }
  }

  const start = startedAtMs ?? queuedAtMs ?? firstTimedMs
  if (start === undefined) return {}
  const end = terminalAtMs ?? lastTimedMs
  const durationMs = end !== undefined && end >= start ? end - start : undefined
  return { startedAtMs: start, durationMs }
}

function assistantRow(runId: string | null, key: string, content: string, createdAt: string,
  events: readonly RunEvent[] | undefined, status: string, live: boolean, options?: AgentEventStreamOptions,
  citations: KnowledgeCitation[] = [], persistedMessageId = ''): ChatAssistantRow {
  const stream = events ? toAgentEventStream(events, status, options) : []
  const timing = events ? runTimingFromEvents(events) : {}
  return {
    role: 'assistant',
    id: key,
    run_id: runId,
    assistant_message_id: persistedMessageId || key,
    request_id: runId ?? key,
    content,
    created_at: createdAt,
    isAgentMode: stream.length > 0,
    agentEventStream: stream,
    knowledge_references: [],
    is_completed: !live,
    run_status: status,
    used_memories: events ? usedMemoriesFromEvents(events) : [],
    citations,
    ...(timing.startedAtMs !== undefined ? { started_at_ms: timing.startedAtMs } : {}),
    ...(timing.durationMs !== undefined ? { duration_ms: timing.durationMs } : {}),
  }
}

/**
 * Group persisted messages into rows, then append not-yet-persisted user inputs and the live Run.
 *
 * - `user` messages become user rows; runtime-injected notes (role `system`) and `tool` rows are not
 *   shown on their own: tool exchanges are part of the timeline.
 * - All messages of the same Run, including mid-run steering, share one assistant row; its text is the Run's
 *   assistant messages joined, used when no timeline is available.
 * - The live Run, when not yet persisted, is appended after `pendingUsers`.
 */
export function buildChatRows(messages: readonly ConversationMessage[],
  eventsByRun: ReadonlyMap<string, readonly RunEvent[]>, pendingUsers: readonly PendingUserEntry[] = [],
  live: LiveRun | null = null, baseOptions: AgentEventStreamOptions = {}): ChatRow[] {
  const rows: ChatRow[] = []
  const lastByKey = new Map<string, number>()
  const groups = new Map<string, { texts: string[]; createdAt: string;
    citations: KnowledgeCitation[]; lastAssistantMessageId: string }>()

  for (const [index, message] of messages.entries()) {
    if (message.role !== 'user' && message.role !== 'assistant' && message.role !== 'tool') continue
    const key = message.run_id ?? message.id
    lastByKey.set(key, index)
    if (message.role === 'user') continue
    let group = groups.get(key)
    if (!group) {
      group = { texts: [], createdAt: message.created_at, citations: [], lastAssistantMessageId: '' }
      groups.set(key, group)
    }
    if (message.role === 'assistant') {
      group.lastAssistantMessageId = message.id
      if (message.content.trim()) group.texts.push(message.content)
      if (message.citations?.length) group.citations.push(...message.citations)
    }
  }

  // An adjacent input from a queued Run may arrive before the active Run ends.
  // Emit each Run's answer once, after its last relevant persisted message.
  for (const [index, message] of messages.entries()) {
    if (message.role === 'user') {
      rows.push({
        role: 'user',
        id: message.id,
        content: message.content,
        created_at: message.created_at,
        ...(message.file_refs?.length ? { file_refs: message.file_refs } : {}),
      })
    }
    const key = message.run_id ?? message.id
    if (lastByKey.get(key) !== index) continue
    const group = groups.get(key)
    const current = live?.id === message.run_id ? live : null
    const events = current?.events ?? (message.run_id ? eventsByRun.get(message.run_id) : undefined)
    const status = current?.status ?? (events ? statusFromEvents(events) : 'completed')
    const content = group?.texts.join('\n\n') ?? ''
    if (group ? !content && !events?.length : status !== 'failed' && status !== 'interrupted') continue
    const row = assistantRow(message.run_id, key, content, group?.createdAt ?? message.created_at,
      events, status, !!current && !TERMINAL_RUN_STATUSES.has(status), { ...baseOptions, ...current?.options },
      mergeCitations(group?.citations ?? []), group?.lastAssistantMessageId)
    if (group || row.agentEventStream.length) rows.push(row)
  }

  const persistedIds = new Set(messages.map(message => message.id))
  const previews = pendingUsers.flatMap((input, index): ChatUserRow[] => {
    if (typeof input === 'string') return [{ role: 'user', id: `pending-${index}`, content: input, created_at: '' }]
    if ('runId' in input) {
      if (input.runId !== live?.id || persistedIds.has(input.id)) return []
      persistedIds.add(input.id)
      return [{ role: 'user', id: input.id, content: input.content, created_at: '' }]
    }
    return [{
      role: 'user',
      id: `pending-${index}`,
      content: input.content,
      created_at: '',
      ...(input.file_refs?.length ? { file_refs: input.file_refs } : {}),
    }]
  })

  // Accepted corrections belong before the current Run's single evolving answer.
  const activeAnswerIndex = live && previews.length
    ? rows.findIndex(row => row.role === 'assistant' && row.run_id === live.id)
    : -1
  const activeAnswer = activeAnswerIndex >= 0 ? rows.splice(activeAnswerIndex, 1)[0] : undefined
  rows.push(...previews)

  if (activeAnswer) rows.push(activeAnswer)

  const persisted = live !== null && rows.some(row => row.role === 'assistant' && row.run_id === live.id)
  if (live && !persisted && (live.events.length > 0 || !TERMINAL_RUN_STATUSES.has(live.status)
    || live.status === 'failed' || live.status === 'interrupted')) {
    const row = assistantRow(live.id, live.id, '', '', live.events, live.status,
      !TERMINAL_RUN_STATUSES.has(live.status), { ...baseOptions, ...live.options })
    if (row.agentEventStream.length > 0) rows.push(row)
  }
  return rows
}

/** Citations of one answer in handle order, one entry per handle. */
export function mergeCitations(citations: readonly KnowledgeCitation[]): KnowledgeCitation[] {
  const byHandle = new Map<number, KnowledgeCitation>()
  for (const item of citations) if (!byHandle.has(item.handle)) byHandle.set(item.handle, item)
  return [...byHandle.values()].sort((a, b) => a.handle - b.handle)
}

/** Runs whose events are needed to rebuild finished answers (excluding the live Run). */
export function runsNeedingEvents(messages: readonly ConversationMessage[], loaded: ReadonlySet<string>,
  liveRunId: string | null): string[] {
  const ids: string[] = []
  for (const message of messages) {
    const id = message.run_id
    if (id && id !== liveRunId && !loaded.has(id) && !ids.includes(id)) ids.push(id)
  }
  return ids
}

/** Plain-text transcript for "copy as Markdown" (WeKnora ChatHeader menu). */
export function transcriptMarkdown(title: string, rows: readonly ChatRow[], labels: { user: string; assistant: string }): string {
  const parts = [`# ${title}`]
  for (const row of rows) {
    const text = row.role === 'assistant'
      ? (row.content || row.agentEventStream.filter(e => e.type === 'answer').map(e => (e as { content: string }).content).join('\n\n'))
      : row.content
    if (!text.trim()) continue
    parts.push(`## ${row.role === 'user' ? labels.user : labels.assistant}\n\n${text.trim()}`)
  }
  return parts.join('\n\n') + '\n'
}
