<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { TERMINAL_RUN_STATUSES, type ConversationMessage, type RunEvent, type RunTrajectoryRecord } from '@nexus-web/core/api/native-runs'
import { toolDisplayName } from '@nexus-web/core/utils/toolPresentation'
import ChatMemoryStep from './ChatMemoryStep.vue'
import { useChatMemoryRow } from '@/composables/useChatMemoryRow'
import { usedMemoriesFromEvents } from '@/utils/nexusAgentEvents'
import { formatMessageTimestamp } from '@/utils/messageTimestamp'
import { formatRunDuration } from '@/utils/nexusRunReplies'
import { requestTokens, toolResultDeliveries, toolCallPresentation } from '../trajectoryRelations'
import { requestSegments, groupRequestSegments, presentedToolCalls, toolDefinitions, readableValue } from '../trajectoryPresentation'
import { contextSourceRows, contextStatus, compactionInfo, compactionNumber, compactionPhaseLabel, isModelRequest } from '../trajectoryCompaction'
import TrajectoryValue from './TrajectoryValue.vue'
import { renderDocumentPreviewMarkdown } from '@nexus-web/core/utils/documentPreviewMarkdown'

interface ToolCallSnapshot {
  id: string
  name: string
  arguments: string
}

interface Activity {
  id: string
  runId: string
  sequence: number
  turn: number | null
  kind: 'user' | 'assistant' | 'tool' | 'memory' | 'request' | 'compaction'
  memorySource?: 'default_context' | 'auto_recall'
  summary: string
  content: string
  createdAt: string
  status: string
  records: RunTrajectoryRecord[]
  toolName?: string
  toolArguments?: string
  toolResult?: string
  toolElapsedMs?: number
  resultEstimateTokens?: number
}

const props = defineProps<{
  records: readonly RunTrajectoryRecord[]
  messages: readonly ConversationMessage[]
  eventsByRun?: ReadonlyMap<string, readonly RunEvent[]>
  loading: boolean
  error: boolean
}>()
const emit = defineEmits<{ retry: [] }>()
const { t, te, locale } = useI18n()
const selectedId = ref('')
const collapsedGroups = ref(new Set<string>())
const inspectorTab = ref<'request' | 'response' | 'definitions'>('request')

function object(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown> : null
}

function calls(record: RunTrajectoryRecord): ToolCallSnapshot[] {
  const value = record.response_snapshot.tool_calls
  if (!Array.isArray(value)) return []
  return value.flatMap(item => {
    const row = object(item)
    if (!row || typeof row.id !== 'string' || typeof row.name !== 'string') return []
    return [{ id: row.id, name: row.name, arguments: typeof row.arguments === 'string' ? row.arguments : '' }]
  })
}

/** Pair persisted event timestamps by invocation, including parallel calls. */
const timings = computed(() => {
  const runs = new Map<string, number>()
  const tools = new Map<string, Map<string, number>>()
  for (const [runId, events] of props.eventsByRun ?? []) {
    const queued = events.find(event => event.event_type === 'run.queued')
    const ended = events.find(event => event.event_type.startsWith('run.')
      && TERMINAL_RUN_STATUSES.has(event.event_type.slice(4)))
    if (queued && ended) {
      const elapsed = elapsedMs(queued.occurred_at, ended.occurred_at)
      if (elapsed !== undefined) runs.set(runId, elapsed)
    }
    const starts = new Map<string, RunEvent>()
    const toolTimes = new Map<string, number>()
    for (const event of events) {
      const { invocation_id } = event.payload
      if (typeof invocation_id !== 'string') continue
      if (event.event_type === 'tool.started') starts.set(invocation_id, event)
      if (event.event_type !== 'tool.completed' && event.event_type !== 'tool.failed') continue
      const start = starts.get(invocation_id)
      const callId = start?.payload.tool_call_id
      if (!start || typeof callId !== 'string') continue
      const elapsed = elapsedMs(start.occurred_at, event.occurred_at)
      if (elapsed !== undefined) toolTimes.set(callId, elapsed)
    }
    if (toolTimes.size) tools.set(runId, toolTimes)
  }
  return { runs, tools }
})

function elapsedMs(start: string, end: string): number | undefined {
  const elapsed = Date.parse(end) - Date.parse(start)
  return Number.isFinite(elapsed) && elapsed >= 0 ? elapsed : undefined
}

