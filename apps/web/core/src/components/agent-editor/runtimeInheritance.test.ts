import assert from 'node:assert/strict'
import test from 'node:test'
import { draftFromForm, formForNewAgent, formFromAgent } from './nexusAgentForm'
import type { NexusAgent } from '../../api/nexus-agents'
const base: NexusAgent = {
  id: 'a', tenant_id: 't', name: 'Agent', description: '', status: 'published', instructions: 'Help', runtime_type: 'native',
  model_profile_version_id: 'm', budgets: { max_seconds: 600, max_errors: 10, max_model_attempts: 80,
    max_tokens: 0, behavior: { model_retries: 3, tool_access: 'strict', tool_repeat_stop_at: 10, compact_threshold_tokens: 10000 } },
  resource_bindings: [], published_version_id: 'v', version_counter: 1, created_at: '', updated_at: '',
}
test('new agents inherit managed defaults instead of copying them into a version', () => {
  const defaults = { version: 1, settings: { budgets: { max_seconds: 900, max_rounds: 50 }, behavior: { model_retries: 4, project_name: 'X' } } }
  const form = formForNewAgent(defaults, 'm', [])
  assert.equal(form.follow_global_runtime, true)
  assert.equal(form.max_run_seconds, 900)
  const draft = draftFromForm(form, null, defaults, 't')
  for (const key of ['max_seconds', 'max_rounds', 'max_tokens', 'max_errors', 'max_model_attempts']) assert.equal(key in draft.budgets, false)
  assert.deepEqual(draft.budgets.behavior, { project_name: 'X' })
})
test('existing explicit budgets remain editable and inheritance removes only managed runtime settings', () => {
  const form = formFromAgent(base)
  assert.equal(form.follow_global_runtime, false)
  assert.equal(form.max_run_seconds, 600)
  const explicit = draftFromForm({ ...form, max_run_seconds: 800, max_tool_errors: 12, max_model_attempts: 90, model_retries: 4 }, base, null, 't')
  assert.equal(explicit.budgets.max_seconds, 800)
  assert.equal(explicit.budgets.max_errors, 12)
  assert.equal(explicit.budgets.max_model_attempts, 90)
  assert.equal((explicit.budgets.behavior as Record<string, unknown>).model_retries, 4)
  assert.equal((explicit.budgets.behavior as Record<string, unknown>).compact_threshold_tokens, 10000)
  const inherited = draftFromForm({ ...form, follow_global_runtime: true }, base, null, 't')
  assert.equal('max_seconds' in inherited.budgets, false)
  assert.equal('max_tokens' in inherited.budgets, false)
  assert.deepEqual(inherited.budgets.behavior, { tool_access: 'strict' })
  assert.equal(inherited.model_profile_version_id, 'm')
})

test('editing a legacy agent does not materialize previously absent timeout, error or retry overrides', () => {
  const legacy = { ...base, budgets: { max_rounds: 8, behavior: { project_name: 'X' } } }
  const draft = draftFromForm(formFromAgent(legacy), legacy, null, 't')
  assert.equal('max_seconds' in draft.budgets, false)
  assert.equal('max_errors' in draft.budgets, false)
  assert.equal('max_model_attempts' in draft.budgets, false)
  assert.deepEqual(draft.budgets.behavior, { project_name: 'X' })
})


test('summary policy and timeout can be overridden and return to inheritance', () => {
  const form = formFromAgent(base)
  form.compact_budget_version = 2
  form.summary_timeout_seconds = 45
  const explicit = draftFromForm(form, base, null, 'tenant')
  assert.equal((explicit.budgets.behavior as Record<string, unknown>).compact_budget_version, 2)
  assert.equal((explicit.budgets.behavior as Record<string, unknown>).summary_timeout_seconds, 45)
  form.follow_global_runtime = true
  const inherited = draftFromForm(form, base, null, 'tenant')
  assert.equal('compact_budget_version' in ((inherited.budgets.behavior as Record<string, unknown>) || {}), false)
  assert.equal('summary_timeout_seconds' in ((inherited.budgets.behavior as Record<string, unknown>) || {}), false)
})
