import assert from 'node:assert/strict'
import test from 'node:test'
import { draftFromForm, formForNewAgent, formFromAgent } from './nexusAgentForm'
import type { NexusAgent } from '@nexus-web/core/api/nexus-agents'

test('new agents inherit space defaults without copying runtime values', () => {
  const form = formForNewAgent(null, 'model', [])
  assert.equal(form.follow_space_runtime, true)
  const draft = draftFromForm(form, null, null, 'space')
  for (const key of ['max_rounds', 'max_tokens', 'max_seconds', 'max_output_tokens']) assert.equal(key in draft.budgets, false)
  assert.equal('context_window_k' in draft.budgets, false)
})

test('four explicit agent overrides and summary model survive saving and inheritance changes', () => {
  const base = { name: 'A', instructions: '', budgets: { max_rounds: 7, max_tokens: 0, max_seconds: 800,
    max_output_tokens: 4000, behavior: { tool_access: 'strict', compaction_model_profile_version_id: 'summary' } },
    resource_bindings: [] } as unknown as NexusAgent
  const form = formFromAgent(base)
  assert.equal(form.follow_space_runtime, false)
  assert.equal(form.summary_model_id, 'summary')
  const explicit = draftFromForm(form, base, null, 'space')
  assert.equal(explicit.budgets.max_rounds, 7)
  assert.equal(explicit.budgets.max_seconds, 800)
  const inherited = draftFromForm({ ...form, follow_space_runtime: true }, base, null, 'space')
  for (const key of ['max_rounds', 'max_tokens', 'max_seconds', 'max_output_tokens']) assert.equal(key in inherited.budgets, false)
  assert.equal((inherited.budgets.behavior as Record<string, unknown>).tool_access, 'strict')
  assert.equal((inherited.budgets.behavior as Record<string, unknown>).compaction_model_profile_version_id, 'summary')
})
