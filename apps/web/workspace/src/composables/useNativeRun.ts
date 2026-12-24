/**
 * Orchestrates one Native Run in the workbench: submit, follow the event stream, refresh the Run view,
 * and perform the actions the server allows. Derived display rules live in `views/native/nativeRunState`.
 *
 * Reconnects resume from the last sequence held, so a dropped connection never replays or duplicates
 * output, and never submits the Run again.
 */
import { ref, shallowRef } from 'vue'
import {
  acknowledgeWatchdog,
  cancelRun,
  getConversation,
  resolveUnknownRun,
  getPendingInput,
  getRun,
  streamRunEvents,
  steerRun,
  submitInput,
  submitRun,
  type BlockedSession,
  type ConversationMessage,
  type PendingInput,
  type RunEvent,
  type RunView,
  type SessionView,
} from '@nexus-web/core/api/native-runs'
import {
  appendEvent,
  applyTerminalEvent,
  dropEphemeral,
  changesRunView,
  emptyRunState,
  isActive,
  isTerminal,
  needsInput,
  withRun,
  type RunState,
} from '@/views/native/nativeRunState'

/** Pause before reopening the stream while a Run is still active but the server closed the response. */
const RECONNECT_DELAY_MS = 500

function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

function sleep(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms))
}

export function useNativeRun(getTenantId: () => string | null) {
  const state = shallowRef<RunState>(emptyRunState())
  const pendingInput = ref<PendingInput | null>(null)
  const streamError = ref<string | null>(null)
  const submitting = ref(false)
  /** Set while a lost worker's Run holds the loaded session; cleared by `releaseBlocked`. */
  const blocked = ref<BlockedSession | null>(null)
  /** Metadata of the loaded session (including `agent_id` and `kind`), even when omitted from chat-only listings. */
  const sessionMeta = ref<SessionView | null>(null)
  let controller: AbortController | null = null
  // Aborting SSE does not cancel HTTP refreshes already in flight. Both must lose write access.
  let generation = 0
  let runRefresh = 0
  let inputRefresh = 0

  function isCurrent(tenantId: string, runId: string, expected: number): boolean {
    return generation === expected && getTenantId() === tenantId && state.value.run?.id === runId
  }

  function requireTenant(): string {
    const tenantId = getTenantId()
    if (!tenantId) throw new Error('No active space selected')
    return tenantId
  }

  function stopStream() {
    generation += 1
    runRefresh += 1
    inputRefresh += 1
    controller?.abort()
    controller = null
  }

  function applyRun(run: RunView) {
    state.value = withRun(state.value, run)
  }

  async function refreshRun(tenantId: string, runId: string, expected = generation) {
    const request = ++runRefresh
    const run = await getRun(tenantId, runId)
    if (isCurrent(tenantId, runId, expected) && request === runRefresh) {
      // Never let a stale in-flight GET regress a Run that already received its terminal event.
      if (isTerminal(state.value.run) && !isTerminal(run)) return
      applyRun(run)
      streamError.value = null
    }
  }

  async function refreshPendingInput(tenantId: string, runId: string, expected = generation) {
    const request = ++inputRefresh
    const pending = await getPendingInput(tenantId, runId)
    if (isCurrent(tenantId, runId, expected) && request === inputRefresh) pendingInput.value = pending
  }

  function handleEvent(tenantId: string, runId: string, expected: number, event: Parameters<typeof appendEvent>[1]) {
    if (!isCurrent(tenantId, runId, expected) || event.run_id !== runId) return
    streamError.value = null
    state.value = applyTerminalEvent(appendEvent(state.value, event), event)
    if (event.event_type === 'input.requested') {
      refreshPendingInput(tenantId, runId, expected).catch(() => { /* retain the current question */ })
    }
    if (changesRunView(event)) {
      refreshRun(tenantId, runId, expected).catch(() => { /* retain the last known view */ })
    }
  }

  /** Follow this subscription generation, reconnecting from the durable cursor after a dropped stream. */
  async function follow(tenantId: string, runId: string, signal: AbortSignal, expected: number) {
    streamError.value = null
    const current = () => !signal.aborted && isCurrent(tenantId, runId, expected)
    while (current()) {
      try {
        await streamRunEvents(tenantId, runId, {
          afterSequence: state.value.lastSequence,
          signal,
          onEvent: event => handleEvent(tenantId, runId, expected, event),
          onResync: () => { if (current()) state.value = dropEphemeral(state.value) },
          onEnd: () => { /* reconcile with the server below */ },
        })
      } catch (error) {
        if (!current()) return
        streamError.value = error instanceof Error ? error.message : String(error)
      }
      if (!current()) return
      try {
        await refreshRun(tenantId, runId, expected)
      } catch (error) {
        if (!current()) return
        streamError.value = error instanceof Error ? error.message : String(error)
        await sleep(RECONNECT_DELAY_MS)
        continue
      }
      if (!current()) return
      if (needsInput(state.value.run)) {
        try {
          await refreshPendingInput(tenantId, runId, expected)
        } catch (error) {
          if (current()) streamError.value = error instanceof Error ? error.message : String(error)
        }
        return
      }
      if (!isActive(state.value.run)) return
      await sleep(RECONNECT_DELAY_MS)
    }
  }

  function startFollowing(tenantId: string, runId: string) {
    stopStream()
    const next = new AbortController()
    controller = next
    const expected = generation
    void follow(tenantId, runId, next.signal, expected).catch(error => {
      if (isCurrent(tenantId, runId, expected)) streamError.value = error instanceof Error ? error.message : String(error)
    })
  }

  /**
   * Load a session's latest Run. An unfinished Run is followed from sequence 1, which rebuilds its
   * events from the log. Returns the persisted messages for the transcript.
   */
  async function loadSession(sessionId: string): Promise<ConversationMessage[]> {
    const tenantId = requireTenant()
    stopStream()
    pendingInput.value = null
    const expected = generation
    const page = await getConversation(tenantId, sessionId)
    if (generation !== expected || getTenantId() !== tenantId) return []
    sessionMeta.value = page.session ?? null
    blocked.value = page.blocked
    const latest = page.latest_run
    state.value = emptyRunState(latest)
    if (latest && isActive(latest)) {
      startFollowing(tenantId, latest.id)
    } else if (latest && needsInput(latest)) {
      await refreshPendingInput(tenantId, latest.id)
    }
    return page.messages
  }

  async function send(sessionId: string, message: string, files?: import("@nexus-web/core/api/workspace-files").WorkspaceRef[]): Promise<void> {
    const tenantId = requireTenant()
    submitting.value = true
    const expected = generation
    try {
      const run = await submitRun(tenantId, sessionId, message, newIdempotencyKey(), files)
      if (generation !== expected || getTenantId() !== tenantId) return
      stopStream()
      pendingInput.value = null
      state.value = emptyRunState(run)
      startFollowing(tenantId, run.id)
    } finally {
      submitting.value = false
    }
  }

  async function acknowledge(): Promise<void> {
    const run = state.value.run
    if (!run) return
    const tenantId = requireTenant()
    const expected = generation
    const updated = await acknowledgeWatchdog(tenantId, run.id)
    if (isCurrent(tenantId, run.id, expected)) applyRun(updated)
  }

  async function cancel(): Promise<void> {
    const run = state.value.run
    if (!run) return
    const tenantId = requireTenant()
    const expected = generation
    const updated = await cancelRun(tenantId, run.id)
    if (!isCurrent(tenantId, run.id, expected)) return
    stopStream()
    applyRun(updated)
    startFollowing(tenantId, run.id)
  }

  /** Queue a correction for a running Run. The text is delivered at the next round boundary. */
  async function steer(content: string): Promise<string | undefined> {
    const run = state.value.run
    if (!run) return
    return steerRun(requireTenant(), run.id, content, newIdempotencyKey())
  }

  /** Answer the question the Run is waiting for, then follow it again. */
  async function answerInput(response: string, inputRequestId?: string): Promise<void> {
    const run = state.value.run
    if (!run) return
    const tenantId = requireTenant()
    const expected = generation
    let requestId = inputRequestId || pendingInput.value?.input_request_id
    if (!requestId) {
      await refreshPendingInput(tenantId, run.id)
      requestId = pendingInput.value?.input_request_id
    }
    if (!isCurrent(tenantId, run.id, expected)) return
    if (!requestId) throw new Error('Input request is no longer pending')
    const updated = await submitInput(tenantId, run.id, requestId, response, newIdempotencyKey())
    if (!isCurrent(tenantId, run.id, expected)) return
    stopStream()
    pendingInput.value = null
    applyRun(updated)
    startFollowing(tenantId, run.id)
  }

  /** Refresh the Run and follow it again, after an out-of-band action (an approval) requeued it. */
  async function resume(): Promise<void> {
    const run = state.value.run
    if (!run) return
    const tenantId = requireTenant()
    stopStream()
    const expected = generation
    await refreshRun(tenantId, run.id, expected)
    if (isCurrent(tenantId, run.id, expected)) startFollowing(tenantId, run.id)
  }

  function dispose() {
    stopStream()
    sessionMeta.value = null
  }

  /** Release the loaded session from the interrupted Run holding it; the Run itself is not run again. */
  async function releaseBlocked(): Promise<void> {
    const current = blocked.value
    if (!current) return
    const expected = generation
    const tenantId = requireTenant()
    await resolveUnknownRun(tenantId, current.run_id)
    if (generation === expected && getTenantId() === tenantId && blocked.value === current) blocked.value = null
  }

  /** Seed durable history for a paused Run loaded from REST so resuming continues from its cursor without flashing empty. */
  function seedEvents(runId: string, events: readonly RunEvent[]) {
    if (state.value.run?.id !== runId || state.value.lastSequence > 0 || !events.length) return
    let next = state.value
    for (const event of events) {
      if (event.run_id === runId) next = appendEvent(next, event)
    }
    state.value = next
  }

  return {
    state,
    sessionMeta,
    blocked,
    releaseBlocked,
    pendingInput,
    streamError,
    submitting,
    loadSession,
    seedEvents,
    send,
    acknowledge,
    cancel,
    steer,
    answerInput,
    resume,
    dispose,
  }
}
