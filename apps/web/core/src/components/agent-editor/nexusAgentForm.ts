/**
 * Mapping between the agent editor form (WeKnora `CustomAgentConfig` fields) and the Nexus
 * `AgentDraftInput` (openspec 2026-11-05-weknora-agent-tool-model-settings, design.md section 2).
 *
 * Pure functions with no Vue or network dependency, so they are unit tested directly.
 * Type-only imports keep this module loadable by `tsx --test` without the HTTP client.
 */
import { RUNTIME_BUDGET_KEYS } from './runtimeSettingFields'
import { switchesOf, type GroupSwitches } from './nexusToolGroups'
import type { AgentDraftInput, AgentResourceBinding, AgentRuntimeType, NativeDefaults, NexusAgent } from '@nexus-web/core/api/nexus-agents'

export const AGENT_RUNTIME_TYPES: readonly AgentRuntimeType[] = ['native', 'codex'] as const

/** Codex 模式：`original` 保留 CLI 默认体验，`custom` 使用平台组装的业务助手提示词。 */
export const CODEX_MODES = ['original', 'custom'] as const
export type CodexMode = (typeof CODEX_MODES)[number]

/** 自定义模式的预填模板：只给身份、目标与回复风格，不含编码规范。 */
export const CUSTOM_CODEX_PROMPT_TEMPLATE = `你是一名业务助手，帮助用户完成当前任务。

目标：准确理解用户请求，按需调用已授权的工具获取信息，并给出可执行的结论。

回复风格：使用用户的语言，先给结论再给依据，简洁、具体，不编造未验证的结果。`

const SYSTEM_TENANT_ID = '00000000-0000-7000-8000-000000000001'

/** Codex 通过 Run 独享的 toolbox 调用，写操作另行审批。 */
export const CODEX_SUPPORTED_PLATFORM_TOOLS: ReadonlySet<string> = new Set([
  'schedule_list', 'schedule_manage', 'propose_memory_draft', 'consolidate_memory',
  'document_outline',
  'find_chunks',
  'list_documents',
  'load_skill',
  'query_knowledge_graph',
  'read_conversation',
  'read_document',
  'read_memory',
  'read_skill_file',
  'search_conversations',
  'search_knowledge',
  'search_memory',
  'search_skills',
  'web_fetch',
  'web_search',
])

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
  runtime_type: AgentRuntimeType
  /** Codex 只提供两种模式：Codex 原生体验或平台组装提示词的自定义业务助手。 */
  codex_mode: CodexMode
  codex_timeout: number | undefined
  codex_strict: boolean
  codex_offline: boolean
  system_prompt: string
  /** Model profile version id; empty until the user selects one. */
  model_id: string
  summary_model_id: string
  temperature: number
  reasoning_effort: ReasoningEffort
  /** 0 means "follow the default" (no `max_output_tokens` in budgets). */
  max_completion_tokens: number
  /** 0 disables the optional cumulative Run token cap. */
  max_run_tokens: number
  /** 0 follows the model profile; positive values cap this agent's context in thousands of tokens. */
  /** Inheritance removes managed runtime overrides on save, without changing bindings or permissions. */
  follow_space_runtime: boolean
  /** Null inherits the percentage from the space. */
  compaction_threshold_percent: number | null
  max_run_seconds: number | null
  /** `budgets.behavior.working_memory`: false stops the per-turn runtime envelope; true keeps the default. */
  working_memory: boolean
  max_iterations: number
  /** Seconds; null means "follow the default". */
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
// 平台集成的资源权限由绑定推导，重新编辑时不能当成手选项。
export const CODEX_RESOURCE_TOOLS = new Set(['search_skills', 'load_skill', 'read_skill_file', 'search_knowledge'])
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
  'find_chunks', 'document_outline'] as const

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
  const cfg = budgets.codex
  const options = cfg && typeof cfg === 'object' ? cfg : {}
  const mode = 'mode' in options ? options.mode : undefined
  return {
    codex_mode: mode === 'custom' ? 'custom' : 'original',
    codex_timeout: 'startup_timeout_seconds' in options && typeof options.startup_timeout_seconds === 'number'
      ? options.startup_timeout_seconds : undefined,
    codex_strict: 'strict_isolation' in options && options.strict_isolation === true,
    codex_offline: 'network_access' in options && options.network_access === false,
    name: agent.name,
    description: agent.description || '',
    runtime_type: agent.runtime_type === 'codex' ? 'codex' : 'native',
    system_prompt: agent.instructions || '',
    model_id: agent.model_profile_id || '',
    summary_model_id: String((budgets.behavior as Record<string, unknown> | undefined)?.compaction_model_profile_id || ''),
    temperature: numberOr(generation.temperature, numberOr(modelOptions.temperature, DEFAULT_TEMPERATURE)),
    reasoning_effort: asEffort(generation.reasoning_effort),
    max_completion_tokens: typeof budgets.max_output_tokens === 'number' ? budgets.max_output_tokens : 0,
    max_run_tokens: numberOr(budgets.max_tokens, 0),

    follow_space_runtime: !RUNTIME_BUDGET_KEYS.some(key => key in budgets),
    compaction_threshold_percent: typeof budgets.compaction_threshold_percent === 'number'
      ? budgets.compaction_threshold_percent : null,
    max_run_seconds: typeof budgets.max_seconds === 'number' ? budgets.max_seconds : null,
    working_memory: (budgets.behavior as Record<string, unknown> | undefined)?.working_memory !== false,

    max_iterations: numberOr(budgets.max_rounds, DEFAULT_MAX_ROUNDS),

    allowed_tools: (agent.resource_bindings || []).filter(b => b.kind === 'tool').map(b => b.resource_id)
      .filter(name => agent.runtime_type !== 'codex' || !CODEX_RESOURCE_TOOLS.has(name)),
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
    memory_capture_model_id: typeof memoryOf(budgets).capture_model_id === 'string'
      ? memoryOf(budgets).capture_model_id as string : '',
    memory_capacity_policy: memoryOf(budgets).capacity_policy === 'evict_auto' ? 'evict_auto' : 'reject',
    tool_access: accessOf(budgets),
    tool_search_min_tokens: toolSearchThresholdOf(budgets),
    skills: (agent.resource_bindings || [])
      .filter(b => b.kind === 'skill' && !(b.resource_id === 'skill-creator' && b.source_tenant_id === SYSTEM_TENANT_ID))
      .map(b => ({ name: b.resource_id, version_id: b.resource_version_id || '', source_tenant_id: b.source_tenant_id })),
    sandbox_profile: sandboxProfileOf(budgets),
    tool_groups_enabled: groupSwitchesOf(budgets),
  }
}

