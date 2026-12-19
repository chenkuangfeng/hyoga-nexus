import assert from 'node:assert/strict'
import test from 'node:test'
import { draftFromForm, formForNewAgent, formFromAgent } from './nexusAgentForm'
import type { NativeDefaults, NexusAgent } from '@nexus-web/core/api/nexus-agents'

test('new agents inherit space defaults without copying runtime values', () => {
  const form = formForNewAgent(null, 'model', [])
  assert.equal(form.follow_space_runtime, true)
  const draft = draftFromForm(form, null, null, 'space')
  for (const key of ['max_rounds', 'max_tokens', 'max_seconds', 'max_output_tokens', 'compaction_threshold_percent']) assert.equal(key in draft.budgets, false)
  assert.equal('context_window_k' in draft.budgets, false)
})

test('explicit agent overrides and summary model survive saving and inheritance changes', () => {
  const base = { name: 'A', instructions: '', budgets: { max_rounds: 7, max_tokens: 0, max_seconds: 800,
    max_output_tokens: 4000, compaction_threshold_percent: 70, behavior: { tool_access: 'strict', compaction_model_profile_id: 'summary' } },
    resource_bindings: [] } as unknown as NexusAgent
  const form = formFromAgent(base)
  assert.equal(form.follow_space_runtime, false)
  assert.equal(form.summary_model_id, 'summary')
  const explicit = draftFromForm(form, base, null, 'space')
  assert.equal(explicit.budgets.max_rounds, 7)
  assert.equal(explicit.budgets.max_seconds, 800)
  assert.equal(explicit.budgets.compaction_threshold_percent, 70)
  const cleared = draftFromForm({ ...form, compaction_threshold_percent: null }, base, null, 'space')
  assert.equal('compaction_threshold_percent' in cleared.budgets, false)
  const inherited = draftFromForm({ ...form, follow_space_runtime: true }, base, null, 'space')
  for (const key of ['max_rounds', 'max_tokens', 'max_seconds', 'max_output_tokens', 'compaction_threshold_percent']) assert.equal(key in inherited.budgets, false)
  assert.equal((inherited.budgets.behavior as Record<string, unknown>).tool_access, 'strict')
  assert.equal((inherited.budgets.behavior as Record<string, unknown>).compaction_model_profile_id, 'summary')
})

test('每回合工作记忆默认开启，只在关闭时写入智能体版本', () => {
  const defaults = {
    version: 1,
    settings: { budgets: {}, behavior: { working_memory: false } },
  } as unknown as NativeDefaults
  assert.equal(formForNewAgent(defaults, 'model', []).working_memory, false)
  assert.equal(formForNewAgent(null, 'model', []).working_memory, true)

  const form = formForNewAgent(null, 'model', [])
  const off = draftFromForm({ ...form, working_memory: false }, null, null, 'space')
  assert.equal((off.budgets.behavior as Record<string, unknown>).working_memory, false)
  const on = draftFromForm({ ...form, working_memory: true }, null, defaults, 'space')
  assert.equal('working_memory' in ((on.budgets.behavior as Record<string, unknown>) || {}), false)

  const base = { name: 'A', instructions: '', budgets: { behavior: { working_memory: false } },
    resource_bindings: [] } as unknown as NexusAgent
  assert.equal(formFromAgent(base).working_memory, false)
  const explicitOn = { ...base, budgets: { behavior: { working_memory: true } } }
  assert.equal(formFromAgent(explicitOn).working_memory, true)
})
