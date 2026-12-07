<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ChatTimelineIcon from '@/components/ChatTimelineIcon.vue'
import type { ChatAssistantRow } from '@/utils/nexusChatTranscript'
import type { AgentStreamAnswer, AgentStreamEvent } from '@/utils/nexusAgentEvents'
import { collectRunProcess, formatRunDuration, partitionRunReplies, presentReplyAnswer } from '@/utils/nexusRunReplies'
import { useChatDisplayStore } from '@/stores/chatDisplay'
import AgentStreamDisplay from './AgentStreamDisplay.vue'
import BotMessage from './botmsg.vue'

const props = defineProps<{
  row: ChatAssistantRow
  assistantName: string
  sessionId: string
  userQuery: string
  firstEnter: boolean
  compact: boolean
}>()
const emit = defineEmits<{ fork: [id: string]; rewind: [id: string]; scrollBottom: [] }>()
const { t, locale } = useI18n()
const display = useChatDisplayStore()

/** Entire Run's aggregated process steps stay collapsed under the heading by default. */
const stepsExpanded = ref(false)
const nowMs = ref(Date.now())
let elapsedTimer: ReturnType<typeof setInterval> | null = null

const isActivelyRunning = computed(() => (
  !props.row.is_completed
  && props.row.started_at_ms !== undefined
  && props.row.run_status !== 'waiting_input'
  && props.row.run_status !== 'waiting_approval'
))

function stopElapsedTimer() {
  if (elapsedTimer !== null) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

watch(isActivelyRunning, active => {
  stopElapsedTimer()
  if (!active) return
  nowMs.value = Date.now()
  elapsedTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, 1000)
}, { immediate: true })

onBeforeUnmount(stopElapsedTimer)

const elapsedMs = computed<number | undefined>(() => {
  if (isActivelyRunning.value && props.row.started_at_ms !== undefined) {
    const liveElapsed = Math.max(0, nowMs.value - props.row.started_at_ms)
    return Math.max(props.row.duration_ms ?? 0, liveElapsed)
  }
  return props.row.duration_ms
})
const sections = computed(() => partitionRunReplies(props.row.agentEventStream, props.row.is_completed))
const overview = computed(() => collectRunProcess(sections.value))
const canExpandSteps = computed(() => overview.value.steps.length > 0 && display.preferences.mode !== 'off')

const showHeading = computed(() => (
  overview.value.interimReplies.length > 0
  || Boolean(overview.value.finalReply)
  || Boolean(sections.value.draft)
  || overview.value.alerts.length > 0
  || props.row.is_completed
  || props.row.run_status === 'cancelled'
))

/** Safely render `<strong>` numeric highlights from locale templates without `v-html`. */
function parseStrongTokens(text: string): { text: string; strong: boolean }[] {
  const tokens: { text: string; strong: boolean }[] = []
  const re = /<strong>(.*?)<\/strong>/g
  let last = 0
  for (const match of text.matchAll(re)) {
    const start = match.index ?? 0
    if (start > last) tokens.push({ text: text.slice(last, start), strong: false })
    if (match[1]) tokens.push({ text: match[1], strong: true })
    last = start + match[0].length
  }
  if (last < text.length) tokens.push({ text: text.slice(last), strong: false })
  return tokens
}

const stepsSummaryTokens = computed(() => {
  const { reasoningRounds, toolCalls, steps } = overview.value
  const parts: string[] = []
  if (reasoningRounds > 0) parts.push(t('agent.reasoningRounds', { rounds: reasoningRounds }))
  if (toolCalls > 0) parts.push(t('agent.toolCalls', { tools: toolCalls }))
  if (parts.length === 0 && steps.length > 0) {
    parts.push(t('agent.stepsCompleted', { steps: steps.length }))
  }
  if (elapsedMs.value !== undefined && (props.row.is_completed || elapsedMs.value >= 1000)) {
    parts.push(t('agent.durationSuffix', { duration: formatRunDuration(elapsedMs.value, locale.value) }))
  }
  return parseStrongTokens(parts.join(t('agent.stepSummarySeparator')))
})

function toggleSteps() {
  if (!canExpandSteps.value) return
  stepsExpanded.value = !stepsExpanded.value
}

function processSession(events: AgentStreamEvent[]) {
  return { ...props.row, content: '', agentEventStream: events }
}

function replySession(answer: AgentStreamAnswer, isFinal: boolean): ChatAssistantRow {
  return {
    ...props.row,
    content: answer.content,
    agentEventStream: [presentReplyAnswer(answer, isFinal)],
    // A sealed segment is already finished; marking it completed prevents the
    // typewriter from replaying when a live draft promotes into `replies`.
    is_completed: Boolean(answer.done || props.row.is_completed),
  }
}
</script>

