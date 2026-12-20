import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { NexusAgent } from '@nexus-web/core/api/nexus-agents'
import { SKILL_BASE_TOOLS, draftFromForm, formForNewAgent, formFromAgent, skillHasNewerVersion, skillToolNeeds, validateForm } from './nexusAgentForm.ts'

const TENANT = 't-1'

function agent(overrides: Partial<NexusAgent> = {}): NexusAgent {
  return {
    id: 'a-1', tenant_id: TENANT, name: 'Helper', description: 'd', status: 'active',
    runtime_type: 'native', instructions: 'Be precise',
    model_profile_id: 'm-1',
    budgets: { max_rounds: 8, max_tokens: 9000, behavior: { project_name: 'x' }, generation: { temperature: 0.3, reasoning_effort: 'high' } },
    resource_bindings: [
      { kind: 'tool', resource_id: 'todo', resource_version_id: 'v1', source_tenant_id: TENANT, config: {} },
      { kind: 'skill', resource_id: 'report', resource_version_id: 's-1', source_tenant_id: TENANT, config: {} },
    ],
    created_at: '', updated_at: '', ...overrides,
  }
}

test('form reads generation, budgets and tool bindings from the agent', () => {
  const form = formFromAgent(agent())
  assert.equal(form.temperature, 0.3)
  assert.equal(form.reasoning_effort, 'high')
  assert.equal(form.max_iterations, 8)
  assert.equal(form.max_completion_tokens, 0)
  assert.equal(form.max_run_tokens, 9000)
  assert.deepEqual(form.allowed_tools, ['todo'])
})

test('without agent temperature the form starts from the model profile option', () => {
  const form = formFromAgent(agent({ budgets: {} }), { temperature: 1.1 })
  assert.equal(form.temperature, 1.1)
  assert.equal(form.reasoning_effort, 'auto')
})

test('draft keeps other budgets and non-tool bindings, and replaces tools', () => {
  const form = { ...formFromAgent(agent()), allowed_tools: ['ask_user', 'ask_user'], reasoning_effort: 'auto' as const,
    max_completion_tokens: 4096 }
  const draft = draftFromForm(form, agent(), null, TENANT)
  assert.equal(draft.budgets.max_tokens, 9000)
  assert.deepEqual(draft.budgets.behavior, { project_name: 'x' })
  assert.equal(draft.budgets.max_output_tokens, 4096)
  assert.deepEqual(draft.budgets.generation, { temperature: 0.3 })
  assert.deepEqual(draft.resource_bindings.map(b => `${b.kind}:${b.resource_id}`), ['skill:report', 'tool:ask_user', 'tool:load_skill', 'tool:read_skill_file'])
})

test('default token and timeout remove the budget keys', () => {
  const base = agent({ budgets: { max_output_tokens: 1000 } })
  const draft = draftFromForm({ ...formFromAgent(base), max_completion_tokens: 0 }, base, null, TENANT)
  assert.equal('max_output_tokens' in draft.budgets, false)
  assert.equal('model_timeout_seconds' in draft.budgets, false)
})

test('Run token cap is optional and zero means unlimited', () => {
  const form = { ...formFromAgent(agent({ budgets: {} })), follow_space_runtime: false, name: 'Agent', system_prompt: 'Help' }
  const draft = draftFromForm(form, null, null, TENANT)
  assert.equal(draft.budgets.max_tokens, 0)
  const capped = draftFromForm({ ...form, max_run_tokens: 24000 }, null, null, TENANT)
  assert.equal(capped.budgets.max_tokens, 24000)
})

test('the editor exposes no agent context-window override', () => {
  const form = formForNewAgent(null, 'model', [])
  assert.equal('context_window_k' in form, false)
})

