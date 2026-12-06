<script setup lang="ts">
import { computed, reactive } from 'vue'
import ChatTimelineIcon from '@/components/ChatTimelineIcon.vue'
import type { ChatAssistantRow } from '@/utils/nexusChatTranscript'
import type { AgentStreamAnswer, AgentStreamEvent } from '@/utils/nexusAgentEvents'
import { partitionRunReplies } from '@/utils/nexusRunReplies'
import { renderDocumentPreviewMarkdown } from '@/utils/documentPreviewMarkdown'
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
const expanded = reactive(new Map<string, boolean>())

function isOpen(key: string): boolean {
  return expanded.get(key) ?? !display.preferences.auto_collapse
}

function recordToggle(key: string, event: Event): void {
  if (event.currentTarget instanceof HTMLDetailsElement) expanded.set(key, event.currentTarget.open)
}

function processSession(events: AgentStreamEvent[]) {
  return { ...props.row, content: '', agentEventStream: events, is_completed: true }
}

function finalSession(answer: AgentStreamAnswer): ChatAssistantRow {
  return {
    ...props.row,
    content: answer.content,
    agentEventStream: [answer],
  }
}

function showSteps(events: AgentStreamEvent[]): boolean {
  return events.length > 0 && display.preferences.mode !== 'off'
}
</script>

<template>
  <div class="run-replies">
    <article v-for="(section, index) in sections.replies" :key="section.answer.id" class="run-reply" data-testid="chat-run-reply">
      <AgentStreamDisplay v-if="section.alerts.length" :session="processSession(section.alerts)"
        :session-id="sessionId" :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
      <details v-if="showSteps(section.steps)" class="run-reply__process" :open="isOpen(section.answer.id)" @toggle="recordToggle(section.answer.id, $event)">
        <summary class="run-reply__heading">
          <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
          <span>{{ assistantName }}</span>
          <ChatTimelineIcon class="run-reply__chevron" name="chevron-right" />
        </summary>
        <AgentStreamDisplay v-if="isOpen(section.answer.id)" :session="processSession(section.steps)" :session-id="sessionId"
          :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
      </details>
      <div v-else class="run-reply__heading">
        <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
        <span>{{ assistantName }}</span>
      </div>

      <BotMessage v-if="index === sections.replies.length - 1 && !section.answer.intermediate_answer"
        :content="section.answer.content" :session="finalSession(section.answer)" :session-id="sessionId"
        :user-query="userQuery" :is-first-enter="firstEnter" :embedded-mode="compact"
        :can-fork="row.is_completed && !compact" :can-rewind="row.is_completed && !compact"
        trajectory-memory pause-run-activity
        @fork="emit('fork', $event)" @rewind="emit('rewind', $event)" @scroll-bottom="emit('scrollBottom')" />
      <div v-else class="run-reply__text markdown-content"
        v-html="renderDocumentPreviewMarkdown(section.answer.content)"></div>
    </article>
    <AgentStreamDisplay v-if="sections.alerts.length" :session="processSession(sections.alerts)"
      :session-id="sessionId" :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
    <details v-if="row.is_completed && showSteps(sections.steps)" class="run-reply__process" :open="isOpen('tail')" @toggle="recordToggle('tail', $event)">
      <summary class="run-reply__heading">
        <span class="run-reply__avatar"><ChatTimelineIcon name="agent" /></span>
        <span>{{ assistantName }}</span>
        <ChatTimelineIcon class="run-reply__chevron" name="chevron-right" />
      </summary>
      <AgentStreamDisplay v-if="isOpen('tail')" :session="processSession(sections.steps)" :session-id="sessionId"
        :embedded-mode="compact" trajectory-memory process-only pause-run-activity />
    </details>
    <div v-if="row.run_status === 'cancelled'" class="run-reply__heading">{{ $t('input.messages.stopSuccess') }}</div>
    <div v-if="sections.draft" class="run-reply__text markdown-content" data-testid="chat-run-draft"
      v-html="renderDocumentPreviewMarkdown(sections.draft.content)"></div>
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
  min-height: 28px;
  margin-bottom: 4px;
  width: fit-content;
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-sm);
}
summary.run-reply__heading {
  cursor: pointer;
  list-style: none;
}
summary.run-reply__heading::-webkit-details-marker {
  display: none;
}
.run-reply__avatar {
  display: grid;
  place-items: center;
  flex: 0 0 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--td-bg-color-secondarycontainer);
}
.run-reply__process[open] .run-reply__chevron {
  transform: rotate(90deg);
}
.run-reply__text {
  overflow-wrap: anywhere;
}
</style>