const activities = computed<Activity[]>(() => {
  const all: Activity[] = []
  const recordsByRun = new Map<string, RunTrajectoryRecord[]>()
  const messagesByRun = new Map<string, ConversationMessage[]>()
  const resultsByCall = new Map<string, ConversationMessage>()
  for (const record of props.records) recordsByRun.set(record.run_id, [...(recordsByRun.get(record.run_id) ?? []), record])
  for (const message of props.messages) {
    if (!message.run_id) continue
    messagesByRun.set(message.run_id, [...(messagesByRun.get(message.run_id) ?? []), message])
    if (message.role === 'tool' && message.tool_call_id) resultsByCall.set(`${message.run_id}:${message.tool_call_id}`, message)
  }
  for (const runId of recordsByRun.keys()) if (!messagesByRun.has(runId)) messagesByRun.set(runId, [])
  for (const [runId, runMessages] of messagesByRun) {
    const runRecords = (recordsByRun.get(runId) ?? []).slice().sort((a, b) => a.sequence - b.sequence)
    const memorySources = new Map<'default_context' | 'auto_recall', { blocks: string[]; record: RunTrajectoryRecord }>()
    const orderedMessages = runMessages.slice().sort((a, b) => a.sequence - b.sequence)
    const recordsForCall = new Map<string, RunTrajectoryRecord>()
    for (const record of runRecords) for (const call of calls(record)) recordsForCall.set(call.id, record)
    for (const message of orderedMessages) {
      if (message.role === 'user') {
        all.push({ id: `message:${message.id}`, runId, sequence: message.sequence, turn: null,
          kind: 'user', summary: message.content, content: message.content, createdAt: message.created_at,
          status: 'completed', records: [] })
      } else if (message.role === 'assistant' && message.content.trim()) {
        all.push({ id: `message:${message.id}`, runId, sequence: message.sequence, turn: null,
          kind: 'assistant', summary: message.content, content: message.content, createdAt: message.created_at,
          status: 'completed', records: [] })
      }
    }
    // Tool rows come from each actual model response, keyed by call id rather than turn-number alignment.
    // This remains correct when a Run resumes with a non-zero persisted turn counter.
    const callActivities = new Map<string, Activity>()
    const runToolTimings = timings.value.tools.get(runId)
    const matchedResults = new Set<string>()
    for (const record of runRecords.filter(record => record.purpose !== 'context_compaction' && record.purpose !== 'context_summary')) {
      const fromBridge = record.request_snapshot.source === 'model_bridge'
      for (const call of calls(record)) {
        const deliveries = toolResultDeliveries(runRecords, record, call.id)
        // Codex projects item IDs into tool-specific IDs. Never infer identity from completion order.
        const prefix = call.name === 'exec_command' ? 'exec' : call.name.replaceAll('__', '_')
        const projectedId = `codex_${prefix}_${call.id}`
        const alias = fromBridge && projectedId.length <= 120 && !recordsForCall.has(projectedId)
          ? projectedId : call.id
        const result = resultsByCall.get(`${runId}:${call.id}`) ?? resultsByCall.get(`${runId}:${alias}`)
        if (result) matchedResults.add(result.id)
        const presentation = toolCallPresentation(call.name, call.arguments)
        const elapsed = runToolTimings?.get(call.id) ?? runToolTimings?.get(alias)
        callActivities.set(call.id, { id: `tool:${runId}:${call.id}`, runId,
          sequence: result?.sequence ?? record.sequence + call.id.length / 1000, turn: record.turn,
          kind: 'tool', summary: presentation.name, content: '', createdAt: result?.created_at ?? record.started_at,
          status: (result || deliveries.length > 0) ? 'completed' : record.status === 'completed' ? 'running' : record.status,
          records: [], resultEstimateTokens: deliveries[0]?.estimatedTokens,
          toolElapsedMs: elapsed,
          toolName: presentation.name, toolArguments: presentation.arguments, toolResult: result?.content ?? deliveries[0]?.content })
      }
      const requestMessages: unknown = record.request_snapshot.messages
      for (const value of Array.isArray(requestMessages) ? requestMessages : []) {
        const message = object(value)
        if (!message || typeof message.content !== 'string') continue
        const blocks = message.content.match(/<user_memory\b[^>]*>[\s\S]*?<\/user_memory>/g) ?? []
        for (const block of blocks) {
          const source = /<user_memory\s+kind="resident"/.test(block) ? 'default_context' : 'auto_recall'
          const current = memorySources.get(source)
          if (current?.blocks.includes(block)) continue
          if (current) current.blocks.push(block)
          else memorySources.set(source, { blocks: [block], record })
        }
      }
    }
    // Older records or provider snapshots may omit the prompt. Keep the recall
    // titles available in the trajectory when memory.used is the only evidence.
    if (!memorySources.size && runRecords.some(record => record.context_sources !== null)) {
      const events = props.eventsByRun?.get(runId) ?? []
      const memories = usedMemoriesFromEvents(events)
      const recalled = events.find(event => event.event_type === 'memory.used')
      if (memories.length && recalled) {
        all.push({ id: `memory:events:${runId}`, runId, sequence: recalled.sequence, turn: null,
          kind: 'memory', summary: t('nexusChat.trajectory.memoryUsedCount', { count: memories.length }),
          content: memories.map(memory => memory.content || memory.kind).join('\n\n'),
          createdAt: recalled.occurred_at, status: 'completed', records: [] })
      }
    }
    for (const [source, memory] of memorySources) {
      const runInput = orderedMessages.find(message => message.role === 'user')
      const count = memory.blocks.reduce((total, block) => {
        const entries = block.match(/^-\s+/gm)?.length ?? 0
        return total + Math.max(entries, 1)
      }, 0)
      all.push({ id: `memory:${source}:${runId}`, runId, sequence: runInput ? runInput.sequence + 0.1 : memory.record.sequence - 0.5,
        turn: memory.record.turn, kind: 'memory', memorySource: source,
        summary: `${source === 'default_context' ? t('nexusMemory.defaultContextIncluded') : t('nexusMemory.autoRecallUsed')} · ${t('nexusChat.trajectory.memoryUsedCount', { count })}`,
        content: memory.blocks.map(block => block.replace(/^<user_memory\b[^>]*>/, '').replace(/<\/user_memory>$/, '').trim()).join('\n\n'),
        createdAt: runInput?.created_at ?? memory.record.started_at, status: 'completed',
        // This row describes context provenance. The memory text was included in a model
        // request, but it is not itself a model request; usage belongs to the independent
        // request activity rather than this provenance row.
        records: [] })
    }
    all.push(...callActivities.values())
    for (const message of orderedMessages) {
      if (message.role === 'tool' && !matchedResults.has(message.id)) {
        all.push({ id: `tool-result:${message.id}`, runId, sequence: message.sequence, turn: null,
          kind: 'tool', summary: t('nexusChat.trajectory.toolResult'), content: message.content,
          createdAt: message.created_at, status: 'completed', records: [], toolResult: message.content })
      }
    }
    for (const record of runRecords) {
      const responseText = typeof record.response_snapshot.text === 'string' ? record.response_snapshot.text
        : typeof record.response_snapshot.content === 'string' ? record.response_snapshot.content : ''
      const compaction = record.purpose === 'context_compaction'
      const info = compactionInfo(record)
      const label = record.purpose === 'context_summary' ? t('nexusChat.trajectory.summaryRequest') : t('nexusChat.trajectory.modelRequest')
      const requestTurn = record.purpose !== 'context_summary' && record.turn > 0
        ? ` · ${t('nexusChat.trajectory.turn', { turn: record.turn })}` : ''
      all.push({ id: `${compaction ? 'compaction' : 'request'}:${record.id}`, runId, sequence: record.sequence - 0.25,
        turn: record.turn, kind: compaction ? 'compaction' : 'request',
        summary: compaction
          ? `${formatTokens(compactionNumber(info, 'tokens_before'))} → ${formatTokens(compactionNumber(info, 'tokens_after'))} · ${stateLabel(record.status)}${info.degraded_reason ? ` · ${t('nexusChat.trajectory.compactionDegraded')}` : ''}`
          : `${label} #${record.sequence}${requestTurn} · ${record.status}${record.error_code ? ` · ${record.error_code}` : ''}`,
        content: responseText, createdAt: record.started_at, status: record.status, records: [record] })
    }
  }
  return all.sort((a, b) => b.createdAt.localeCompare(a.createdAt) || b.sequence - a.sequence)
})
const activityGroups = computed(() => {
  const byRun = new Map<string, Activity[]>()
  for (const activity of activities.value) byRun.set(activity.runId, [...(byRun.get(activity.runId) ?? []), activity])
  return [...byRun.entries()]
    .sort(([leftId, left], [rightId, right]) =>
      left.at(-1)!.createdAt.localeCompare(right.at(-1)!.createdAt) || leftId.localeCompare(rightId))
    .map(([runId, items], index) => {
      const turns = new Set(items.filter(activity =>
        activity.kind === 'request' && activity.records[0]?.purpose !== 'context_summary' && (activity.turn ?? 0) > 0)
        .map(activity => activity.turn))
      return { runId, number: index + 1, turnCount: turns.size, elapsedMs: timings.value.runs.get(runId), latestAt: items[0].createdAt, activities: items.slice().reverse() }
    })
    .sort((left, right) => right.latestAt.localeCompare(left.latestAt) || right.number - left.number)
})

