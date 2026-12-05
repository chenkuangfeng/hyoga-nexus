/**
 * Mapping between the agent editor form (WeKnora `CustomAgentConfig` fields) and the Nexus
 * `AgentDraftInput` (openspec 2026-11-05-weknora-agent-tool-model-settings, design.md section 2).
 *
 * Pure functions with no Vue or network dependency, so they are unit tested directly.
 * Type-only imports keep this module loadable by `tsx --test` without the HTTP client.
 */
import { RUNTIME_BUDGET_KEYS, RUNTIME_BEHAVIOR_KEYS } from './runtimeSettingFields'
import { switchesOf, type GroupSwitches } from './nexusToolGroups'
import type { AgentDraftInput, AgentResourceBinding, NativeDefaults, NexusAgent } from '@nexus-web/core/api/nexus-agents'

/** `ExecutionBudget` defaults in `nexus_core.runtime.budgets`; shown when the agent sets no value. */
export const DEFAULT_MAX_OUTPUT_TOKENS = 2048
export const DEFAULT_MAX_ROUNDS = 12
export const DEFAULT_MODEL_TIMEOUT_SECONDS = 60
/** Service limits enforced by `runs/settings.py` and the worker. */
export const MAX_OUTPUT_TOKENS_LIMIT = 128000
export const MAX_ROUNDS_LIMIT = 1000
export const MAX_RUN_TOKENS_LIMIT = 10000000
export const DEFAULT_TEMPERATURE = 0.7
/** Below this tool schema estimate, all bound tools remain directly available to the model. */
export const DEFAULT_TOOL_SEARCH_MIN_TOKENS = 2500