test('new agent starts from native defaults and default tools', () => {
  const defaults = { version: 1, runtime_defaults: { budgets: { max_rounds: 20, max_tokens: 16000 }, behavior: { model_retries: 2 } }, settings: { budgets: {}, behavior: { enabled_tools: ['todo'] } } }
  const form = formForNewAgent(defaults, 'm-9', ['todo'])
  assert.equal(form.max_iterations, 20)
  assert.deepEqual(form.allowed_tools, ['todo'])
  const draft = draftFromForm({ ...form, name: ' New ', system_prompt: 'x' }, null, defaults, TENANT)
  assert.equal(draft.name, 'New')
  assert.equal(draft.budgets.max_tokens, undefined)
  assert.equal(draft.budgets.max_rounds, undefined)
  assert.equal(form.follow_space_runtime, true)
  assert.deepEqual(draft.budgets.behavior, { enabled_tools: ['todo'] })
  assert.equal(draft.model_profile_id, 'm-9')
})

test('validation requires name, model and system prompt', () => {
  const errors = validateForm(formForNewAgent(null, '', []))
  assert.deepEqual(Object.keys(errors).sort(), ['model_id', 'name', 'system_prompt'])
})

test('memory recall is opt-in and preserved when editing tool permissions', () => {
  const inherited = formFromAgent(agent({ budgets: {} }))
  assert.equal(inherited.memory_enabled, true)
  assert.equal(inherited.memory_recall, false)
  assert.equal(formFromAgent(agent({ budgets: { memory: { recall: true } } })).memory_recall, true)
  const saved = draftFromForm(inherited, agent({ budgets: { memory: { enabled: false } } }), null, TENANT).budgets.memory as Record<string, unknown>
  assert.equal(saved.enabled, undefined)
  assert.equal(saved.recall, false)
  assert.equal(saved.profile, false)
  const off = draftFromForm({ ...inherited, memory_enabled: false, memory_recall: false }, agent({ budgets: {} }), null, TENANT)
  assert.deepEqual(off.budgets.memory, { ...saved, enabled: false, recall: false })
  const read = formFromAgent(agent({ budgets: { memory: { recall: false } } }))
  assert.equal(read.memory_enabled, true)
  assert.equal(read.memory_recall, false)
})

test('tool access is read from behavior and written only when set', () => {
  assert.equal(formFromAgent(agent({ budgets: {} })).tool_access, 'standard')
  const strict = formFromAgent(agent({ budgets: { behavior: { tool_access: 'strict' } } }))
  assert.equal(strict.tool_access, 'strict')
  const draft = draftFromForm({ ...strict, tool_access: 'read_only' }, agent({ budgets: { behavior: { tool_access: 'strict', x: 1 } } }), null, TENANT)
  assert.deepEqual(draft.budgets.behavior, { tool_access: 'read_only', x: 1 })
  assert.equal(draftFromForm(formFromAgent(agent({ budgets: {} })), agent({ budgets: {} }), null, TENANT).budgets.behavior, undefined)
})

test('knowledge bases are bound together with the required search tool', () => {
  const base = agent()
  const form = { ...formFromAgent(base), knowledge_bases: [{ id: 'kb-1', source_tenant_id: TENANT }] }
  const draft = draftFromForm(form, base, null, TENANT)
  const ids = draft.resource_bindings.map(b => `${b.kind}:${b.resource_id}`)
  assert.deepEqual(ids.filter(id => id.startsWith('knowledge_base')), ['knowledge_base:kb-1'])
  assert.ok(ids.includes('tool:search_knowledge'))
  assert.equal(ids.includes('tool:read_document'), false)  // optional tools are bound only when the editor selected them
  const back = formFromAgent({ ...base, resource_bindings: draft.resource_bindings as never })
  assert.deepEqual(back.knowledge_bases, [{ id: 'kb-1', source_tenant_id: TENANT }])
  const cleared = draftFromForm({ ...back, knowledge_bases: [] }, { ...base, resource_bindings: draft.resource_bindings as never }, null, TENANT)
  assert.equal(cleared.resource_bindings.some(b => b.kind === 'knowledge_base'), false)
})