<template>
  <article class="run-replies" data-testid="chat-run-reply">
    <div v-if="showHeading" class="run-reply__heading" data-testid="chat-run-heading">
      <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
      <span class="run-reply__name">{{ assistantName }}</span>
    </div>

    <button
      v-if="showHeading && canExpandSteps"
      type="button"
      class="run-reply__steps-toggle"
      data-testid="chat-run-steps-toggle"
      :aria-expanded="stepsExpanded"
      @click="toggleSteps"
    >
      <span class="run-reply__summary" data-testid="chat-run-steps-summary">
        <template v-for="(token, idx) in stepsSummaryTokens" :key="idx">
          <strong v-if="token.strong">{{ token.text }}</strong>
          <template v-else>{{ token.text }}</template>
        </template>
      </span>
      <ChatTimelineIcon class="run-reply__chevron" width="14" height="14"
        :name="stepsExpanded ? 'chevron-down' : 'chevron-right'" />
    </button>

    <div v-if="showHeading && canExpandSteps && stepsExpanded" class="run-reply__steps" data-testid="chat-run-steps">
      <AgentStreamDisplay :session="processSession(overview.steps)" :session-id="sessionId"
        :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
    </div>

    <div v-if="overview.interimReplies.length" class="run-interim-list" data-testid="chat-run-interim">
      <div v-for="section in overview.interimReplies" :key="section.answer.id" class="run-interim-item">
        <span class="run-interim-marker" aria-hidden="true">›</span>
        <div class="run-interim-body">
          <BotMessage
            :content="section.answer.content" :session="replySession(section.answer, false)"
            :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
            :can-fork="false" :can-rewind="false"
            trajectory-memory pause-run-activity @scroll-bottom="emit('scrollBottom')" />
        </div>
      </div>
    </div>

    <AgentStreamDisplay v-if="overview.alerts.length" :session="processSession(overview.alerts)"
      :session-id="sessionId" :embedded-mode="compact" trajectory-memory process-only pause-run-activity />

    <div v-if="row.run_status === 'cancelled'" class="run-reply__cancelled">{{ $t('input.messages.stopSuccess') }}</div>

    <div v-if="overview.finalReply" class="run-reply__final" data-testid="chat-run-final">
      <BotMessage
        :content="overview.finalReply.answer.content" :session="replySession(overview.finalReply.answer, true)"
        :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
        :can-fork="row.is_completed && !compact" :can-rewind="row.is_completed && !compact"
        trajectory-memory pause-run-activity
        @fork="emit('fork', $event)" @rewind="emit('rewind', $event)" @scroll-bottom="emit('scrollBottom')" />
    </div>

    <div v-if="sections.draft" class="run-reply__final" data-testid="chat-run-draft">
      <BotMessage
        :content="sections.draft.content" :session="replySession(sections.draft, false)"
        :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
        :can-fork="false" :can-rewind="false"
        trajectory-memory pause-run-activity @scroll-bottom="emit('scrollBottom')" />
    </div>
  </article>
</template>

<style scoped lang="less">
.run-replies {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.run-reply__heading {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 30px;
  width: fit-content;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-base);
}

.run-reply__avatar {
  display: grid;
  place-items: center;
  flex: 0 0 30px;
  height: 30px;
  border-radius: 50%;
  background: var(--td-bg-color-secondarycontainer);

  :deep(svg) {
    width: 20px;
    height: 20px;
  }
}

.run-reply__name {
  font-weight: 600;
  white-space: nowrap;
}

.run-reply__steps-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  max-width: 100%;
  margin: -2px 0 0 -6px;
  padding: 3px 8px 3px 6px;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-secondary);
  font-family: inherit;
  font-size: var(--app-text-sm);
  line-height: 1.4;
  text-align: left;
  cursor: pointer;
  transition: background var(--app-motion-fast) ease, color var(--app-motion-fast) ease;

  &:hover {
    background: var(--td-bg-color-container-hover);
    color: var(--td-text-color-primary);
  }

  &:focus-visible {
    outline: 2px solid var(--td-brand-color);
    outline-offset: 2px;
  }
}

.run-reply__summary {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;

  strong {
    font-weight: 600;
    color: var(--td-text-color-primary);
  }
}

.run-reply__chevron {
  flex: none;
  color: var(--td-text-color-placeholder);
}

.run-reply__steps {
  min-width: 0;
}

/* Interim replies stay frameless with the exact typography of the final answer,
   distinguished only by a muted leading › marker and secondary text color. */
.run-interim-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.run-interim-list .run-interim-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}

.run-interim-marker {
  flex: 0 0 auto;
  font-size: 22px;
  font-weight: 600;
  line-height: 26px;
  color: var(--td-text-color-secondary);
  user-select: none;
  transform: translateY(-1px);
}

.run-interim-list .run-interim-body {
  flex: 1;
  min-width: 0;

  :deep(.answer-event) {
    min-height: 0;
  }

  :deep(.answer-event .answer-content.markdown-content) {
    color: color-mix(in srgb, var(--td-text-color-primary) 82%, var(--td-text-color-secondary));
  }
}

.run-reply__final {
  min-width: 0;
}

.run-reply__cancelled {
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-sm);
}
</style>