watch(activities, items => {
  if (!items.some(item => item.id === selectedId.value)) selectedId.value = ''
}, { immediate: true })
const selected = computed(() => activities.value.find(item => item.id === selectedId.value) ?? null)
const { memoryItems, forgettingId, forget: forgetMemory, expanded: memoryExpanded, toggle: toggleMemory } =
  useChatMemoryRow(() => selected.value?.kind === 'memory'
    ? usedMemoriesFromEvents(props.eventsByRun?.get(selected.value.runId) ?? []) : undefined)
function markdownOf(value: unknown): string {
  return typeof value === 'string' && value.trim()
    ? renderDocumentPreviewMarkdown(value)
    : ''
}
const assistantMarkdown = computed(() => selected.value?.kind === 'assistant'
  ? markdownOf(selected.value.content)
  : '')
const isModelActivity = computed(() => selected.value?.kind === 'request')
// Only an actual request row owns the request/response/definition inspector.
const inspectorRecord = computed(() => selected.value?.records[0] ?? null)
const contextSources = computed(() => inspectorRecord.value ? contextSourceRows(inspectorRecord.value) : [])
const syncStatus = computed(() => {
  const id = inspectorRecord.value?.run_id
  return id ? contextStatus(id, props.eventsByRun?.get(id) ?? []) : null
})
const preparation = computed(() => object(inspectorRecord.value?.request_snapshot.context_preparation))
const preparationHits = computed(() => {
  const hits = preparation.value?.hits
  if (!Array.isArray(hits)) return ''
  return hits.map(hit => hit === 'memory' ? t('nexusChat.trajectory.preparationMemory')
    : hit === 'skills' ? t('nexusChat.trajectory.preparationSkills') : '').filter(Boolean).join(' · ')
})
const inspectorTabs = computed(() => isModelActivity.value ? [
  { id: 'request' as const, label: t('nexusChat.trajectory.requestInfo') },
  { id: 'response' as const, label: t('nexusChat.trajectory.responseInfo') },
  { id: 'definitions' as const, label: t('nexusChat.trajectory.tools') },
] : [])
const inspectorGroups = computed(() => inspectorRecord.value ? groupRequestSegments(requestSegments(inspectorRecord.value.request_snapshot)) : [])
const inspectorCalls = computed(() => presentedToolCalls(inspectorRecord.value?.response_snapshot.tool_calls))
const inspectorDefinitions = computed(() => inspectorRecord.value ? toolDefinitions(inspectorRecord.value.request_snapshot) : [])
const inspectorResult = computed(() => {
  const text = inspectorRecord.value?.response_snapshot.text
  if (typeof text === 'string') return text
  const content = inspectorRecord.value?.response_snapshot.content
  return typeof content === 'string' ? content : ''
})
function messageRole(role: string): string {
  const keys: Record<string, string> = { system: 'nexusChat.trajectory.systemRole', developer: 'nexusChat.trajectory.developerRole', user: 'nexusChat.trajectory.activityUser', assistant: 'nexusChat.trajectory.activityAssistant' }
  const key = keys[role]
  return key ? t(key) : role || t('nexusChat.trajectory.unknownRole')
}
/** Keep keyboard selection and focus together across currently available inspector tabs. */
function navigateInspector(event: KeyboardEvent): void {
  const tabs = inspectorTabs.value
  const current = tabs.findIndex(tab => tab.id === inspectorTab.value)
  const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
    : event.key === 'ArrowRight' ? (current + 1) % tabs.length
    : event.key === 'ArrowLeft' ? (current + tabs.length - 1) % tabs.length : -1
  const next = tabs[index]
  if (!next) return
  event.preventDefault()
  inspectorTab.value = next.id
  const navigation = event.currentTarget as HTMLElement
  navigation.querySelector<HTMLElement>(`[data-inspector-tab="${next.id}"]`)?.focus()
}
const totalSessionTokens = computed(() => {
  const totals = new Map<string, number>()
  for (const record of props.records) {
    if (record.run_total_tokens !== null) totals.set(record.run_id, Math.max(totals.get(record.run_id) ?? 0, record.run_total_tokens))
  }
  return [...totals.values()].reduce((sum, value) => sum + value, 0)
})
const modelRecords = computed(() => props.records.filter(isModelRequest))
const requestCount = computed(() => modelRecords.value.length)
function reportedRead(record: typeof modelRecords.value[number]) {
  if (record.response_snapshot.cache_read_reported === false) return null
  return record.usage.cache_read ?? record.usage.cached_tokens ?? null
}
const measured = computed(() => modelRecords.value.flatMap(record => {
  const read = reportedRead(record)
  if (typeof read !== 'number') return []
  const total = requestTokens(record)
  const output = record.usage.output ?? record.usage.output_tokens
  const normalized = record.response_snapshot.input_tokens_total
  const input = typeof normalized === 'number' ? normalized
    : total !== null && typeof output === 'number' ? total - output : record.usage.input ?? record.usage.input_tokens
  return typeof input === 'number' && input >= read ? [{ read, input }] : []
}))
const cacheReadTokens = computed(() => measured.value.length
  ? measured.value.reduce((sum, row) => sum + row.read, 0) : null)
const inputTokens = computed(() => measured.value.reduce((sum, row) => sum + row.input, 0))
const diagnosticKeys = ['authorization_ms', 'history_ms', 'history_hits', 'history_rows', 'catalog_ms', 'projection_ms', 'assembly_ms', 'estimate_ms', 'first_token_ms', 'model_ms', 'common_messages', 'tools', 'system', 'skills', 'knowledge', 'resident', 'recall', 'working', 'summary', 'result', 'input', 'history', 'dynamic']
const diagnostics = computed(() => object(inspectorRecord.value?.request_snapshot.diagnostics))
const diagnosticRows = computed(() => {
  if (!diagnostics.value) return []
  const values = { ...preparation.value, ...diagnostics.value, ...inspectorRecord.value?.response_snapshot }
  const layers = object(diagnostics.value.layers) ?? {}
  const rows: { label: string, value: string }[] = []
  for (const key of diagnosticKeys) {
    const value = values[key] ?? layers[key]
    if (typeof value === 'number') rows.push({ label: t('nexusChat.trajectory.diag_' + key),
      value: formatTokens(value) + (key.endsWith('_ms') ? ' ' + t('nexusChat.trajectory.milliseconds') : '') })
  }
  return rows
})
const cacheHitRate = computed(() => inputTokens.value > 0 && cacheReadTokens.value !== null
  ? Math.round(cacheReadTokens.value / inputTokens.value * 100) : null)