test('bound skills are read from the agent and written back with their own space and version', () => {
  const builtin = { kind: 'skill', resource_id: 'weekly-report', resource_version_id: 'v-9', source_tenant_id: 'system', config: {} }
  const form = formFromAgent(agent({ resource_bindings: [...agent().resource_bindings, builtin] }))
  assert.deepEqual(form.skills, [
    { name: 'report', version_id: 's-1', source_tenant_id: TENANT },
    { name: 'weekly-report', version_id: 'v-9', source_tenant_id: 'system' },
  ])
  const draft = draftFromForm(form, agent(), null, TENANT)
  const skills = draft.resource_bindings.filter(b => b.kind === 'skill')
  assert.deepEqual(skills.map(b => [b.resource_id, b.resource_version_id, b.source_tenant_id]),
    [['report', 's-1', TENANT], ['weekly-report', 'v-9', 'system']])
})

test('clearing the skills removes their bindings, and a new agent has none', () => {
  const form = { ...formFromAgent(agent()), skills: [] }
  assert.equal(draftFromForm(form, agent(), null, TENANT).resource_bindings.some(b => b.kind === 'skill'), false)
  assert.deepEqual(formForNewAgent(null, 'm-1', []).skills, [])
})

test('the sandbox profile is stored only when chosen, and the default leaves no key behind', () => {
  assert.equal(formForNewAgent(null, 'm-1', []).sandbox_profile, '')
  const chosen = { ...formFromAgent(agent()), sandbox_profile: 'strict' }
  assert.equal((draftFromForm(chosen, agent(), null, TENANT).budgets.behavior as Record<string, unknown>).sandbox_profile, 'strict')
  const stored = agent({ budgets: { behavior: { sandbox_profile: 'strict', project_name: 'x' } } })
  const form = formFromAgent(stored)
  assert.equal(form.sandbox_profile, 'strict')
  const back = draftFromForm({ ...form, sandbox_profile: '' }, stored, null, TENANT)
  assert.deepEqual(back.budgets.behavior, { project_name: 'x' })  // other behavior keys are kept
  assert.equal('behavior' in draftFromForm({ ...formFromAgent(agent({ budgets: {} })), sandbox_profile: '' }, agent({ budgets: {} }), null, TENANT).budgets, false)
})

test('a skill needs the skill readers and the tools it declares; missing ones are named', () => {
  const offered = new Set(['load_skill', 'read_skill_file', 'read_memory'])
  assert.deepEqual(skillToolNeeds([], offered), { needed: [...SKILL_BASE_TOOLS], missing: [] })
  assert.deepEqual(skillToolNeeds(['read_memory', 'search_memory', 'load_skill'], offered),
    { needed: ['load_skill', 'read_skill_file', 'read_memory', 'search_memory'], missing: ['search_memory'] })
  assert.deepEqual(skillToolNeeds([], new Set()).missing, ['load_skill', 'read_skill_file'])
})

test('a newer version is reported only for a bound skill with a known latest version', () => {
  const bound = { name: 'a', version_id: 'v1', source_tenant_id: 's' }
  assert.equal(skillHasNewerVersion(bound, 'v2'), true)
  assert.equal(skillHasNewerVersion(bound, 'v1'), false)
  assert.equal(skillHasNewerVersion(undefined, 'v2'), false)
  assert.equal(skillHasNewerVersion(bound, null), false)
  assert.equal(skillHasNewerVersion({ ...bound, version_id: '' }, 'v2'), false)
})

