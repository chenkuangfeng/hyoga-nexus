<script setup lang="ts">
import { computed } from 'vue'
import ChatTimelineIcon from '@/components/ChatTimelineIcon.vue'
import type { ChatAssistantRow } from '@/utils/nexusChatTranscript'
import type { AgentStreamAnswer, AgentStreamEvent } from '@/utils/nexusAgentEvents'
import { partitionRunReplies, presentReplyAnswer, type RunReplies } from '@/utils/nexusRunReplies'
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
const display = useChatDisplayStore()
const sections = computed(() => partitionRunReplies(props.row.agentEventStream, props.row.is_completed))
function processSession(events: AgentStreamEvent[]) {
  return { ...props.row, content: '', agentEventStream: events, is_completed: true }
}

function isFinalReply(section: RunReplies['replies'][number], index: number): boolean {
  return index === sections.value.replies.length - 1 && !section.answer.intermediate_answer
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

function showSteps(events: AgentStreamEvent[]): boolean {
  return events.length > 0 && display.preferences.mode !== 'off'
}
</script>

<template>
  <div class="run-replies">
    <article v-for="(section, index) in sections.replies" :key="section.answer.id" class="run-reply" data-testid="chat-run-reply">
      <div class="run-reply__heading">
        <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
        <span>{{ assistantName }}</span>
      </div>
      <AgentStreamDisplay v-if="section.alerts.length" :session="processSession(section.alerts)"
        :session-id="sessionId" :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
      <AgentStreamDisplay v-if="showSteps(section.steps)" :session="processSession(section.steps)"
        :session-id="sessionId" :embedded-mode="compact" :process-heading="assistantName"
        trajectory-memory process-only pause-run-activity />

      <BotMessage
        :content="section.answer.content" :session="replySession(section.answer, isFinalReply(section, index))"
        :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
        :can-fork="isFinalReply(section, index) && row.is_completed && !compact"
        :can-rewind="isFinalReply(section, index) && row.is_completed && !compact"
        trajectory-memory pause-run-activity
        @fork="emit('fork', $event)" @rewind="emit('rewind', $event)" @scroll-bottom="emit('scrollBottom')" />
    </article>
    <AgentStreamDisplay v-if="sections.alerts.length" :session="processSession(sections.alerts)"
      :session-id="sessionId" :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
    <template v-if="row.is_completed && showSteps(sections.steps)">
      <div class="run-reply__heading">
        <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
        <span>{{ assistantName }}</span>
      </div>
      <AgentStreamDisplay :session="processSession(sections.steps)" :session-id="sessionId"
        :embedded-mode="compact" :process-heading="assistantName"
        trajectory-memory process-only pause-run-activity />
    </template>
    <div v-if="row.run_status === 'cancelled'" class="run-reply__heading">{{ $t('input.messages.stopSuccess') }}</div>
    <article v-if="sections.draft" class="run-reply" data-testid="chat-run-draft">
      <div class="run-reply__heading">
        <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
        <span>{{ assistantName }}</span>
      </div>
      <BotMessage
        :content="sections.draft.content" :session="replySession(sections.draft, false)"
        :session-id="sessionId" :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
        :can-fork="false" :can-rewind="false"
        trajectory-memory pause-run-activity @scroll-bottom="emit('scrollBottom')" />
    </article>
  </div>
</template>

<style scoped>
.run-replies {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.run-reply {
  min-width: 0;
}
.run-reply__heading {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 30px;
  margin-bottom: 4px;
  width: fit-content;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-base);
  font-weight: 600;
}
.run-reply__avatar {
  display: grid;
  place-items: center;
  flex: 0 0 30px;
  height: 30px;
  border-radius: 50%;
  background: var(--td-bg-color-secondarycontainer);
}
.run-reply__avatar :deep(svg) {
  width: 20px;
  height: 20px;
}
</style>
