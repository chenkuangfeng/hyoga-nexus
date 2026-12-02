import assert from 'node:assert/strict'
import test from 'node:test'
import { runtimeDisplayValue, runtimeStoredValue } from './runtimeBudgetUnits'

test('active duration converts minutes in both defaults and ceilings, preserving legacy seconds', () => {
  assert.equal(runtimeDisplayValue('max_seconds', 600), 10)
  assert.equal(runtimeDisplayValue('max_seconds', 120), 2)
  assert.equal(runtimeStoredValue('max_seconds', 10), 600)
  assert.equal(runtimeStoredValue('max_seconds', 15.5), 930)
  assert.equal(runtimeStoredValue('max_seconds', 0.1), 6)
  assert.equal(runtimeDisplayValue('model_timeout_seconds', 60), 60)
  assert.equal(runtimeStoredValue('max_errors', 4), 4)
  assert.equal(runtimeStoredValue('max_seconds', undefined), undefined)
  assert.equal(runtimeDisplayValue('max_seconds', null), undefined)
})