function formatTokens(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : new Intl.NumberFormat().format(value)
}
function activityTokens(activity: Activity): string | null {
  if (activity.kind === 'tool') {
    return activity.resultEstimateTokens !== undefined
      ? `${formatTokens(activity.resultEstimateTokens)} ${t('nexusChat.trajectory.resultEstimateShort')}` : null
  }
  if (activity.kind === 'user' || activity.kind === 'assistant' || activity.kind === 'compaction') return null
  if (activity.kind === 'memory') {
    const estimate = Math.ceil(activity.content.length / 3)
    return `${formatTokens(estimate)} ${t('nexusChat.trajectory.tokensEstimated')}`
  }
  const usageRecords = activity.records.filter(record => requestTokens(record) !== null || typeof record.usage.input === 'number' || typeof record.usage.output === 'number')
  if (usageRecords.length) {
    const total = usageRecords.reduce((sum, record) => sum + (requestTokens(record) ?? (record.usage.input ?? 0) + (record.usage.output ?? 0)), 0)
    return `${formatTokens(total)} ${t(usageRecords.every(record => requestTokens(record) !== null)
      ? 'nexusChat.trajectory.tokensActual' : 'nexusChat.trajectory.legacyUsageSubtotal')}`
  }
  const estimate = activity.records.reduce((sum, record) => sum + record.input_estimate_tokens, 0)
  return estimate > 0 ? `${formatTokens(estimate)} ${t('nexusChat.trajectory.tokensEstimated')}` : null
}
function activityLabel(kind: Activity['kind']): string {
  if (kind === 'compaction') return t('nexusChat.trajectory.contextCompaction')
  if (kind === 'request') return t('nexusChat.trajectory.modelRequest')
  if (kind === 'user') return t('nexusChat.trajectory.activityUser')
  if (kind === 'assistant') return t('nexusChat.trajectory.activityAssistant')
  if (kind === 'memory') return t('nexusChat.trajectory.memoryRecall')
  return t('nexusChat.trajectory.activityTool')
}
function stateLabel(status: string): string {
  return t(`nexusChat.trajectory.${status === 'running' ? 'compactionRunning' : status === 'failed' ? 'compactionFailed' : 'compactionCompleted'}`)
}
function rowLabel(activity: Activity): string {
  if (activity.kind === 'compaction') return t(`nexusChat.trajectory.phase_${compactionPhaseLabel(compactionInfo(activity.records[0]!))}`)
  return activity.records[0]?.purpose === 'context_summary' ? t('nexusChat.trajectory.summaryRequest') : activityLabel(activity.kind)
}
const selectedCompaction = computed(() => inspectorRecord.value ? compactionInfo(inspectorRecord.value) : {})
const compactionMetrics = computed(() => {
  const info = selectedCompaction.value
  return ['tokens_before', 'tokens_after', 'trigger_tokens', 'target_tokens', 'omitted_messages', 'tool_results_changed', 'summary_result_tokens', 'summary_acceptance_tokens', 'protected_tokens', 'source_records', 'complete_records', 'partial_records', 'omitted_records', 'summary_attempts', 'summary_target_tokens', 'summary_output_tokens', 'summary_model_window', 'summary_max_chars'].filter(key => ['tokens_before', 'tokens_after', 'trigger_tokens', 'target_tokens', 'omitted_messages'].includes(key) || compactionNumber(info, key) !== null).map(key => ({
    key, label: t(`nexusChat.trajectory.compaction_${key}`), value: formatTokens(compactionNumber(info, key)),
  }))
})
function compactionTerm(key: string): string {
  const value = selectedCompaction.value[key]
  if (typeof value !== 'string' || !value) return '—'
  const translation = `nexusChat.trajectory.compaction_${value}`
  return te(translation) ? t(translation) : value
}
const summaryChildren = computed(() => activities.value.filter(activity => activity.kind === 'request'
  && activity.records[0]?.request_snapshot.parent_record_id === inspectorRecord.value?.id))
const summaryParent = computed(() => activities.value.find(activity => activity.kind === 'compaction'
  && activity.records[0]?.id === inspectorRecord.value?.request_snapshot.parent_record_id))
