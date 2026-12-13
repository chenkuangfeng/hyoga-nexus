import assert from 'node:assert/strict'
import test from 'node:test'

import { BACKGROUND_JOB_KINDS, jobKindKey } from './jobKinds.ts'

test('background job kind metadata has unique kinds and keys', () => {
  assert.equal(new Set(BACKGROUND_JOB_KINDS.map(item => item.kind)).size, BACKGROUND_JOB_KINDS.length)
  assert.equal(new Set(BACKGROUND_JOB_KINDS.map(item => item.key)).size, BACKGROUND_JOB_KINDS.length)
})

test('unknown background job kinds use the fallback key', () => {
  assert.equal(jobKindKey('knowledge.index'), 'knowledgeIndex')
  assert.equal(jobKindKey('future.work'), 'unknown')
})
