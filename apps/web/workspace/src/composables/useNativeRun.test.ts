import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import * as vue from 'vue'
import * as nativeRunState from '../views/native/nativeRunState.ts'
import type { RunEvent, RunView } from '@nexus-web/core/api/native-run-types'
import type { useNativeRun as UseNativeRun } from './useNativeRun.ts'

const source = readFileSync(new URL('./useNativeRun.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText

function makeRun(overrides: Partial<RunView> = {}): RunView {
  return {
    id: 'run-1',
    tenant_id: 'tenant-1',
    session_id: 'session-1',
    principal_id: 'user-1',
    status: 'running',
    attempt: 1,
    error_code: null,
    error_message: null,
    created_at: '2026-12-01T00:00:00Z',
    started_at: null,
    ended_at: null,
    queue_position: null,
    attention_required: false,
    ...overrides,
  }
}

function makeEvent(sequence: number, eventType: string, payload: Record<string, unknown> = {}): RunEvent {
  return {
    event_id: `ev-${sequence}`,
    run_id: 'run-1',
    sequence,
    event_type: eventType,
    schema_version: 1,
    payload,
    occurred_at: '2026-12-01T00:00:00Z',
  }
}

function loadComposable(apiOverrides: Record<string, unknown>) {
  const modules: Record<string, unknown> = {
    vue,
    '@/views/native/nativeRunState': nativeRunState,
    '@nexus-web/core/api/native-runs': {
      acknowledgeWatchdog: async () => makeRun(),
      cancelRun: async () => makeRun({ status: 'cancelled' }),
      getConversation: async () => ({ messages: [], latest_run: null, blocked: null }),
      resolveUnknownRun: async () => {},
      getPendingInput: async () => null,
      getRun: async () => makeRun(),
      streamRunEvents: async () => {},
      steerRun: async () => {},
      submitInput: async () => makeRun({ status: 'queued' }),
      submitRun: async () => makeRun({ status: 'queued' }),
      ...apiOverrides,
    },
  }
  const exports: { useNativeRun?: typeof UseNativeRun } = {}
  vm.runInNewContext(compiled, {
    exports,
    console,
    crypto,
    setTimeout,
    clearTimeout,
    AbortController,
    require: (id: string) => {
      assert.ok(id in modules, `unexpected import ${id}`)
      return modules[id]
    },
  })
  return exports.useNativeRun!
}

test('answerInput submits with explicit pendingId even before pendingInput is fetched and keeps following queued Run', async () => {
  let runStatus: RunView['status'] = 'waiting_input'
  let streamPasses = 0
  const submitted: Array<{ requestId: string; response: string }> = []

  const useNativeRun = loadComposable({
    getConversation: async () => ({
      messages: [],
      latest_run: makeRun({ status: 'waiting_input' }),
      blocked: null,
    }),
    getPendingInput: async () => null,
    submitInput: async (_t: string, _r: string, requestId: string, response: string) => {
      submitted.push({ requestId, response })
      runStatus = 'queued'
      return makeRun({ status: 'queued' })
    },
    streamRunEvents: async (_t: string, _r: string, opts: {
      onEvent: (event: RunEvent) => void
    }) => {
      streamPasses += 1
      if (streamPasses === 1) {
        opts.onEvent(makeEvent(3, 'input.received', { input_request_id: 'req-1' }))
        return
      }
      runStatus = 'completed'
      opts.onEvent(makeEvent(4, 'run.started'))
      opts.onEvent(makeEvent(5, 'message.completed', { turn: 2, text: 'Resumed answer' }))
      opts.onEvent(makeEvent(6, 'run.completed'))
    },
    getRun: async () => makeRun({ status: runStatus }),
  })

  const composable = useNativeRun(() => 'tenant-1')
  await composable.loadSession('session-1')
  await composable.answerInput('A shares', 'req-1')

  // Allow follow() reconnect loop (RECONNECT_DELAY_MS = 500ms) to finish pass 2.
  const deadline = Date.now() + 3000
  while (Date.now() < deadline && composable.state.value.run?.status !== 'completed') {
    await new Promise(resolve => setTimeout(resolve, 25))
  }

  assert.deepEqual(submitted, [{ requestId: 'req-1', response: 'A shares' }])
  assert.equal(streamPasses, 2)
  assert.equal(composable.state.value.run?.status, 'completed')
  assert.equal(composable.state.value.events.at(-1)?.event_type, 'run.completed')
  composable.dispose()
})

test('answerInput throws instead of silently returning when no input request is pending', async () => {
  const useNativeRun = loadComposable({
    getConversation: async () => ({
      messages: [],
      latest_run: makeRun({ status: 'waiting_input' }),
      blocked: null,
    }),
    getPendingInput: async () => null,
  })

  const composable = useNativeRun(() => 'tenant-1')
  await composable.loadSession('session-1')
  await assert.rejects(() => composable.answerInput('A shares'), /Input request is no longer pending/)
  composable.dispose()
})

test('terminal run.failed event unlocks immediately and allows starting a follow-up Run', async () => {
  let activeStreamResolve: (() => void) | null = null
  const submitted: string[] = []
  let runCounter = 0

  const useNativeRun = loadComposable({
    submitRun: async (_t: string, _s: string, message: string) => {
      submitted.push(message)
      runCounter += 1
      return makeRun({ id: `run-${runCounter}`, status: 'running' })
    },
    getRun: async (_t: string, runId: string) => {
      if (runId === 'run-1') throw new Error('temporary refresh failure')
      return makeRun({ id: runId, status: 'completed' })
    },
    streamRunEvents: async (_t: string, runId: string, opts: { onEvent: (event: RunEvent) => void }) => {
      if (runId === 'run-1') {
        opts.onEvent({
          ...makeEvent(2, 'run.failed', {
            status: 'failed',
            error_code: 'budget_exhausted',
            error_details: { reason: 'max_errors', used: 10, limit: 10 },
          }),
          run_id: 'run-1',
        })
        await new Promise<void>(resolve => { activeStreamResolve = resolve })
        return
      }
      opts.onEvent({ ...makeEvent(1, 'run.completed', { status: 'completed' }), run_id: runId })
    },
  })

  const composable = useNativeRun(() => 'tenant-1')
  await composable.send('session-1', 'first try')
  // Even before the SSE response closes or GET /runs succeeds, the failed event marks the Run terminal.
  assert.equal(composable.state.value.run?.status, 'failed')
  assert.equal(composable.state.value.run?.error_code, 'budget_exhausted')
  assert.equal(nativeRunState.isActive(composable.state.value.run), false)

  await composable.send('session-1', 'continue')
  activeStreamResolve?.()
  const deadline = Date.now() + 2000
  while (Date.now() < deadline && composable.state.value.run?.status !== 'completed') {
    await new Promise(resolve => setTimeout(resolve, 20))
  }
  assert.deepEqual(submitted, ['first try', 'continue'])
  assert.equal(composable.state.value.run?.id, 'run-2')
  assert.equal(composable.state.value.run?.status, 'completed')
  composable.dispose()
})
