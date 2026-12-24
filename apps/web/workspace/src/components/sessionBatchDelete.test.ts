import assert from 'node:assert/strict'
import test from 'node:test'
import {
  collectBatchUnsavedArtifacts,
  executeBatchDeleteChunks,
  isSessionBatchDeletable,
} from './sessionBatchDelete.ts'

test('isSessionBatchDeletable allows only owned non-deleting sessions', () => {
  const deleting = new Set(['s-pending'])
  assert.equal(isSessionBatchDeletable({ id: 's1', owner_user_id: 'u1', status: 'active' }, 'u1', deleting), true)
  assert.equal(isSessionBatchDeletable({ id: 's2', owner_user_id: 'u2', status: 'active' }, 'u1', deleting), false)
  assert.equal(isSessionBatchDeletable({ id: 's3', owner_user_id: 'u1', status: 'deleting' }, 'u1', deleting), false)
  assert.equal(isSessionBatchDeletable({ id: 's-pending', owner_user_id: 'u1', status: 'active' }, 'u1', deleting), false)
  assert.equal(isSessionBatchDeletable({ id: 's1', owner_user_id: 'u1', status: 'active' }, undefined, deleting), false)
})

test('collectBatchUnsavedArtifacts summarizes unsaved files with bounded concurrency', async () => {
  let savedCalls = 0
  let inFlight = 0
  let maxInFlight = 0

  const report = await collectBatchUnsavedArtifacts(
    ['s1', 's2', 's3', 's4', 's5'],
    async (offset) => {
      savedCalls += 1
      if (offset === 0) return { entries: [{ artifact_id: 'a-saved' }], more: true }
      return { entries: [{ artifact_id: 'a-saved-2' }], more: false }
    },
    async (sessionId) => {
      inFlight += 1
      maxInFlight = Math.max(maxInFlight, inFlight)
      await new Promise(resolve => setTimeout(resolve, 5))
      inFlight -= 1
      if (sessionId === 's1') {
        return [
          { id: 'a-saved', file_name: 'saved.md', source_path: '/outputs/saved.md' },
          { id: 'a-u1', file_name: 'draft.md', source_path: '/outputs/draft.md' },
          { id: 'a-u2', file_name: 'chart.png', source_path: '/outputs/chart.png' },
        ]
      }
      if (sessionId === 's2') {
        return [
          { id: 'a-old', file_name: 'summary.txt', source_path: '/outputs/summary.txt' },
          { id: 'a-saved-2', file_name: 'summary.txt', source_path: '/outputs/summary.txt' },
        ]
      }
      if (sessionId === 's3') {
        return [
          { id: 'a-u3', file_name: 'report.pdf', source_path: '/outputs/report.pdf' },
          { id: 'a-u4', file_name: 'data.csv', source_path: '/outputs/data.csv' },
          { id: 'a-u5', file_name: 'extra.json', source_path: '/outputs/extra.json' },
        ]
      }
      return []
    },
    { concurrency: 2 },
  )

  assert.equal(savedCalls, 2)
  assert.ok(maxInFlight <= 2)
  assert.equal(report.checkFailed, false)
  assert.equal(report.affectedSessions, 2)
  assert.equal(report.unsavedCount, 5)
  assert.equal(report.previewNames.length, 4)
  assert.ok(report.previewNames.includes('draft.md'))
})

test('collectBatchUnsavedArtifacts marks checkFailed when saved lookup or one session fails', async () => {
  const partial = await collectBatchUnsavedArtifacts(
    ['s1', 's2'],
    async () => ({ entries: [], more: false }),
    async (sessionId) => {
      if (sessionId === 's2') throw new Error('network')
      return [{ id: 'a1', file_name: 'notes.md', source_path: '/outputs/notes.md' }]
    },
  )
  assert.equal(partial.checkFailed, true)
  assert.equal(partial.affectedSessions, 1)
  assert.equal(partial.unsavedCount, 1)

  const overviewDown = await collectBatchUnsavedArtifacts(
    ['s1'],
    async () => { throw new Error('boom') },
    async () => [],
  )
  assert.equal(overviewDown.checkFailed, true)
  assert.equal(overviewDown.unsavedCount, 0)
})

test('executeBatchDeleteChunks splits batches at 50 and merges deleted, pending, and failed', async () => {
  const ids = Array.from({ length: 105 }, (_, i) => `s-${i}`)
  const chunks: number[] = []
  const result = await executeBatchDeleteChunks(
    'tenant-1',
    [...ids, 's-0', 's-1'],
    async (_tenantId, chunk) => {
      chunks.push(chunk.length)
      return {
        deleted: chunk.slice(0, -2),
        pending: chunk.slice(-2, -1),
        failed: chunk.slice(-1).map(id => ({ session_id: id, code: 'session_unavailable', message: 'missing' })),
      }
    },
  )

  assert.deepEqual(chunks, [50, 50, 5])
  assert.equal(result.deleted.length, 48 + 48 + 3)
  assert.equal(result.pending.length, 3)
  assert.equal(result.failed.length, 3)
})
