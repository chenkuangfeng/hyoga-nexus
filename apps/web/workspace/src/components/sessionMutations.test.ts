import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { fixture, flush } from '@nexus-web/core/test-utils/vueFixture'

function setup(t: Parameters<typeof fixture>[0], responses: Array<boolean | { status: number; error?: { code: string } }>) {
  const f = fixture(t)
  const changes: unknown[] = []
  let calls = 0
  const api = f.evaluate(readFileSync(new URL('./sessionMutations.ts', import.meta.url), 'utf8'), {
    '@nexus-web/core/api/chat/index': {},
    '@nexus-web/core/api/native-runs': {
      isRecord: (value: unknown) => value !== null && typeof value === 'object' && !Array.isArray(value),
      deleteSession: async () => {
        calls += 1
        const value = responses.shift()
        if (typeof value !== 'boolean') throw value
        return value
      },
    },
  })
  f.window.addEventListener(api.SESSION_MUTATION_EVENT, (event: Event) => {
    changes.push((event as CustomEvent).detail)
  })
  return { api, changes, calls: () => calls }
}

test('accepted deletion keeps the row until cleanup completes', async t => {
  const s = setup(t, [false, true])
  const result = s.api.removeNativeSession('tenant', 'session')
  await flush()
  assert.equal(s.calls(), 1)
  assert.equal(s.changes.length, 0)
  t.mock.timers.tick(1000)
  await flush()
  assert.equal(await result, true)
  assert.equal(s.changes.length, 1)
  assert.equal((s.changes[0] as { removed: boolean }).removed, true)
})

test('generic 404 and transient failures do not claim file cleanup succeeded', async t => {
  const s = setup(t, [false, { status: 404, error: { code: 'not_found' } },
    { status: 503 }, { status: 404, error: { code: 'session_unavailable' } }])
  const result = s.api.removeNativeSession('tenant', 'session')
  await flush()
  for (let step = 0; step < 2; step += 1) {
    t.mock.timers.tick(1000)
    await flush()
    assert.equal(s.changes.length, 0)
  }
  t.mock.timers.tick(1000)
  await flush()
  assert.equal(await result, true)
  assert.equal(s.calls(), 4)
  assert.equal(s.changes.length, 1)
})

test('missing conversation before acceptance is not reported as a completed deletion', async t => {
  const s = setup(t, [{ status: 404, error: { code: 'session_unavailable' } }])
  await assert.rejects(s.api.removeNativeSession('tenant', 'session'), (error: unknown) => (
    typeof error === 'object' && error !== null && 'status' in error && error.status === 404
  ))
  assert.equal(s.changes.length, 0)
})

test('revoked access stops polling without announcing deletion success', async t => {
  const s = setup(t, [false, { status: 403 }])
  const result = assert.rejects(s.api.removeNativeSession('tenant', 'session'), (error: unknown) => (
    typeof error === 'object' && error !== null && 'status' in error && error.status === 403
  ))
  await flush()
  t.mock.timers.tick(1000)
  await result
  assert.equal(s.calls(), 2)
  assert.equal(s.changes.length, 0)
})
