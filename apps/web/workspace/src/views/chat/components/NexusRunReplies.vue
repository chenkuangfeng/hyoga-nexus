<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ChatTimelineIcon from '@/components/ChatTimelineIcon.vue'
import type { ChatAssistantRow } from '@/utils/nexusChatTranscript'
import type { AgentStreamAnswer, AgentStreamEvent } from '@/utils/nexusAgentEvents'
import { collectRunProcess, partitionRunReplies, presentReplyAnswer } from '@/utils/nexusRunReplies'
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
const { t } = useI18n()
const display = useChatDisplayStore()

/** Entire Run's aggregated process steps stay collapsed under the single heading by default. */
const stepsExpanded = ref(false)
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

const stepsSummary = computed(() => {
  const { reasoningRounds, toolCalls, steps } = overview.value
  const parts: string[] = []
  if (reasoningRounds > 0) parts.push(t('agent.reasoningRounds', { rounds: reasoningRounds }))
  if (toolCalls > 0) parts.push(t('agent.toolCalls', { tools: toolCalls }))
  if (parts.length === 0 && steps.length > 0) {
    parts.push(t('agent.stepsCompleted', { steps: steps.length }))
  }
  return parts.join(t('agent.stepSummarySeparator'))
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
    <button
      v-if="showHeading && canExpandSteps"
      type="button"
      class="run-reply__heading is-expandable"
      data-testid="chat-run-heading"
      :aria-expanded="stepsExpanded"
      @click="toggleSteps"
    >
      <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
      <span class="run-reply__name">{{ assistantName }}</span>
      <span class="run-reply__summary" data-testid="chat-run-steps-summary">{{ stepsSummary }}</span>
      <ChatTimelineIcon class="run-reply__chevron" width="14" height="14"
        :name="stepsExpanded ? 'chevron-down' : 'chevron-right'" />
    </button>
    <div v-else-if="showHeading" class="run-reply__heading" data-testid="chat-run-heading">
      <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
      <span class="run-reply__name">{{ assistantName }}</span>
    </div>

    <div v-if="showHeading && canExpandSteps && stepsExpanded" class="run-reply__steps" data-testid="chat-run-steps">
      <AgentStreamDisplay :session="processSession(overview.steps)" :session-id="sessionId"
        :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
    </div>

    <div v-if="overview.interimReplies.length" class="run-interim-list" data-testid="chat-run-interim">
      <div v-for="section in overview.interimReplies" :key="section.answer.id" class="run-interim-item">
        <BotMessage
          :content="section.answer.content" :session="replySession(section.answer, false)"
          :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
          :can-fork="false" :can-rewind="false"
          trajectory-memory pause-run-activity @scroll-bottom="emit('scrollBottom')" />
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
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 30px;
  width: fit-content;
  max-width: 100%;
  padding: 2px 4px 2px 0;
  border: 0;
  border-radius: var(--app-radius-md);
  background: transparent;
  color: var(--td-text-color-primary);
  font-family: inherit;
  font-size: var(--app-text-base);
  text-align: left;

  &.is-expandable {
    padding: 2px 8px 2px 2px;
    margin-left: -2px;
    cursor: pointer;
    transition: background var(--app-motion-fast) ease;

    &:hover {
      background: var(--td-bg-color-container-hover);
    }

    &:focus-visible {
      outline: 2px solid var(--td-brand-color);
      outline-offset: 2px;
    }
  }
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

.run-reply__summary {
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-sm);
  font-weight: 400;
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.run-reply__chevron {
  flex: none;
  color: var(--td-text-color-placeholder);
}

.run-reply__steps {
  margin-left: 4px;
  min-width: 0;
}

/* Compact vertical timeline for interim assistant narration: aligns with the 30px avatar centerline. */
.run-interim-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-left: 14px;
  padding: 2px 0 2px 14px;
  border-left: 2px solid var(--td-component-stroke);
  min-width: 0;
}

.run-interim-list .run-interim-item {
  min-width: 0;

  :deep(.answer-event) {
    min-height: 0;
  }

  :deep(.answer-event .answer-content.markdown-content) {
    font-size: var(--app-text-base);
    line-height: 1.55;
    color: var(--td-text-color-secondary);
  }

  :deep(.answer-event .answer-content.markdown-content p) {
    margin: 0 0 0.2em;
    line-height: 1.55;
  }

  :deep(.answer-event .answer-content.markdown-content p + p) {
    margin-top: 0.45em;
  }

  :deep(.answer-event .answer-content.markdown-content p:last-child) {
    margin-bottom: 0;
  }

  :deep(.answer-event .answer-content.markdown-content ul),
  :deep(.answer-event .answer-content.markdown-content ol) {
    margin: 0.25em 0 0.45em;
  }

  :deep(.answer-event .answer-content.markdown-content h1),
  :deep(.answer-event .answer-content.markdown-content h2),
  :deep(.answer-event .answer-content.markdown-content h3),
  :deep(.answer-event .answer-content.markdown-content h4),
  :deep(.answer-event .answer-content.markdown-content h5),
  :deep(.answer-event .answer-content.markdown-content h6) {
    margin-top: 0.55em;
    margin-bottom: 0.2em;
    color: var(--td-text-color-primary);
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