function displayTool(name: string): string {
  return toolDisplayName(name, key => t(key), te)
}
function toggleGroup(id: string): void {
  const next = new Set(collapsedGroups.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsedGroups.value = next
}
function selectActivity(activity: Activity): void {
  selectedId.value = activity.id
  inspectorTab.value = 'request'
}
function duration(record: RunTrajectoryRecord): string {
  if (!record.completed_at) return '—'
  const elapsed = Math.max(0, new Date(record.completed_at).getTime() - new Date(record.started_at).getTime())
  return `${new Intl.NumberFormat().format(elapsed)} ${t('nexusChat.trajectory.milliseconds')}`
}
</script>

<template>
  <section class="trajectory" data-testid="chat-trajectory" :aria-label="t('nexusChat.trajectory.title')">
    <div class="trajectory__overview" aria-label="轨迹统计">
      <div class="trajectory__stat"><span>{{ t('nexusChat.trajectory.requests') }}</span><strong>{{ formatTokens(requestCount) }}</strong><small>{{ t('nexusChat.trajectory.modelRequest') }}</small></div>
      <div class="trajectory__stat"><span>{{ t('nexusChat.trajectory.totalTokens') }}</span><strong>{{ formatTokens(totalSessionTokens) }}</strong><small>{{ t('nexusChat.trajectory.sessionTotalHint') }}</small></div>
      <div class="trajectory__stat"><span>{{ t('nexusChat.trajectory.cacheHits') }}</span><strong>{{ formatTokens(cacheReadTokens) }}</strong><small>{{ cacheHitRate === null ? t('nexusChat.trajectory.cacheRateUnknown') : t('nexusChat.trajectory.cacheRate', { rate: cacheHitRate }) }}</small></div>
    </div>
    <t-alert v-if="error" theme="error" :message="t('nexusChat.trajectory.loadFailed')">
      <template #operation><t-button variant="text" @click="emit('retry')">{{ t('common.retry') }}</t-button></template>
    </t-alert>
    <t-loading class="trajectory__loading" :loading="loading && records.length === 0 && messages.length === 0">
      <t-empty v-if="!loading && activities.length === 0" :description="t('nexusChat.trajectory.empty')" />
      <div v-else class="trajectory__split" :class="{ 'trajectory__split--inspector': !!selected }">
        <div class="trajectory__table-scroll">
          <table class="trajectory__table">
            <colgroup><col class="trajectory__kind-column"><col><col class="trajectory__time-column"><col class="trajectory__token-column"></colgroup>
            <thead><tr><th>{{ t('nexusChat.trajectory.record') }}</th><th>{{ t('nexusChat.trajectory.content') }}</th><th>{{ t('nexusChat.trajectory.timeHeader') }}</th><th>{{ t('nexusChat.trajectory.tokensHeader') }}</th></tr></thead>
            <tbody v-for="group in activityGroups" :key="group.runId" :data-run-id="group.runId">
              <tr class="trajectory__run-row">
                <td colspan="2">
                  <button type="button" class="trajectory__run-toggle" :title="group.runId"
                    :aria-expanded="!collapsedGroups.has(group.runId)" @click="toggleGroup(group.runId)">
                    <span class="trajectory__chevron" :class="{ 'trajectory__chevron--collapsed': collapsedGroups.has(group.runId) }" aria-hidden="true"></span>
                    Run {{ group.number }}<template v-if="group.turnCount"> · {{ t('nexusChat.trajectory.turnCount', { count: group.turnCount }) }}</template>
                    <span v-if="group.elapsedMs !== undefined"> · {{ formatRunDuration(group.elapsedMs, locale) }}</span>
                  </button>
                </td>
                <td class="trajectory__time" :title="group.latestAt">{{ formatMessageTimestamp(group.latestAt) || '—' }}</td>
                <td></td>
              </tr>
              <tr v-for="activity in group.activities" v-show="!collapsedGroups.has(group.runId)"
                :key="activity.id" class="trajectory__activity-row" :aria-selected="activity.id === selectedId"
                :data-kind="activity.kind" :data-status="activity.status" tabindex="0"
                @click="selectActivity(activity)" @keydown.enter.prevent="selectActivity(activity)"
                @keydown.space.prevent="selectActivity(activity)">
                <td class="trajectory__kind" :title="activity.turn ? t('nexusChat.trajectory.turn', { turn: activity.turn }) : activity.createdAt"><strong>{{ rowLabel(activity) }}</strong></td>
                <td class="trajectory__summary" :title="activity.summary"><span>{{ activity.kind === 'tool' && activity.toolName ? displayTool(activity.toolName) : activity.summary }}</span></td>
                <td class="trajectory__time" :title="activity.createdAt">{{ formatMessageTimestamp(activity.createdAt) || '—' }}</td>
                <td class="trajectory__tokens" :title="activityTokens(activity) ?? ''"><span v-if="activityTokens(activity)">{{ activityTokens(activity) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
        <aside v-if="selected" class="trajectory__inspector" data-testid="trajectory-inspector">
          <header>
            <t-button v-if="summaryParent" variant="text" @click="selectActivity(summaryParent)">{{ t('nexusChat.trajectory.contextCompaction') }} #{{ summaryParent.records[0]?.sequence }}</t-button>
            <h2>{{ rowLabel(selected) }}<template v-if="selected.toolName"> · {{ displayTool(selected.toolName) }}</template></h2>
            <small v-if="isModelActivity && inspectorRecord">#{{ inspectorRecord.sequence }} · {{ inspectorRecord.status }}</small>
          </header>
          <div class="trajectory__inspector-body">
          <template v-if="selected.kind === 'user' || selected.kind === 'memory'">
            <div class="trajectory__body trajectory__markdown" data-testid="trajectory-content" v-html="markdownOf(selected.content)"></div>
            <ChatMemoryStep v-if="selected.kind === 'memory' && memoryItems.length"
              variant="root" :memories="memoryItems" :expanded="memoryExpanded" :forgetting-id="forgettingId"
              @toggle="toggleMemory" @forget="forgetMemory" />
          </template>
          <div v-else-if="selected.kind === 'assistant'" class="trajectory__body trajectory__markdown" data-testid="trajectory-content" v-html="assistantMarkdown"></div>
          <section v-else-if="selected.kind === 'compaction'" data-testid="trajectory-compaction">
            <p role="status">{{ stateLabel(selected.status) }}</p>
            <div class="trajectory__metrics">
              <div v-for="metric in compactionMetrics" :key="metric.key"><span>{{ metric.label }}</span><strong>{{ metric.value }}</strong></div>
              <div><span>{{ t('nexusChat.trajectory.compactionReason') }}</span><strong>{{ compactionTerm('reason') }}</strong></div>
              <div><span>{{ t('nexusChat.trajectory.compactionStrategy') }}</span><strong>{{ compactionTerm('strategy') }}</strong></div>
            </div>
            <p class="trajectory__pending">{{ t(`nexusChat.trajectory.${compactionPhaseLabel(selectedCompaction) === 'tool' ? 'toolPruneHint' : summaryChildren.length || selectedCompaction.model_called === true ? 'modelSummaryHint' : compactionPhaseLabel(selectedCompaction) === 'history' && selectedCompaction.model_called === false ? 'historyExcerptHint' : 'compactionEstimateHint'}`) }}</p>
            <p v-if="selectedCompaction.degraded_reason" class="trajectory__pending">{{ t('nexusChat.trajectory.compactionDegraded') }} · {{ compactionTerm('degraded_reason') }}</p>
            <p v-if="selectedCompaction.checkpoint_saved === true">{{ t('nexusChat.trajectory.compaction_checkpoint_saved') }}</p>
            <p v-if="selectedCompaction.checkpoint_saved === false">{{ t('nexusChat.trajectory.compaction_checkpoint_not_saved') }}</p>
            <p v-if="selectedCompaction.changed === false">{{ t('nexusChat.trajectory.compactionUnchanged') }}</p>
            <p v-if="inspectorRecord?.error_code" class="trajectory__error" role="alert">{{ inspectorRecord.error_code }}</p>
            <h3>{{ t('nexusChat.trajectory.compactionResult') }}</h3>
            <TrajectoryValue v-if="selected.content" :value="selected.content" markdown />
            <p v-else class="trajectory__empty">—</p>
            <t-button v-for="child in summaryChildren" :key="child.id" variant="text" @click="selectActivity(child)">{{ t('nexusChat.trajectory.summaryRequest') }} #{{ child.records[0]?.sequence }}</t-button>
          </section>
          <section v-else-if="selected.kind === 'tool'" class="trajectory__tool-item">
            <p v-if="selected.toolElapsedMs !== undefined" data-testid="trajectory-tool-elapsed">
              {{ t('nexusChat.trajectory.duration') }} · {{ new Intl.NumberFormat().format(selected.toolElapsedMs) }} {{ t('nexusChat.trajectory.milliseconds') }}
            </p>
            <section class="trajectory__detail-section">
              <h3>{{ t('nexusChat.trajectory.toolCallContent') }}</h3>
              <div v-if="selected.toolArguments !== undefined" data-testid="trajectory-tool-call">
                <strong>{{ displayTool(selected.toolName ?? selected.summary) }}</strong>
                <TrajectoryValue :value="readableValue(selected.toolArguments)" />
              </div>
              <p v-else class="trajectory__empty">—</p>
            </section>
            <section class="trajectory__detail-section">
              <h3>{{ t('nexusChat.trajectory.toolResult') }}</h3>
              <TrajectoryValue v-if="selected.toolResult !== undefined" :value="selected.toolResult" parse-text markdown data-testid="trajectory-tool-result" />
              <p v-else class="trajectory__pending" role="status">{{ t('nexusChat.trajectory.resultPending') }}</p>
            </section>
          </section>
          <div v-else-if="isModelActivity" class="trajectory__inspector-tabs">
            <nav class="trajectory__inspector-nav" role="tablist" :aria-label="t('nexusChat.trajectory.details')" @keydown="navigateInspector">
              <t-button v-for="tab in inspectorTabs" :key="tab.id" role="tab" variant="text"
                :id="`trajectory-inspector-tab-${tab.id}`" :data-inspector-tab="tab.id"
                :theme="inspectorTab === tab.id ? 'primary' : 'default'" :aria-selected="inspectorTab === tab.id"
                :aria-controls="`trajectory-inspector-panel-${tab.id}`" :tabindex="inspectorTab === tab.id ? 0 : -1"
                @click="inspectorTab = tab.id">{{ tab.label }}</t-button>
            </nav>
            <section v-if="inspectorTab === 'request'" id="trajectory-inspector-panel-request" role="tabpanel" aria-labelledby="trajectory-inspector-tab-request">
              <template v-if="inspectorRecord">
                <div class="trajectory__metrics">
                  <div v-if="contextSources.length" class="trajectory__sources" data-testid="trajectory-sources">
                    <span>{{ t('nexusChat.trajectory.runSources') }}</span>
                    <strong>{{ contextSources.map(row => t('nexusChat.trajectory.sources.' + row.key) + ' × ' + row.count).join(' · ') }}</strong>
                  </div>
                  <template v-if="syncStatus">
                    <div v-if="contextSources.length && syncStatus.sourceCount !== null"><span>{{ t('nexusChat.trajectory.contextBlocks') }}</span><strong>{{ syncStatus.sourceCount }}</strong></div>
                    <div v-if="syncStatus.rebuilt || syncStatus.confirmedSequence !== null" role="status" aria-atomic="true">
                      <span>{{ t(syncStatus.rebuilt ? 'nexusChat.trajectory.rebuiltThread' : 'nexusChat.trajectory.threadSync') }}</span>
                      <strong>{{ syncStatus.confirmedSequence === null ? '—' : '#' + syncStatus.confirmedSequence }}</strong>
                    </div>
                  </template>
                  <div><span>{{ t('nexusChat.trajectory.inputEstimate') }}</span><strong>{{ formatTokens(inspectorRecord.input_estimate_tokens) }}</strong></div>
                  <div><span>{{ t('nexusChat.trajectory.actualUsage') }}</span><strong>{{ formatTokens(inspectorRecord.usage.input ?? inspectorRecord.usage.input_tokens) }} / {{ formatTokens(inspectorRecord.usage.output ?? inspectorRecord.usage.output_tokens) }}</strong></div>
                  <div><span>{{ t('nexusChat.trajectory.actualTotal') }}</span><strong>{{ formatTokens(requestTokens(inspectorRecord)) }}</strong></div>
                  <div><span>{{ t('nexusChat.trajectory.cacheHits') }}</span><strong>{{ formatTokens(reportedRead(inspectorRecord)) }}</strong></div>
                  <div><span>{{ t('nexusChat.trajectory.duration') }}</span><strong>{{ duration(inspectorRecord) }}</strong></div>
                  <div v-if="preparation"><span>{{ t('nexusChat.trajectory.preparationDuration') }}</span><strong>{{ formatTokens(typeof preparation.milliseconds === 'number' ? preparation.milliseconds : null) }} {{ t('nexusChat.trajectory.milliseconds') }}</strong></div>
                  <div v-if="preparation"><span>{{ t('nexusChat.trajectory.preparationCache') }}</span><strong>{{ preparationHits || t('nexusChat.trajectory.preparationMiss') }}</strong></div>
                </div>
                <details v-if="diagnostics" class="trajectory__diagnostics">
                  <summary>{{ t('nexusChat.trajectory.diag_title') }}</summary>
                  <div>{{ t('nexusChat.trajectory.diag_change') }} · {{ t('nexusChat.trajectory.diag_' + diagnostics.change) }}</div>
                  <div v-for="row in diagnosticRows" :key="row.label">{{ row.label }} · {{ row.value }}</div>
                </details>
                <div data-testid="trajectory-request" class="trajectory__sections">
                  <article v-for="(group, index) in inspectorGroups" :key="index" class="trajectory__segment" :data-segment-kind="group.kind">
                    <template v-if="group.kind === 'conversation'">
                      <h3>{{ messageRole(group.role) }}</h3>
                      <TrajectoryValue :value="group.content" markdown />
                    </template>
                    <template v-else-if="group.kind === 'result'">
                      <h3>{{ t('nexusChat.trajectory.toolResult') }}<template v-if="group.name"> · {{ displayTool(group.name) }}</template></h3>
                      <TrajectoryValue :value="group.content" markdown />
                    </template>
                    <template v-else>
                      <h3>{{ t('nexusChat.trajectory.toolCalls') }}</h3>
                      <ol class="trajectory__calls">
                        <li v-for="(call, callIndex) in group.calls" :key="`${callIndex}:${call.call.id || callIndex}`"
                          class="trajectory__calls-item" data-testid="trajectory-request-call">
                          <div class="trajectory__calls-head">
                            <span class="trajectory__calls-index">{{ callIndex + 1 }}</span>
                            <strong class="trajectory__calls-name">{{ displayTool(call.call.name) }}</strong>
                          </div>
                          <div class="trajectory__calls-field">
                            <span class="trajectory__calls-label">{{ t('nexusChat.trajectory.toolArguments') }}</span>
                            <TrajectoryValue :value="call.call.arguments" />
                          </div>
                          <div class="trajectory__calls-field" data-testid="trajectory-request-result">
                            <span class="trajectory__calls-label">{{ t('nexusChat.trajectory.toolResult') }}</span>
                            <TrajectoryValue v-if="call.result" :value="call.result.content" markdown />
                            <p v-else class="trajectory__pending" role="status">{{ t('nexusChat.trajectory.resultPending') }}</p>
                          </div>
                        </li>
                      </ol>
                    </template>
                  </article>
                  <p v-if="inspectorGroups.length === 0" class="trajectory__empty">{{ t('nexusChat.trajectory.emptyMessages') }}</p>
                </div>
              </template>
              <p v-else class="trajectory__empty">{{ t('nexusChat.trajectory.requestUnavailable') }}</p>
            </section>
            <section v-if="inspectorTab === 'response'" id="trajectory-inspector-panel-response" role="tabpanel" aria-labelledby="trajectory-inspector-tab-response">
              <div data-testid="trajectory-response" class="trajectory__sections">
                <section class="trajectory__segment" data-testid="trajectory-returned-result">
                  <h3>{{ t('nexusChat.trajectory.returnedResult') }}</h3>
                  <TrajectoryValue v-if="inspectorResult" :value="inspectorResult" parse-text markdown />
                  <p v-else class="trajectory__empty">{{ t('nexusChat.trajectory.noResponse') }}</p>
                </section>
                <section class="trajectory__segment" data-testid="trajectory-response-calls">
                  <h3>{{ t('nexusChat.trajectory.toolCalls') }}</h3>
                  <article v-for="(call, index) in inspectorCalls" :key="`${index}:${call.id}`" class="trajectory__call" data-testid="trajectory-response-call">
                    <h4>{{ displayTool(call.name) }}</h4>
                    <TrajectoryValue :value="call.arguments" />
                  </article>
                  <p v-if="inspectorCalls.length === 0" class="trajectory__empty">{{ t('nexusChat.trajectory.emptyToolCalls') }}</p>
                </section>
              </div>
              <p v-if="inspectorRecord?.status === 'completed' && inspectorRecord.response_snapshot.accepted === false" class="trajectory__pending">{{ t('nexusChat.trajectory.summaryDiscarded') }}</p>
              <p v-if="inspectorRecord?.error_code" class="trajectory__error" role="alert">{{ inspectorRecord.error_code }}</p>
            </section>
            <section v-if="inspectorTab === 'definitions'" id="trajectory-inspector-panel-definitions" role="tabpanel" aria-labelledby="trajectory-inspector-tab-definitions">
              <div data-testid="trajectory-definitions" class="trajectory__sections">
                <article v-for="(definition, index) in inspectorDefinitions" :key="`${index}:${definition.name}`" class="trajectory__segment">
                  <h3>{{ displayTool(definition.name) }}</h3>
                  <div v-if="definition.description" class="trajectory__markdown" v-html="markdownOf(definition.description)"></div>
                </article>
                <p v-if="inspectorDefinitions.length === 0" class="trajectory__empty">{{ t('nexusChat.trajectory.emptyDefinitions') }}</p>
              </div>
            </section>
          </div>
          </div>
        </aside>
      </div>
    </t-loading>
  </section>
</template>

<style scoped>
.trajectory { color: var(--td-text-color-primary); flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 12px; padding: 14px 18px; box-sizing: border-box; }
.trajectory__overview { display: grid; flex: 0 0 auto; grid-template-columns: repeat(3, minmax(120px, 168px)); gap: 10px; }
.trajectory__stat { display: flex; min-height: 56px; flex-direction: column; justify-content: center; gap: 2px; padding: 6px 12px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); background: var(--td-bg-color-container); box-shadow: var(--app-shadow-sm); }
.trajectory__loading { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.trajectory__stat span, .trajectory__stat small, .trajectory__table small, .trajectory__inspector header small { color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }
.trajectory__stat strong { font-size: var(--app-text-lg); line-height: 1.2; font-variant-numeric: tabular-nums; }
.trajectory__split { display: flex; flex: 1; min-height: 0; overflow: hidden; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); background: var(--td-bg-color-container); }
.trajectory__table-scroll { flex: 1; min-width: 0; min-height: 0; overflow: auto; border-right: 1px solid var(--td-component-stroke); }
.trajectory__table { min-width: 640px; width: 100%; table-layout: fixed; border-collapse: collapse; text-align: left; font-size: var(--app-text-sm); }
.trajectory__kind-column { width: 104px; }
.trajectory__time-column { width: 136px; }
.trajectory__token-column { width: 88px; }
.trajectory__table th { position: sticky; top: 0; z-index: 1; padding: 7px 8px; background: var(--td-bg-color-secondarycontainer); color: var(--td-text-color-secondary); font-weight: 550; font-size: 13px; line-height: 16px; }
.trajectory__table td { height: 30px; max-width: 0; box-sizing: border-box; padding: 0 8px; border-top: 1px solid var(--td-component-stroke); vertical-align: middle; line-height: 28px; }
.trajectory__table tbody tr { cursor: pointer; }
.trajectory__table tbody tr:hover { background: var(--td-bg-color-container-hover); }
.trajectory__table tbody tr[aria-selected="true"] { background: var(--td-brand-color-light-active); }
.trajectory__table tbody tr:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: -2px; }
.trajectory__table .trajectory__run-row td { background: var(--td-brand-color-light); }
.trajectory__table .trajectory__run-row td:first-child { padding: 0; }
.trajectory__run-toggle { display: block; width: 100%; min-height: 30px; padding: 0 8px; border: 0; background: transparent; color: var(--td-text-color-primary); font: inherit; font-weight: 600; text-align: left; cursor: pointer; }
.trajectory__run-toggle:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: -2px; }
.trajectory__table .trajectory__activity-row td:first-child { border-left: 1px solid var(--td-component-stroke); padding-left: 19px; }
.trajectory__table .trajectory__activity-row .trajectory__summary { padding-left: 18px; }
.trajectory__table .trajectory__kind strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; font-weight: 500; }
.trajectory__chevron { display: inline-block; width: 7px; height: 7px; margin: 0 9px 2px 2px; border-right: 2px solid currentColor; border-bottom: 2px solid currentColor; color: var(--td-brand-color); transform: rotate(45deg); transition: transform 120ms ease; }
.trajectory__chevron--collapsed { transform: rotate(-45deg); }
.trajectory__summary, .trajectory__tokens { overflow: hidden; }
.trajectory__time { overflow: hidden; color: var(--td-text-color-secondary); font-size: 11px; font-variant-numeric: tabular-nums; text-overflow: ellipsis; white-space: nowrap; }
.trajectory__summary span, .trajectory__tokens span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; line-height: 14px; }
.trajectory__summary span { font-size: 12px; }
.trajectory__activity-row:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: -2px; }
.trajectory__tokens { color: var(--td-text-color-secondary); font-size: 11px; font-variant-numeric: tabular-nums; }
.trajectory__inspector { flex: 0 0 auto; width: min(42%, 560px); min-width: 320px; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.trajectory__inspector > header { flex: 0 0 auto; padding: 14px 14px 10px; }
.trajectory__inspector-body { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: auto; padding: 0 14px 14px; }
.trajectory__inspector-tabs { min-height: 0; }
.trajectory__inspector-nav { position: sticky; top: 0; z-index: 1; display: flex; flex-wrap: wrap; gap: 4px; padding-bottom: 8px; border-bottom: 1px solid var(--td-component-stroke); background: var(--td-bg-color-container); }
.trajectory__inspector-nav [aria-selected="true"] { box-shadow: inset 0 -2px var(--td-brand-color); }
.trajectory__sections { display: grid; gap: 10px; margin-top: 12px; }
.trajectory__segment { min-width: 0; padding: 10px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-sm); }
.trajectory__segment h3, .trajectory__segment h4 { overflow-wrap: anywhere; margin: 0 0 6px; font-size: var(--app-text-sm); }
.trajectory__segment h4 { margin-top: 10px; color: var(--td-text-color-secondary); }
.trajectory__segment p { white-space: pre-wrap; overflow-wrap: anywhere; }
.trajectory__call + .trajectory__call { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--td-component-stroke); }
.trajectory__calls { display: grid; margin: 0; padding: 0; list-style: none; }
.trajectory__calls-item { min-width: 0; padding: 10px 0; }
.trajectory__calls-item + .trajectory__calls-item { border-top: 1px solid var(--td-component-stroke); }
.trajectory__calls-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.trajectory__calls-index { flex: 0 0 auto; min-width: 18px; height: 18px; display: inline-flex; align-items: center; justify-content: center; padding: 0 5px; border-radius: 999px; color: var(--td-brand-color); background: var(--td-brand-color-light); font-size: var(--app-text-xs); font-variant-numeric: tabular-nums; }
.trajectory__calls-name { min-width: 0; overflow-wrap: anywhere; font-size: var(--app-text-sm); font-weight: 600; }
.trajectory__calls-field { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 10px; align-items: start; }
.trajectory__calls-field + .trajectory__calls-field { margin-top: 6px; padding-top: 6px; border-top: 1px solid var(--td-component-stroke); }
.trajectory__calls-label { flex: 0 0 auto; color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }
.trajectory__inspector header h2 { margin: 0 0 3px; font-size: var(--app-text-md); }
.trajectory__metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; margin: 12px 0; }
.trajectory__metrics div { display: grid; gap: 3px; min-width: 0; padding: 8px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-sm); }
.trajectory__sources { grid-column: 1 / -1; }
.trajectory__metrics span { color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }
.trajectory__metrics strong { overflow-wrap: anywhere; font-size: var(--app-text-sm); font-variant-numeric: tabular-nums; }
.trajectory__detail-section { margin-top: 8px; padding-top: 10px; border-top: 1px solid var(--td-component-stroke); }
.trajectory__detail-section h3 { margin: 0 0 8px; font-size: var(--app-text-sm); font-weight: 600; }
.trajectory__snapshot { margin-top: 10px; }
.trajectory__snapshot h4 { margin: 0 0 6px; font-size: var(--app-text-xs); font-weight: 600; color: var(--td-text-color-secondary); }
.trajectory__tool-item p { margin: 6px 0 10px; }
.trajectory__tool-item p strong { font-size: var(--app-text-xs); }
.trajectory__pending, .trajectory__empty { color: var(--td-text-color-secondary); }
.trajectory__message { margin: 7px 0; padding: 8px; border-radius: var(--app-radius-sm); background: var(--td-bg-color-secondarycontainer); }
.trajectory__body { flex: 1; min-height: 0; height: auto; overflow: auto; margin: 6px 0 0; }
.trajectory pre { white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.55 var(--app-font-mono); }
.trajectory__markdown { overflow-wrap: anywhere; line-height: 1.6; font-size: var(--app-text-sm); }
.trajectory__markdown :deep(p) { margin: 0 0 8px; }
.trajectory__markdown :deep(h1), .trajectory__markdown :deep(h2), .trajectory__markdown :deep(h3), .trajectory__markdown :deep(h4), .trajectory__markdown :deep(h5), .trajectory__markdown :deep(h6) { margin: 12px 0 6px; font-weight: 600; line-height: 1.3; }
.trajectory__markdown :deep(h1) { font-size: 1.4em; }
.trajectory__markdown :deep(h2) { font-size: 1.3em; }
.trajectory__markdown :deep(h3) { font-size: 1.2em; }
.trajectory__markdown :deep(h4) { font-size: 1.1em; }
.trajectory__markdown :deep(h5), .trajectory__markdown :deep(h6) { font-size: 1em; }
.trajectory__markdown :deep(ul), .trajectory__markdown :deep(ol) { margin: 0 0 8px; padding-left: 20px; }
.trajectory__markdown :deep(li) { margin: 2px 0; }
.trajectory__markdown :deep(blockquote) { margin: 0 0 8px; padding: 4px 12px; border-left: 3px solid var(--td-component-stroke); color: var(--td-text-color-secondary); }
.trajectory__markdown :deep(code) { padding: 2px 4px; background: var(--td-bg-color-secondarycontainer); border-radius: 3px; font-family: var(--app-font-mono); font-size: 0.9em; }
.trajectory__markdown :deep(pre) { margin: 0 0 8px; padding: 10px; background: var(--td-bg-color-secondarycontainer); border-radius: var(--app-radius-sm); overflow: auto; }
.trajectory__markdown :deep(pre code) { padding: 0; background: transparent; }
.trajectory__markdown :deep(a) { color: var(--td-brand-color); }
.trajectory__markdown :deep(img) { max-width: 100%; }
.trajectory__markdown :deep(table) { border-collapse: collapse; margin: 0 0 8px; }
.trajectory__markdown :deep(th), .trajectory__markdown :deep(td) { padding: 4px 8px; border: 1px solid var(--td-component-stroke); }
.trajectory__markdown :deep(hr) { border: 0; border-top: 1px solid var(--td-component-stroke); margin: 12px 0; }
.trajectory__markdown :deep(.task-checkbox) { display: inline-block; width: 12px; height: 12px; margin-right: 6px; border: 1px solid var(--td-component-stroke); border-radius: 3px; vertical-align: -1px; }
.trajectory__markdown :deep(.task-checkbox.checked) { background: var(--td-brand-color); border-color: var(--td-brand-color); }
.trajectory__error { color: var(--td-error-color); }
@media (max-width: 900px) { .trajectory { overflow: auto; } .trajectory__overview { grid-template-columns: repeat(3, minmax(92px, 1fr)); } .trajectory__split--inspector { flex-direction: column; } .trajectory__inspector { width: 100%; min-width: 0; flex: 1 1 auto; border-top: 1px solid var(--td-component-stroke); } .trajectory__table-scroll { flex: 1 1 auto; border-right: 0; border-bottom: 1px solid var(--td-component-stroke); } }
.trajectory__diagnostics { line-height: 1.8; overflow-wrap: anywhere; }
.trajectory__diagnostics summary { cursor: pointer; font-weight: 600; }
.trajectory__diagnostics[open] { columns: 2 180px; }
.trajectory__diagnostics[open] summary { column-span: all; }
</style>
