/**
 * Pure helpers for Settings → Models on Nexus (no Vue, no network; unit tested).
 *
 * WeKnora shows one card per model with its own address and Key. Nexus stores the address and
 * Key on a provider shared by its models, so each provider's models are flattened into cards that
 * carry the provider, and saving decides whether to reuse a provider or create one first.
 */
import type { ModelScope, ModelSettingsView, NexusModel, NexusModelType, NexusProvider } from '@nexus-web/core/api/nexus-models'

/** WeKnora model type ↔ Nexus model type. */
export const WEKNORA_TO_NEXUS_TYPE: Record<string, NexusModelType> = {
  KnowledgeQA: 'chat', Embedding: 'embedding', Rerank: 'rerank', VLLM: 'vision', ASR: 'speech',
}
export const NEXUS_TYPES: NexusModelType[] = ['chat', 'embedding', 'rerank', 'vision', 'speech']

export interface ModelCard {
  key: string
  provider: NexusProvider
  model: NexusModel
  type: NexusModelType
  defaultScopes: ModelScope[]
  /** Personal providers are managed by their owner; space providers need `can_manage_tenant`. */
  canManage: boolean
}

export function flattenModelCards(view: ModelSettingsView): ModelCard[] {
  const cards: ModelCard[] = []
  for (const provider of view.providers) {
    for (const model of provider.models) {
      const defaultScopes = (['personal', 'tenant'] as ModelScope[])
        .filter(scope => view.defaults[scope]?.[model.model_type] === model.id)
      cards.push({
        key: `${provider.id}:${model.id}`, provider, model, type: model.model_type, defaultScopes,
        canManage: provider.scope === 'personal' || view.can_manage_tenant,
      })
    }
  }
  return cards
}

export function countByType(cards: ModelCard[]): Record<NexusModelType | 'all', number> {
  const counts = { all: cards.length, chat: 0, embedding: 0, rerank: 0, vision: 0, speech: 0 }
  for (const card of cards) counts[card.type] += 1
  return counts
}

export function filterCards(cards: ModelCard[], type: NexusModelType | 'all', query: string): ModelCard[] {
  const needle = query.trim().toLowerCase()
  return cards.filter(card => (type === 'all' || card.type === type) && (!needle
    || card.model.name.toLowerCase().includes(needle) || card.provider.name.toLowerCase().includes(needle)))
}

/** Chat models usable by agents (only `chat` type; R5 "智能体的模型下拉只列出对话模型"). */
export function chatModelOptions(view: ModelSettingsView): Array<{ value: string; label: string; provider: string }> {
  return flattenModelCards(view).filter(card => card.type === 'chat')
    .map(card => ({ value: card.model.id, label: card.model.display_name || card.model.name, provider: card.provider.name }))
}

/** Personal default first, then space default (same order as `create_native_agent`). */
export function defaultChatModelId(view: ModelSettingsView): string {
  return view.defaults.personal?.chat || view.defaults.tenant?.chat || ''
}

export function findModelById(view: ModelSettingsView, profileId: string): NexusModel | undefined {
  for (const provider of view.providers) {
    const model = provider.models.find(item => item.id === profileId)
    if (model) return model
  }
  return undefined
}

/** Editor form state; `provider_id = ''` means "custom provider" (create one on save). */
export interface ModelEditorForm {
  model_type: NexusModelType
  model_name: string
  provider_id: string
  provider_name: string
  base_url: string
  api_key: string
  scope: ModelScope
  protocol: string
  /** Model context capacity in thousands of tokens (for example 128 means 128K). */
  context_window_k: number
  /** Process-local in-flight request cap for this model Profile; 0 uses `[model].max_concurrency`. */
  max_concurrency: number
  /** Empty follows the provider default; otherwise sends OpenAI-compatible `reasoning_effort`. */
  reasoning_effort: string
}

export type SavePlan =
  | { kind: 'add'; providerId: string }
  | { kind: 'create-provider-then-add' }
  | { kind: 'edit'; providerId: string; profileId: string; updateProvider: boolean }

/**
 * Decide the calls for saving the form.
 *
 * `createdProviderId` is a provider this dialog already created in an earlier failed attempt; it is
 * reused so a retry never creates a second provider (R5). Editing changes the provider only when its
 * name, address or Key differ from the stored values.
 */
export function planSave(form: ModelEditorForm, editing: ModelCard | null, createdProviderId = ''): SavePlan {
  if (editing) {
    const provider = editing.provider
    const updateProvider = !!form.api_key || form.base_url.trim() !== provider.base_url
      || form.provider_name.trim() !== provider.name
    return { kind: 'edit', providerId: provider.id, profileId: editing.model.id, updateProvider }
  }
  if (form.provider_id) return { kind: 'add', providerId: form.provider_id }
  if (createdProviderId) return { kind: 'add', providerId: createdProviderId }
  return { kind: 'create-provider-then-add' }
}

/** Model options sent on save: chat keeps known generation options; every type may set a concurrency cap. */
export function modelOptionsFor(form: ModelEditorForm, previous: Record<string, unknown> = {}): Record<string, unknown> {
  const options: Record<string, unknown> = {}
  if (form.model_type === 'chat') {
    for (const key of ['stream', 'temperature', 'text_tools']) {
      if (key in previous) options[key] = previous[key]
    }
    if (form.reasoning_effort) options.reasoning_effort = form.reasoning_effort
    options.protocol = form.protocol || 'openai_chat_completions'
    options.context_window_k = Math.min(2000, Math.max(1, Math.round(form.context_window_k || 200)))
  }
  const concurrency = Number.isSafeInteger(form.max_concurrency)
    ? Math.min(1024, Math.max(0, form.max_concurrency)) : 0
  if (concurrency > 0 || 'max_concurrency' in previous) options.max_concurrency = concurrency
  return options
}

/** Providers the caller may attach a new model to, for the provider dropdown. */
export function manageableProviders(view: ModelSettingsView): NexusProvider[] {
  return view.providers.filter(provider => provider.scope === 'personal' || view.can_manage_tenant)
}