test('tool group switches round-trip, keep other behavior keys, and are dropped when none remain', () => {
  const stored = agent({ budgets: { behavior: { tool_groups_enabled: { sandbox: true, web: 'x' }, project_name: 'x' } } })
  const form = formFromAgent(stored)
  assert.deepEqual(form.tool_groups_enabled, { sandbox: true })
  const kept = draftFromForm({ ...form, tool_groups_enabled: { sandbox: true, mcp: true } }, stored, null, TENANT)
  assert.deepEqual((kept.budgets.behavior as Record<string, unknown>).tool_groups_enabled, { sandbox: true, mcp: true })
  assert.equal((kept.budgets.behavior as Record<string, unknown>).project_name, 'x')
  const cleared = draftFromForm({ ...form, tool_groups_enabled: {} }, stored, null, TENANT)
  assert.equal('tool_groups_enabled' in (cleared.budgets.behavior as Record<string, unknown>), false)
  assert.deepEqual(formForNewAgent(null, 'm-1', []).tool_groups_enabled, {})
})

test('codex runtime preserves runtime_type and filters unsupported native-only tools on save', () => {
  const codexAgent = agent({
    runtime_type: 'codex',
    resource_bindings: [
      { kind: 'tool', resource_id: 'search_knowledge', resource_version_id: 'v1', source_tenant_id: TENANT, config: {} },
    ],
  })
  const form = formFromAgent(codexAgent)
  assert.equal(form.runtime_type, 'codex')

  const switched = {
    ...formForNewAgent(null, 'm-1', ['todo', 'ask_user', 'web_search']),
    name: 'Codex Helper',
    system_prompt: 'Code carefully',
    runtime_type: 'codex' as const,
    codex_mode: 'custom' as const,
    knowledge_bases: [{ id: 'kb-1', source_tenant_id: TENANT }],
    skills: [{ name: 'lint', version_id: 'sv-1', source_tenant_id: TENANT }],
  }
  const draft = draftFromForm(switched, null, null, TENANT)
  assert.equal(draft.runtime_type, 'codex')
  const toolIds = draft.resource_bindings.filter(b => b.kind === 'tool').map(b => b.resource_id).sort()
  assert.deepEqual(toolIds, ['load_skill', 'read_skill_file', 'search_knowledge', 'search_skills', 'web_search'])
})

test('Codex mode round-trips and original mode only strips the prompt', () => {
  const base = agent({
    runtime_type: 'codex',
    instructions: 'Role prompt',
    budgets: { codex: { mode: 'custom' } },
    resource_bindings: [
      { kind: 'tool', resource_id: 'search_knowledge', resource_version_id: 'v1', source_tenant_id: TENANT, config: {} },
      { kind: 'knowledge_base', resource_id: 'kb-1', resource_version_id: '', source_tenant_id: TENANT, config: {} },
    ],
  })
  const form = formFromAgent(base)
  assert.equal(form.codex_mode, 'custom')
  const saved = draftFromForm(form, base, null, TENANT)
  assert.deepEqual(saved.budgets.codex, { mode: 'custom' })
  assert.equal(saved.instructions, 'Role prompt')
  assert.deepEqual(saved.resource_bindings.map(b => b.kind).sort(), ['knowledge_base', 'tool'])

  form.codex_mode = 'original'
  const stripped = draftFromForm(form, base, null, TENANT)
  assert.deepEqual(stripped.budgets.codex, { mode: 'original' })
  assert.equal(stripped.instructions, '')
  assert.deepEqual(stripped.resource_bindings, saved.resource_bindings)

  form.runtime_type = 'native'
  assert.equal(draftFromForm(form, base, null, TENANT).budgets.codex, undefined)
})

test('Codex 两种模式共享限制，按模式保存提示词', () => {
  const base = agent({ runtime_type: 'codex', instructions: '研究助手' })
  const form = formFromAgent(base)
  const limits = { startup_timeout_seconds: 30, strict_isolation: true, network_access: false }
  form.codex_timeout = 30
  form.codex_strict = form.codex_offline = true
  for (const mode of ['original', 'custom'] as const) {
    form.codex_mode = mode
    const draft = draftFromForm(form, base, null, TENANT)
    assert.equal(draft.instructions, mode === 'original' ? '' : '研究助手')
    assert.deepEqual(draft.budgets.codex, { ...limits, mode })
    assert.equal(formFromAgent({ ...base, budgets: draft.budgets }).codex_mode, mode)
  }
})