/** Reasoning levels accepted in `budgets.generation.reasoning_effort`; `auto` follows the model profile. */
export const REASONING_EFFORTS = ['off', 'auto', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const
export type ReasoningEffort = (typeof REASONING_EFFORTS)[number]

export interface AgentEditorForm {
  name: string
  description: string
  system_prompt: string
  /** Model profile version id; empty until the user selects one. */
  model_id: string
  temperature: number
  reasoning_effort: ReasoningEffort
  /** 0 means "follow the default" (no `max_output_tokens` in budgets). */
  max_completion_tokens: number
  /** 0 disables the optional cumulative Run token cap. */
  max_run_tokens: number
  /** 0 follows the model profile; positive values cap this agent's context in thousands of tokens. */
  context_window_k: number
  /** Inheritance removes managed runtime overrides on save, without changing bindings or permissions. */
  follow_global_runtime: boolean
  max_run_seconds: number | null
  max_tool_errors: number | null
  max_model_attempts: number | null
  compact_budget_version: number | null
  summary_timeout_seconds: number | null
  model_retries: number | null
  max_iterations: number
  /** Seconds; null means "follow the default". */
  llm_call_timeout: number | null
  allowed_tools: string[]
  /** Bound knowledge bases (openspec 2026-11-06-knowledge-base K1.9); `source_tenant_id` is the base's space. */
  knowledge_bases: KnowledgeBinding[]
  /** `budgets.memory.enabled`: false turns long-term memory off for this agent; true inherits. */
  memory_enabled: boolean
  /** `budgets.memory.recall`: false stops per-turn memory recall (openspec 2026-11-06-memory-evolution D3). */
  memory_recall: boolean
  /** `budgets.memory.profile`: true injects approved profile facts into each request. */
  memory_profile: boolean
  /** Categories resident in the initial model context; defaults to preferences and personal facts. */
  memory_context_kinds: ('preference' | 'personal_info')[]
  /** `budgets.memory.capture_enabled`: queue model-backed capture after successful Runs. */
  memory_capture_enabled: boolean
  /** Optional extraction model override; empty follows this Agent's main model. */
  memory_capture_model_id: string
  /** What automatic capture does when the personal memory budget is full. */
  memory_capacity_policy: 'reject' | 'evict_auto'
  /** `budgets.behavior.tool_access` (openspec 2026-11-06-tool-call-hardening D11). */
  tool_access: ToolAccess
  /** Progressive tool loading threshold; 0 disables it. */
  tool_search_min_tokens: number
  /** Bound skills (openspec 2026-11-07-skill-evolution): the name, the version bound and the space that owns it. */
  skills: SkillBinding[]
  /** `budgets.behavior.sandbox_profile`: the sandbox profile this agent runs on; empty takes the deployment's default. */
  sandbox_profile: string
  /** `budgets.behavior.tool_groups_enabled`: only the group switches changed from their defaults (see nexusToolGroups.ts). */
  tool_groups_enabled: GroupSwitches
}

export interface SkillBinding { name: string, version_id: string, source_tenant_id: string }

/** Tools every agent with a skill needs: the skill is read with them (the server refuses to publish otherwise). */
export const SKILL_BASE_TOOLS = ['load_skill', 'read_skill_file'] as const

/** Tools to bind with a skill, and which of them this space cannot offer (not enabled, or switched off). */
export function skillToolNeeds(declared: readonly string[], offered: ReadonlySet<string>): { needed: string[], missing: string[] } {
  const needed = [...new Set([...SKILL_BASE_TOOLS, ...declared])]
  return { needed, missing: needed.filter(name => !offered.has(name)) }
}

/** Whether a newer version than the bound one exists. A skill without a published version has none. */
export function skillHasNewerVersion(bound: SkillBinding | undefined, latestVersionId: string | null): boolean {
  return !!bound && !!latestVersionId && !!bound.version_id && bound.version_id !== latestVersionId
}

export interface KnowledgeBinding { id: string, source_tenant_id: string }

/** Knowledge tools bound together with the first knowledge base (publishing requires `search_knowledge`). */
export const KNOWLEDGE_TOOLS = ['search_knowledge', 'read_document', 'list_documents', 'query_knowledge_graph',
  'grep_chunks', 'document_outline'] as const

/** The one knowledge tool a published agent with knowledge bases must bind; the rest are optional extras. */
export const REQUIRED_KNOWLEDGE_TOOL = 'search_knowledge'

export const TOOL_ACCESS_LEVELS = ['read_only', 'standard', 'strict'] as const
export type ToolAccess = (typeof TOOL_ACCESS_LEVELS)[number]

function accessOf(budgets: Record<string, unknown> | undefined): ToolAccess {
  const behavior = budgets?.behavior
  const value = behavior && typeof behavior === 'object' ? (behavior as Record<string, unknown>).tool_access : undefined
  return (TOOL_ACCESS_LEVELS as readonly string[]).includes(value as string) ? (value as ToolAccess) : 'standard'
}

function toolSearchThresholdOf(budgets: Record<string, unknown> | undefined): number {
  const behavior = budgets?.behavior
  const value = behavior && typeof behavior === 'object' ? (behavior as Record<string, unknown>).tool_search_min_tokens : undefined
  return numberOr(value, DEFAULT_TOOL_SEARCH_MIN_TOKENS)
}

function sandboxProfileOf(budgets: Record<string, unknown> | undefined): string {
  const behavior = budgets?.behavior
  const value = behavior && typeof behavior === 'object' ? (behavior as Record<string, unknown>).sandbox_profile : undefined
  return typeof value === 'string' ? value : ''
}

function groupSwitchesOf(budgets: Record<string, unknown> | undefined): GroupSwitches {
  const behavior = budgets?.behavior
  return switchesOf(behavior && typeof behavior === 'object' ? (behavior as Record<string, unknown>).tool_groups_enabled : undefined)
}

function memoryOf(budgets: Record<string, unknown> | undefined): Record<string, unknown> {
  const value = budgets?.memory
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function generationOf(budgets: Record<string, unknown> | undefined): Record<string, unknown> {
  const value = budgets?.generation
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function asEffort(value: unknown): ReasoningEffort {
  return (REASONING_EFFORTS as readonly string[]).includes(value as string) ? (value as ReasoningEffort) : 'auto'
}

/**
 * Build the form for an existing agent.
 *
 * `modelOptions` are the selected model profile's options: when the agent sets no temperature,
 * the form starts from the profile's value so saving does not silently change behaviour.
 */
export function formFromAgent(agent: NexusAgent, modelOptions: Record<string, unknown> = {}): AgentEditorForm {
  const budgets = agent.budgets || {}
  const generation = generationOf(budgets)
  return {
    name: agent.name,
    description: agent.description || '',
    system_prompt: agent.instructions || '',
    model_id: agent.model_profile_version_id || '',
    temperature: numberOr(generation.temperature, numberOr(modelOptions.temperature, DEFAULT_TEMPERATURE)),
    reasoning_effort: asEffort(generation.reasoning_effort),
    max_completion_tokens: typeof budgets.max_output_tokens === 'number' ? budgets.max_output_tokens : 0,
    max_run_tokens: numberOr(budgets.max_tokens, 0),
    context_window_k: numberOr(budgets.context_window_k, 0),
    follow_global_runtime: !RUNTIME_BUDGET_KEYS.some(key => key in budgets)
      && !RUNTIME_BEHAVIOR_KEYS.some(key => key in ((budgets.behavior as Record<string, unknown>) || {})),
    max_run_seconds: typeof budgets.max_seconds === 'number' ? budgets.max_seconds : null,
    max_tool_errors: typeof budgets.max_errors === 'number' ? budgets.max_errors : null,
    max_model_attempts: typeof budgets.max_model_attempts === 'number' ? budgets.max_model_attempts : null,
    compact_budget_version: typeof (budgets.behavior as Record<string, unknown> | undefined)?.compact_budget_version === 'number' ? (budgets.behavior as Record<string, number>).compact_budget_version! : null,
    summary_timeout_seconds: typeof (budgets.behavior as Record<string, unknown> | undefined)?.summary_timeout_seconds === 'number' ? (budgets.behavior as Record<string, number>).summary_timeout_seconds! : null,
    model_retries: typeof (budgets.behavior as Record<string, unknown> | undefined)?.model_retries === 'number'
      ? (budgets.behavior as Record<string, number>).model_retries! : null,
    max_iterations: numberOr(budgets.max_rounds, DEFAULT_MAX_ROUNDS),
    llm_call_timeout: typeof budgets.model_timeout_seconds === 'number' ? budgets.model_timeout_seconds : null,
    allowed_tools: (agent.resource_bindings || []).filter(b => b.kind === 'tool').map(b => b.resource_id),
    knowledge_bases: (agent.resource_bindings || []).filter(b => b.kind === 'knowledge_base')
      .map(b => ({ id: b.resource_id, source_tenant_id: b.source_tenant_id })),
    memory_enabled: memoryOf(budgets).enabled !== false,
    memory_recall: memoryOf(budgets).recall === true,
    memory_profile: memoryOf(budgets).profile === true,
    memory_context_kinds: Array.isArray(memoryOf(budgets).context_kinds)
      ? (memoryOf(budgets).context_kinds as unknown[]).filter((kind): kind is 'preference' | 'personal_info' =>
        kind === 'preference' || kind === 'personal_info')
      : ['preference', 'personal_info'],
    memory_capture_enabled: memoryOf(budgets).capture_enabled === true,
    memory_capture_model_id: typeof memoryOf(budgets).capture_model_version_id === 'string'
      ? memoryOf(budgets).capture_model_version_id as string : '',
    memory_capacity_policy: memoryOf(budgets).capacity_policy === 'evict_auto' ? 'evict_auto' : 'reject',
    tool_access: accessOf(budgets),
    tool_search_min_tokens: toolSearchThresholdOf(budgets),
    skills: (agent.resource_bindings || []).filter(b => b.kind === 'skill')
      .map(b => ({ name: b.resource_id, version_id: b.resource_version_id || '', source_tenant_id: b.source_tenant_id })),
    sandbox_profile: sandboxProfileOf(budgets),
    tool_groups_enabled: groupSwitchesOf(budgets),
  }
}

/** Initial form of a new agent: the caller's Native defaults and the preselected model. */
export function formForNewAgent(defaults: NativeDefaults | null, modelId: string, defaultTools: string[]): AgentEditorForm {
  const budgets = defaults?.settings.budgets || {}
  return {
    name: '',
    description: '',
    system_prompt: '',
    model_id: modelId,
    temperature: DEFAULT_TEMPERATURE,
    reasoning_effort: 'auto',
    max_completion_tokens: 0,
    max_run_tokens: numberOr(budgets.max_tokens, 0),
    context_window_k: 0,
    follow_global_runtime: true,
    max_run_seconds: numberOr(budgets.max_seconds, 600),
    max_tool_errors: numberOr(budgets.max_errors, 4),
    max_model_attempts: numberOr(budgets.max_model_attempts, 0),
    compact_budget_version: numberOr(defaults?.settings.behavior.compact_budget_version, 2),
    summary_timeout_seconds: numberOr(defaults?.settings.behavior.summary_timeout_seconds, 30),
    model_retries: numberOr(defaults?.settings.behavior.model_retries, 2),
    max_iterations: numberOr(budgets.max_rounds, DEFAULT_MAX_ROUNDS),
    llm_call_timeout: null,
    allowed_tools: [...defaultTools],
    knowledge_bases: [],
    memory_enabled: true,
    memory_recall: false,
    memory_profile: false,
    memory_context_kinds: ['preference', 'personal_info'],
    memory_capture_enabled: false,
    memory_capture_model_id: '',
    memory_capacity_policy: 'reject',
    tool_access: accessOf(defaults ? { behavior: defaults.settings.behavior } : undefined),
    tool_search_min_tokens: numberOr(defaults?.settings.behavior.tool_search_min_tokens, DEFAULT_TOOL_SEARCH_MIN_TOKENS),
    skills: [],
    sandbox_profile: '',
    tool_groups_enabled: groupSwitchesOf(defaults ? { behavior: defaults.settings.behavior } : undefined),
  }
}

/** Client-side checks mirroring the server; returns an i18n key per invalid field. */
export function validateForm(form: AgentEditorForm): Partial<Record<keyof AgentEditorForm, string>> {
  const errors: Partial<Record<keyof AgentEditorForm, string>> = {}
  if (!form.name.trim()) errors.name = 'agent.editor.nameRequired'
  if (!form.model_id) errors.model_id = 'agent.editor.modelRequired'
  if (!form.system_prompt.trim()) errors.system_prompt = 'agent.editor.systemPromptRequired'
  return errors
}

/**
 * Build the draft body.
 *
 * `base` is the agent being edited (null for a new agent); its other budget keys (for example the
 * Native `behavior` snapshot) and its non-tool bindings (for example skills bound elsewhere) are kept.
 * A new agent starts from the caller's Native defaults, like `POST model-settings/agents`.
 */
export function draftFromForm(form: AgentEditorForm, base: NexusAgent | null, defaults: NativeDefaults | null,
  tenantId: string): AgentDraftInput {
  const budgets: Record<string, unknown> = base
    ? { ...(base.budgets || {}) }
    : { ...(defaults?.settings.budgets || {}), ...(defaults ? { behavior: defaults.settings.behavior } : {}) }

  const tokens = Math.round(form.max_completion_tokens)
  if (tokens > 0) budgets.max_output_tokens = Math.min(tokens, MAX_OUTPUT_TOKENS_LIMIT)
  else delete budgets.max_output_tokens

  budgets.max_tokens = Math.min(Math.max(0, Math.round(form.max_run_tokens)), MAX_RUN_TOKENS_LIMIT)
  if (form.context_window_k > 0) budgets.context_window_k = Math.min(2000, Math.round(form.context_window_k))
  else delete budgets.context_window_k

  budgets.max_rounds = Math.min(Math.max(1, Math.round(form.max_iterations)), MAX_ROUNDS_LIMIT)

  if (form.llm_call_timeout !== null && form.llm_call_timeout > 0) budgets.model_timeout_seconds = form.llm_call_timeout
  else delete budgets.model_timeout_seconds

  const generation: Record<string, unknown> = { temperature: Math.min(Math.max(form.temperature, 0), 2) }
  if (form.reasoning_effort !== 'auto') generation.reasoning_effort = form.reasoning_effort
  budgets.generation = generation

  // Memory switches (openspec 2026-11-05-memory-switches, 2026-11-06-memory-evolution): only "off" is
  // stored; an agent that leaves both on inherits the space and member settings.
  const memory: Record<string, unknown> = {}
  if (!form.memory_enabled) memory.enabled = false
  memory.recall = form.memory_recall
  memory.context_kinds = [...form.memory_context_kinds]
  // Keep legacy readers from injecting all profile entries after this agent is saved.
  memory.profile = false
  memory.capture_enabled = form.memory_capture_enabled
  memory.capture_model_version_id = form.memory_capture_model_id || null
  memory.capacity_policy = form.memory_capacity_policy
  if (Object.keys(memory).length) budgets.memory = memory
  else delete budgets.memory

  const behavior = budgets.behavior && typeof budgets.behavior === 'object' ? { ...(budgets.behavior as Record<string, unknown>) } : {}
  if (form.tool_access !== 'standard' || 'tool_access' in behavior) behavior.tool_access = form.tool_access
  const toolThreshold = Math.min(Math.max(0, Math.round(form.tool_search_min_tokens)), 200000)
  if (toolThreshold !== DEFAULT_TOOL_SEARCH_MIN_TOKENS || 'tool_search_min_tokens' in behavior) {
    behavior.tool_search_min_tokens = toolThreshold
  } else {
    delete behavior.tool_search_min_tokens
  }
  // An empty profile means "the deployment's default": the key is dropped rather than stored as an empty string.
  if (form.sandbox_profile) behavior.sandbox_profile = form.sandbox_profile
  else delete behavior.sandbox_profile
  // Only explicit choices are stored; an agent with none inherits every group's default.
  if (Object.keys(form.tool_groups_enabled).length) behavior.tool_groups_enabled = { ...form.tool_groups_enabled }
  else delete behavior.tool_groups_enabled
  if (form.follow_global_runtime) {
    for (const key of RUNTIME_BUDGET_KEYS) delete budgets[key]
    for (const key of RUNTIME_BEHAVIOR_KEYS) delete behavior[key]
  } else {
    if (form.max_run_seconds !== null) budgets.max_seconds = form.max_run_seconds
    else delete budgets.max_seconds
    if (form.max_tool_errors !== null) budgets.max_errors = form.max_tool_errors
    else delete budgets.max_errors
    if (form.max_model_attempts !== null) budgets.max_model_attempts = form.max_model_attempts
    else delete budgets.max_model_attempts
    for (const key of ['compact_budget_version', 'summary_timeout_seconds'] as const) {
      if (form[key] !== null) behavior[key] = form[key]
      else delete behavior[key]
    }
    if (form.model_retries !== null) behavior.model_retries = form.model_retries
    else delete behavior.model_retries
  }
  if (Object.keys(behavior).length) budgets.behavior = behavior
  else delete budgets.behavior

  const kept = (base?.resource_bindings || []).filter(b => b.kind !== 'tool' && b.kind !== 'knowledge_base' && b.kind !== 'skill')
  // Binding a knowledge base needs search_knowledge (the server refuses to publish otherwise). The other knowledge
  // tools are chosen in the editor (only those the space has enabled are offered).
  const toolNames = form.knowledge_bases.length
    ? [...new Set([...form.allowed_tools, REQUIRED_KNOWLEDGE_TOOL])]
    : [...new Set(form.allowed_tools)]
  // Tools are bound with this space as their source; the server points a builtin tool at the system space.
  const tools: AgentDraftInput['resource_bindings'] = toolNames.map(name => ({
    kind: 'tool', resource_id: name, resource_version_id: 'v1', source_tenant_id: tenantId, config: {},
  }))
  const skills: AgentDraftInput['resource_bindings'] = form.skills.map(skill => ({
    kind: 'skill', resource_id: skill.name, resource_version_id: skill.version_id, source_tenant_id: skill.source_tenant_id, config: {},
  }))
  const bases: AgentDraftInput['resource_bindings'] = form.knowledge_bases.map(kb => ({
    kind: 'knowledge_base', resource_id: kb.id, resource_version_id: '', source_tenant_id: kb.source_tenant_id, config: {},
  }))
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    runtime_type: 'native',
    instructions: form.system_prompt,
    model_profile_version_id: form.model_id,
    budgets,
    resource_bindings: [...kept.map((b: AgentResourceBinding) => ({ ...b })), ...skills, ...tools, ...bases],
  }
}
