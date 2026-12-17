/**
 * Pure state for one Native Run as shown in the workbench. No Vue or network imports, so the rules
 * (dedupe, ordering, what each status allows) are testable directly.
 *
 * The server is the source of truth. Events are an append-only log, the Run view carries the status
 * and `attention_required`, and this module only derives what to display from them.
 */
import { isRunFailureDetails, TERMINAL_RUN_STATUSES, type RunEvent, type RunStatus, type RunView } from '@nexus-web/core/api/native-run-types'

export interface RunState {
  run: RunView | null
  /** Unique by sequence, ascending. */
  events: RunEvent[]
  lastSequence: number
}

export interface ToolCallItem {
  invocationId: string
  name: string
  /** `running` until a completed or failed event arrives for the same invocation. */
  status: 'running' | 'completed' | 'failed'
  summary: string
  errorCode: string | null
}

export interface TextSegment {
  turn: number
  text: string
}

export function emptyRunState(run: RunView | null = null): RunState {
  return { run, events: [], lastSequence: 0 }
}

/**
 * Add one event if it is new. Replays and duplicates (same or lower sequence) are ignored, so an
 * event delivered twice across a reconnect never renders twice.
 */
export function appendEvent(state: RunState, event: RunEvent): RunState {
  // Live-only text has no sequence of its own: it is kept in arrival order and never moves the resume cursor.
  if (event.ephemeral) return { ...state, events: [...state.events, event] }
  if (event.sequence <= state.lastSequence) return state
  return { ...state, events: [...state.events, event], lastSequence: event.sequence }
}

/**
 * Forget live-only text. The server asks for this (`stream.resync`) when it is about to replay text the
 * client already holds, or when the channel lost some: stored events, including `message.completed`, stay.
 */
export function dropEphemeral(state: RunState): RunState {
  if (!state.events.some(event => event.ephemeral)) return state
  return { ...state, events: state.events.filter(event => !event.ephemeral) }
}

export function withRun(state: RunState, run: RunView): RunState {
  return { ...state, run }
}

/**
 * Project a terminal `run.<status>` event onto the current Run view immediately so the composer
 * unlocks as soon as the Run stops, even before the follow-up `GET /runs/{id}` reconciliation returns.
 */
export function applyTerminalEvent(state: RunState, event: RunEvent): RunState {
  const current = state.run
  if (!current || event.run_id !== current.id || !event.event_type.startsWith('run.')) return state
  const status = event.event_type.slice(4)
  if (!TERMINAL_RUN_STATUSES.has(status)) return state
  const payload = event.payload
  const errorCode = typeof payload.error_code === 'string' ? payload.error_code : current.error_code
  const errorMessage = typeof payload.error_message === 'string' ? payload.error_message : current.error_message
  const errorDetails = isRunFailureDetails(payload.error_details) ? payload.error_details : current.error_details
  return {
    ...state,
    run: {
      ...current,
      status: status as RunStatus,
      error_code: errorCode,
      error_message: errorMessage,
      error_details: errorDetails,
      attention_required: false,
    },
  }
}

/** Streamed model text grouped by turn. Each turn's deltas are joined in sequence order. */
export function assistantSegments(events: readonly RunEvent[]): TextSegment[] {
  const segments: TextSegment[] = []
  for (const event of events) {
    if (event.event_type !== 'message.delta' && event.event_type !== 'message.completed') continue
    const text = event.payload.text
    if (typeof text !== 'string') continue
    const turn = typeof event.payload.turn === 'number' ? event.payload.turn : 0
    const last = segments[segments.length - 1]
    if (event.event_type === 'message.completed') {
      // The stored whole text of the turn replaces whatever streamed text arrived for it.
      if (last && last.turn === turn) last.text = text
      else segments.push({ turn, text })
      continue
    }
    if (last && last.turn === turn) {
      last.text += text
    } else {
      segments.push({ turn, text })
    }
  }
  return segments
}

/** Tool calls in first-seen order, updated by their completed or failed events. */
export function toolCalls(events: readonly RunEvent[]): ToolCallItem[] {
  const byId = new Map<string, ToolCallItem>()
  for (const event of events) {
    const payload = event.payload
    const invocationId = typeof payload.invocation_id === 'string' ? payload.invocation_id : null
    if (!invocationId) continue
    if (event.event_type === 'tool.started') {
      if (!byId.has(invocationId)) {
        byId.set(invocationId, {
          invocationId,
          name: typeof payload.name === 'string' ? payload.name : 'tool',
          status: 'running',
          summary: '',
          errorCode: null,
        })
      }
    } else if (event.event_type === 'tool.completed' || event.event_type === 'tool.failed') {
      const item = byId.get(invocationId)
      if (item) {
        item.status = event.event_type === 'tool.completed' ? 'completed' : 'failed'
        item.summary = typeof payload.summary === 'string' ? payload.summary : ''
        item.errorCode = typeof payload.error_code === 'string' ? payload.error_code : null
      }
    }
  }
  return [...byId.values()]
}