/** Initial form of a new agent: the caller's Native defaults and the preselected model. */
export function formForNewAgent(defaults: NativeDefaults | null, modelId: string, defaultTools: string[]): AgentEditorForm {
  const budgets = defaults?.runtime_defaults?.budgets || {}
  return {
    name: '',
    description: '',
    runtime_type: 'native',
    codex_mode: 'original',
    codex_timeout: undefined,
    codex_strict: false,
    codex_offline: false,
    system_prompt: '',
    model_id: modelId,
    summary_model_id: '',
    temperature: DEFAULT_TEMPERATURE,
    reasoning_effort: 'auto',
    max_completion_tokens: 0,
    max_run_tokens: numberOr(budgets.max_tokens, 0),

    follow_space_runtime: true,
    compaction_threshold_percent: null,
    max_run_seconds: numberOr(budgets.max_seconds, 600),
    working_memory: defaults?.settings.behavior.working_memory !== false,

    max_iterations: numberOr(budgets.max_rounds, DEFAULT_MAX_ROUNDS),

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
  const platformPrompt = form.runtime_type !== 'codex' || form.codex_mode === 'custom'
  if (platformPrompt && !form.system_prompt.trim()) errors.system_prompt = 'agent.editor.systemPromptRequired'
  if (form.runtime_type === 'codex' && form.codex_timeout != null &&
    !(form.codex_timeout >= 1 && form.codex_timeout <= 120)) errors.codex_timeout = 'nexusAgent.runtime.invalidTimeout'
  const percent = form.compaction_threshold_percent
  if (!form.follow_space_runtime && percent !== null && (!Number.isInteger(percent) || percent < 1 || percent > 100)) {
    errors.compaction_threshold_percent = 'runtimeSettings.invalidCompactionPercent'
  }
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
  tenantId: string, authoring: readonly string[] = []): AgentDraftInput {
  const budgets: Record<string, unknown> = base
    ? { ...(base.budgets || {}) }
    : { ...(defaults?.settings.budgets || {}), ...(defaults ? { behavior: defaults.settings.behavior } : {}) }

  const tokens = Math.round(form.max_completion_tokens)
  if (tokens > 0) budgets.max_output_tokens = Math.min(tokens, MAX_OUTPUT_TOKENS_LIMIT)
  else delete budgets.max_output_tokens

  budgets.max_tokens = Math.min(Math.max(0, Math.round(form.max_run_tokens)), MAX_RUN_TOKENS_LIMIT)

  budgets.max_rounds = Math.min(Math.max(1, Math.round(form.max_iterations)), MAX_ROUNDS_LIMIT)

  const generation: Record<string, unknown> = { temperature: Math.min(Math.max(form.temperature, 0), 2) }
  if (form.reasoning_effort !== 'auto') generation.reasoning_effort = form.reasoning_effort
  budgets.generation = generation
  // 模式属于 Codex 版本；原始模式发布时剔除提示词与平台绑定。
  delete budgets.codex
  const codexOriginal = form.runtime_type === 'codex' && form.codex_mode === 'original'
  if (form.runtime_type === 'codex') {
    budgets.codex = {
      mode: form.codex_mode,
      ...(typeof form.codex_timeout === 'number' ? { startup_timeout_seconds: form.codex_timeout } : {}),
      ...(form.codex_strict ? { strict_isolation: true } : {}),
      ...(form.codex_offline ? { network_access: false } : {}),
    }
  }

  // 记忆总开关继承空间和个人设置，逐轮召回仅在明确开启后生效。
  const memory: Record<string, unknown> = {}
  if (!form.memory_enabled) memory.enabled = false
  memory.recall = form.memory_recall
  memory.context_kinds = [...form.memory_context_kinds]
  // Keep legacy readers from injecting all profile entries after this agent is saved.
  memory.profile = false
  memory.capture_enabled = form.memory_capture_enabled
  memory.capture_model_id = form.memory_capture_model_id || null
  memory.capacity_policy = form.memory_capacity_policy
  if (Object.keys(memory).length) budgets.memory = memory
  else delete budgets.memory

  const behavior = budgets.behavior && typeof budgets.behavior === 'object' ? { ...(budgets.behavior as Record<string, unknown>) } : {}
  if (form.summary_model_id) behavior.compaction_model_profile_id = form.summary_model_id
  else delete behavior.compaction_model_profile_id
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
  // 默认开启：只保存关闭值，避免把运行时默认固化成版本配置。
  if (form.working_memory) delete behavior.working_memory
  else behavior.working_memory = false
  // Only explicit choices are stored; an agent with none inherits every group's default.
  if (Object.keys(form.tool_groups_enabled).length) behavior.tool_groups_enabled = { ...form.tool_groups_enabled }
  else delete behavior.tool_groups_enabled
  if (form.runtime_type === 'codex') {
    // 自动读取依赖不能被 Native 组开关或关闭最后一项创作工具意外屏蔽。
    const gates = { ...form.tool_groups_enabled }
    if (form.skills.length) gates.skills = true
    if (form.knowledge_bases.length) gates.knowledge = true
    if (Object.keys(gates).length) behavior.tool_groups_enabled = gates
  }
  if (form.follow_space_runtime) {
    for (const key of RUNTIME_BUDGET_KEYS) delete budgets[key]
  } else {
    if (form.max_run_seconds !== null) budgets.max_seconds = form.max_run_seconds
    else delete budgets.max_seconds
    if (form.compaction_threshold_percent === null) delete budgets.compaction_threshold_percent
    else budgets.compaction_threshold_percent = form.compaction_threshold_percent
  }
  if (Object.keys(behavior).length) budgets.behavior = behavior
  else delete budgets.behavior

  const kept = (base?.resource_bindings || []).filter(b => b.kind !== 'tool' && b.kind !== 'knowledge_base' && b.kind !== 'skill')
  // Binding a knowledge base needs search_knowledge (the server refuses to publish otherwise). The other knowledge
  // tools are chosen in the editor (only those the space has enabled are offered).
  const rawToolNames = form.knowledge_bases.length
    ? [...new Set([...form.allowed_tools, REQUIRED_KNOWLEDGE_TOOL])]
    : [...new Set(form.allowed_tools)]
  const skillBaseNeeded = !codexOriginal && form.skills.length ? [...SKILL_BASE_TOOLS, ...(form.runtime_type === 'codex' ? ['search_skills'] : [])] : []
  const toolNames = codexOriginal ? [] : form.runtime_type === 'codex'
    ? [...new Set([...rawToolNames, ...skillBaseNeeded])].filter(name => CODEX_SUPPORTED_PLATFORM_TOOLS.has(name)
      || (form.tool_access !== 'read_only' && authoring.includes(name) && ['manage_skill', 'save_skill', 'rollback_skill', 'run_skill'].includes(name)))
    : [...new Set([...rawToolNames, ...skillBaseNeeded])]
  // Tools are bound with this space as their source; the server points a builtin tool at the system space.
  const tools: AgentDraftInput['resource_bindings'] = toolNames.map(name => ({
    kind: 'tool', resource_id: name, resource_version_id: 'v1', source_tenant_id: tenantId, config: {},
  }))
  const skills: AgentDraftInput['resource_bindings'] = codexOriginal ? [] : form.skills.map(skill => ({
    kind: 'skill', resource_id: skill.name, resource_version_id: skill.version_id, source_tenant_id: skill.source_tenant_id, config: {},
  }))
  const bases: AgentDraftInput['resource_bindings'] = codexOriginal ? [] : form.knowledge_bases.map(kb => ({
    kind: 'knowledge_base', resource_id: kb.id, resource_version_id: '', source_tenant_id: kb.source_tenant_id, config: {},
  }))
  return {
    name: form.name.trim(),
    description: form.description.trim(),
    runtime_type: form.runtime_type,
    instructions: codexOriginal ? '' : form.system_prompt,
    model_profile_id: form.model_id,
    budgets,
    resource_bindings: [...kept.map((b: AgentResourceBinding) => ({ ...b })), ...skills, ...tools, ...bases],
  }
}