/** Terminal Runs never show watchdog or input affordances, whatever the last event says. */
export function isTerminal(run: RunView | null): boolean {
  return run !== null && TERMINAL_RUN_STATUSES.has(run.status)
}

/** Whether the Run still needs the stream open: queued or actively executing. */
export function isActive(run: RunView | null): boolean {
  return run !== null && (run.status === 'queued' || run.status === 'running')
}

/** Recover the in-flight context phase from durable, already deduplicated Run events.
 * Matching operation ids prevent an old completion from hiding a newer operation. A new model
 * request/worker attempt or terminal event also clears stale starts after interrupted recovery.
 */
export type CompactionPhase = 'tool' | 'model' | 'history' | 'unknown'

/** Current stage, recovered from the same durable operation lifecycle as the trajectory. */
export function compactionPhase(state: RunState): CompactionPhase | null {
  if (!isActive(state.run)) return null
  const pending = new Map<string, CompactionPhase>()
  const phaseOf = (value: unknown): CompactionPhase => value === 'tool' || value === 'model' || value === 'history' ? value : 'unknown'
  for (const event of state.events) {
    if (event.run_id !== state.run?.id) continue
    const id = event.payload.operation_id
    if (event.event_type === 'context.compaction.started' && typeof id === 'string' && id) pending.set(id, phaseOf(event.payload.phase))
    else if (event.event_type === 'context.compaction.phase' && typeof id === 'string' && pending.has(id)) pending.set(id, phaseOf(event.payload.phase))
    else if (event.event_type === 'context.compaction.finished' && typeof id === 'string') pending.delete(id)
    else if (event.event_type === 'model.started' || event.event_type === 'run.started'
      || event.event_type === 'run.completed' || event.event_type === 'run.failed'
      || event.event_type === 'run.cancelled' || event.event_type === 'run.interrupted') pending.clear()
  }
  return [...pending.values()].at(-1) ?? null
}

export function isCompacting(state: RunState): boolean {
  return compactionPhase(state) !== null
}

/** The watchdog banner: only while the server reports attention and the Run has not ended. */
export function showWatchdogBanner(run: RunView | null): boolean {
  return run !== null && run.attention_required && !isTerminal(run)
}

/** Cancel is offered for every non-terminal Run; the server decides how a running Run stops. */
export function canCancel(run: RunView | null): boolean {
  return run !== null && !isTerminal(run)
}

/** Corrections are injected into a running Run only. A queued Run has not started, so it cannot take them. */
export function canSteer(run: RunView | null, events: RunEvent[] = []): boolean {
  if (!run || run.status !== 'running') return false
  if (run.runtime_type === 'codex') {
    return events.some(e => e.run_id === run.id && e.event_type === 'runtime.steer_ready')
  }
  return !run.runtime_type || run.runtime_type === 'native'
}

/** 从当前 Run 的持久事件重建回执，忽略重连时重复的排队通知。 */
export function steerReceipts(state: RunState) {
  const results = new Map<string, 'queued' | 'accepted' | 'failed'>()
  for (const e of state.events) {
    if (e.run_id !== state.run?.id || !e.event_type.startsWith('input.')) continue
    const id = e.payload.directive_id
    if (typeof id !== 'string') continue
    if (e.event_type === 'input.queued' && !results.has(id)) results.set(id, 'queued')
    if (e.event_type === 'input.injected') results.set(id, 'accepted')
    if (e.event_type === 'input.failed') results.set(id, 'failed')
  }
  const counts = { queued: 0, accepted: 0, failed: 0 }
  for (const status of results.values()) counts[status]++
  return counts
}

/** Input is answered only when the Run is waiting for it. The question itself comes from the input endpoint. */
export function needsInput(run: RunView | null): boolean {
  return run !== null && run.status === 'waiting_input'
}

/**
 * Events that can change the Run view (status, attention, input). Text and tool progress do not, so
 * they do not trigger a Run refresh.
 */
export function changesRunView(event: RunEvent): boolean {
  return event.event_type !== 'message.delta' && event.event_type !== 'tool.progress'
}

/** Error code for a failed or interrupted Run. The free-text error message is not displayed: it may contain internals. */
export function failureCode(run: RunView | null): string | null {
  if (!run || !(run.status === 'failed' || run.status === 'interrupted')) return null
  return run.error_code
}
