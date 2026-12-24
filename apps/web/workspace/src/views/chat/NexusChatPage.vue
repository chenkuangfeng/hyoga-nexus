<template>
  <!--
    Platform chat page (/platform/creatChat and /platform/chat/:chatid, and narrow containers in compact mode).
    Structure, components and styles copy WeKnora `views/chat/index.vue` (conversation) and
    `views/creatChat/creatChat.vue` (welcome). Data comes only from the platform Native API.
    Entries without a platform backend stay visible and show "not available yet"
    (openspec 2026-11-04-weknora-chat-dialog, scope change 2026-11-05).
  -->

  <!-- Welcome page keeps the title and composer together without recommendation placeholders. -->
  <div v-if="showWelcome" class="dialogue-wrap" data-testid="chat-welcome">
    <div class="dialogue-answers">
      <div class="dialogue-title">
        <span data-testid="chat-welcome-title">{{ $t('createChat.title') }}</span>
      </div>
      <t-alert v-if="errorText" theme="error" :message="errorText" class="nexus-chat-alert" />
      <div class="create-chat-composer" :class="{ 'is-drag-over': dragFileActive }"
        @dragenter="dragEnter" @dragover="dragOver" @dragleave="dragLeave" @drop.capture="dropReference">
        <WorkspaceAttachments v-if="!compact" />
        <InputField ref="inputFieldRef" nexus-mode data-testid="chat-composer" :auto-focus="true" :is-replying="false" :can-steer="false"
          :composer-locked="sending || workspace.isUploading"
          :nexus-upload-enabled="canUploadFiles" :nexus-upload-count="workspace.totalAttachmentCount"
          :nexus-uploading="workspace.isUploading"
          :nexus-agents="agentOptions" :nexus-agent-id="selectedAgent ?? ''" :nexus-agent-locked="!allowAgentSelect"
          :context-usage="contextUsage"
          @update:nexus-agent-id="(id: string) => { selectedAgent = id }" @nexus-upload-files="onUploadFiles"
          @send-msg="onSendMsg" />
      </div>
    </div>
  </div>

  <!-- Conversation (WeKnora views/chat/index.vue). -->
  <div v-else class="chat" :class="{ 'is-embedded': compact }">
    <div v-if="!compact" class="chat-topbar">
      <nav class="chat-view-tabs" role="tablist" :aria-label="t('nexusChat.trajectory.tabsLabel')">
        <button v-for="tab in chatTabs" :key="tab.id" type="button" role="tab" class="chat-view-tab"
          :id="`chat-tab-${tab.id}`" :aria-selected="activeTab === tab.id" :aria-controls="`chat-panel-${tab.id}`"
          :tabindex="activeTab === tab.id ? 0 : -1" @click="activeTab = tab.id"
          @keydown.right.prevent="moveChatTab(1)" @keydown.left.prevent="moveChatTab(-1)">{{ t(tab.label) }}</button>
      </nav>
      <div v-if="isAutomationSession" class="chat-topbar__automation" data-testid="automation-session-badge">
        <span v-if="displayAgentName" class="chat-topbar__agent">{{ displayAgentName }}</span>
        <router-link v-if="sessionAutomation" class="chat-topbar__automation-link"
          :to="`/platform/automations/${encodeURIComponent(sessionAutomation.id)}`">
          <t-icon name="time" size="13px" />
          <span>{{ sessionAutomation.name }}</span>
        </router-link>
        <span v-else class="chat-topbar__automation-link">
          <t-icon name="time" size="13px" />
          <span>{{ t('chatHeader.automationTask') }}</span>
        </span>
      </div>
    </div>
    <div v-show="compact || activeTab === 'conversation'" :id="compact ? undefined : 'chat-panel-conversation'" class="chat_thread" :role="compact ? undefined : 'tabpanel'" :aria-labelledby="compact ? undefined : 'chat-tab-conversation'" :style="{ '--chat-composer-height': `${composerHeight}px`, '--chat-scrollbar-gutter': `${scrollbarGutter}px` }">
      <div ref="scrollContainer" class="chat_scroll_box" @scroll="handleScroll">
        <div class="chat_scroll_content">
          <div class="msg_list" :class="{ 'is-embedded': compact }" data-testid="chat-transcript" aria-live="polite">
            <t-alert v-if="errorText" theme="error" :message="errorText" class="nexus-chat-alert" />
            <t-alert v-if="streamError" theme="warning" :message="$t('nativeRuns.streamError', { message: streamError })"
              class="nexus-chat-alert" />
            <t-alert v-if="blockedSession" theme="warning" :message="$t('nativeRuns.blocked.message')"
              class="nexus-chat-alert" data-testid="chat-blocked">
              <template #operation>
                <t-button size="small" theme="primary" :loading="releasing" data-testid="chat-blocked-release"
                  @click="releaseBlockedSession">{{ $t('nativeRuns.blocked.release') }}</t-button>
              </template>
            </t-alert>

            <div v-if="loading && rows.length === 0" class="msg-skeleton-list" data-testid="chat-skeleton">
              <div class="msg-skeleton msg-skeleton-user">
                <t-skeleton animation="gradient" :row-col="[{ width: '45%', height: '36px', type: 'rect' }]" />
              </div>
              <div class="msg-skeleton msg-skeleton-bot">
                <t-skeleton animation="gradient"
                  :row-col="[{ width: '80%', height: '16px' }, { width: '100%', height: '16px' }, { width: '60%', height: '16px' }]" />
              </div>
              <div class="msg-skeleton msg-skeleton-user">
                <t-skeleton animation="gradient" :row-col="[{ width: '35%', height: '36px', type: 'rect' }]" />
              </div>
              <div class="msg-skeleton msg-skeleton-bot">
                <t-skeleton animation="gradient" :row-col="[{ width: '70%', height: '16px' }, { width: '90%', height: '16px' }]" />
              </div>
            </div>

            <div v-for="(row, index) in rows" :key="row.id" class="msg-item-wrapper">
              <MessageTimestamp v-if="shouldShowConversationTimestamp(rows, index)" :value="row.created_at" />
              <WorkspaceAttachments v-if="!compact && row.role === 'user'" :history="row.file_refs || []" />
              <div v-if="row.role === 'user'" class="message-row" :data-message-id="row.id">
                <usermsg :content="row.content" :session-id="activeSessionId" :message-id="row.id"
                  :created-at="row.created_at" :embedded-mode="compact" :can-fork="canMutateMessages" :can-rewind="canMutateMessages"
                  @fork="handleFork" @rewind="handleRewind" />
              </div>
              <div v-else class="message-row" :data-message-id="row.id">
                <NexusRunReplies v-if="row.isAgentMode" :row="row" :assistant-name="assistantName"
                  :session-id="activeSessionId" :user-query="userQueryBefore(index)" :first-enter="isFirstEnter"
                  :compact="compact || isAutomationSession" @scroll-bottom="scrollToBottom()" @fork="handleFork" @rewind="handleRewind" />
                <botmsg v-else :content="row.content" :session="row" :trajectory-memory="!compact"
                  :pause-run-activity="row.run_id === run?.id && (!isReplying || !!activeCompaction)" :session-id="activeSessionId" :user-query="userQueryBefore(index)"
                  :is-first-enter="isFirstEnter" :embedded-mode="compact" :can-fork="canMutateMessages" :can-rewind="canMutateMessages"
                  @scroll-bottom="scrollToBottom()" @fork="handleFork"
                  @rewind="handleRewind" />
                <KnowledgeCitations v-if="row.citations?.length" :citations="row.citations" />
                <RunArtifactCards v-if="!compact && byMessage.has(row.id)" :items="byMessage.get(row.id)!" @locate="workspace.locate({ artifact_id: $event.id, name: $event.file_name })" />
              </div>
            </div>

            <NexusRunActivity v-if="liveActivity" :label="liveActivity.label" :preview="liveActivity.preview"
              :tool-lines="liveActivity.toolLines"
              :started-at="liveActivity.startedAt" />
          </div>
        </div>
      </div>
      <div ref="composerElement" class="chat_composer">
        <div class="input-container" :class="{ 'is-embedded': compact, 'is-drag-over': dragFileActive }"
          @dragenter="dragEnter" @dragover="dragOver" @dragleave="dragLeave" @drop.capture="dropReference">
          <transition name="scroll-btn-fade">
            <div v-show="userHasScrolledUp" class="scroll-to-bottom-btn" role="button" tabindex="0"
              :aria-label="$t('nexusChat.scrollToBottom')" data-testid="chat-scroll-bottom"
              @click="scrollToBottom(true)" @keydown.enter="scrollToBottom(true)">
              <t-icon name="chevron-down" size="18px" />
            </div>
          </transition>
          <div v-if="run?.runtime_type === 'codex' && (receipts.queued || receipts.accepted || receipts.failed)"
            class="steer-receipts" role="status" aria-atomic="true">
            {{ t('nativeRuns.steerReceipts', receipts) }}
            <span v-if="receipts.failed">{{ t('nativeRuns.steerUnconfirmed') }}</span>
          </div>
          <WorkspaceAttachments v-if="!compact && !isAutomationSession" />
          <PendingPromptDock :embedded-mode="compact" />
          <div v-if="isAutomationSession" class="automation-session-notice" role="note" data-testid="automation-readonly-notice">
            <t-icon name="time" size="14px" />
            <span>{{ t('automation.conversationNotice') }}</span>
            <span v-if="displayAgentName" class="automation-session-notice__agent">执行智能体：{{ displayAgentName }}</span>
            <router-link v-if="sessionAutomation" class="automation-session-notice__link"
              :to="`/platform/automations/${encodeURIComponent(sessionAutomation.id)}`">
              查看任务
            </router-link>
          </div>
          <InputField v-else-if="isWelcome || sessionKindLoaded" ref="inputFieldRef" nexus-mode compact data-testid="chat-composer" :auto-focus="isWelcome" :is-replying="isReplying"
            :can-steer="steerReady" :composer-locked="sending || workspace.isUploading" :embedded-mode="compact"
            :nexus-upload-enabled="canUploadFiles" :nexus-upload-count="workspace.totalAttachmentCount"
            :nexus-uploading="workspace.isUploading"
            :nexus-agents="agentOptions" :nexus-agent-id="isWelcome ? (selectedAgent ?? '') : sessionAgentId"
            :nexus-agent-locked="!isWelcome || !allowAgentSelect" :context-usage="contextUsage"
            @update:nexus-agent-id="(id: string) => { selectedAgent = id }"
            @nexus-upload-files="onUploadFiles"
            @send-msg="onSendMsg" @steer-msg="onSteerMsg" @stop-generation="cancelRun" />
        </div>
      </div>
      <div v-if="!compact" class="chat_overlays">
        <ChatQuestionMinimap :scroll-container="scrollContainer" :messages="rows" @jump="jumpToQuestion" />
      </div>
    </div>
    <section v-if="!compact && activeTab === 'trajectory'" id="chat-panel-trajectory" class="chat-tab-panel chat-trajectory-panel" role="tabpanel" aria-labelledby="chat-tab-trajectory">
      <ChatTrajectory :records="trajectoryRecords" :messages="messages" :events-by-run="trajectoryEvents" :loading="trajectoryLoading" :error="trajectoryError" @retry="loadSessionTrajectory(activeSessionId)" />
    </section>
  </div>
</template>

<script setup lang="ts">
import KnowledgeCitations from '@/components/knowledge/KnowledgeCitations.vue'
import RunArtifactCards from './components/RunArtifactCards.vue'
import WorkspaceAttachments from '@/components/workspace/WorkspaceAttachments.vue'
import { useWorkspacePanelStore, WORKSPACE_MAX_ATTACHMENTS } from '@/stores/workspacePanel'
import { uploadWorkspaceFile, workspaceErrorCode } from '@nexus-web/core/api/workspace-files'
import { uploadLocalFilesToChat } from '@/utils/chatFileUpload'
import NexusRunActivity from '@/views/chat/components/NexusRunActivity.vue'
import NexusRunReplies from '@/views/chat/components/NexusRunReplies.vue'
import { partitionRunReplies, parseUtcTimestamp, runPreview, shouldHideLiveActivity } from '@/utils/nexusRunReplies'
import { useChatDisplayStore } from '@/stores/chatDisplay'
import { toolDisplayName } from '@nexus-web/core/utils/toolPresentation'
import ChatTrajectory from '@/views/chat/components/ChatTrajectory.vue'
/**
 * Conversation core. The session comes from the parent as `sessionId`; empty means the welcome state.
 * Sending from the welcome state creates the session first and emits `session-created`.
 *
 * Rows are rebuilt from persisted messages plus each Run's events (`buildChatRows`), so finished answers
 * show the same agent timeline as the live one. Approvals and questions use WeKnora's cards through
 * `provideNexusChatActions`; entries without a platform backend call `planned()`.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import {
  createSession as createSessionApi,
  forkSessionAtMessage,
  getConversation,
  warmConversation,
  listAgents,
  listPendingApprovals,
  listRunEvents,
  listSessions,
  listRunTrajectoryRecords,
  resolveApproval,
  rewindSessionToMessage,
  type AgentView,
  type ConversationMessage,
  type RunEvent,
  type RunTrajectoryRecord,
} from '@nexus-web/core/api/native-runs'
import { useNativeRun } from '@/composables/useNativeRun'
import { provideNexusChatActions } from '@/composables/nexusChatActions'
import { archiveMemoryEntry, listPendingDraftIds, reviewMemoryDraft } from '@nexus-web/core/api/nexus-memory'
import { providePromptDock } from '@/composables/usePromptDock'
import { describeRunFailure } from '@nexus-web/core/utils/runFailure'
import { canSteer, steerReceipts, failureCode, isActive, compactionPhase, isTerminal } from '@/views/native/nativeRunState'
import InputField from '@/components/Input-field.vue'
import MessageTimestamp from '@/components/chat/MessageTimestamp.vue'
import ChatQuestionMinimap from '@/components/chat/ChatQuestionMinimap.vue'
import usermsg from '@/views/chat/components/usermsg.vue'
import botmsg from '@/views/chat/components/botmsg.vue'
import PendingPromptDock from '@/views/chat/components/PendingPromptDock.vue'
import { shouldShowConversationTimestamp } from '@/utils/messageTimestamp'
import { listSessionArtifacts, type ArtifactLibraryItem } from '@nexus-web/core/api/artifacts'
import { getAutomationBySession } from '@nexus-web/core/api/automation'
import { deriveSessionTitle } from '@/utils/nexusChatTitle'
import { summarizeAskUserAnswer, type AskUserQuestion } from '@/utils/askUser'
import { buildChatRows, runsNeedingEvents, type ChatRow, type PendingUserEntry } from '@/utils/nexusChatTranscript'
import { usageFromEvents, usageFromTrajectory } from '@/utils/contextUsage'

const { t, te } = useI18n()
const authStore = useAuthStore()
const route = useRoute()

const props = withDefaults(defineProps<{
  /** Current session; empty shows the welcome state. */
  sessionId?: string
  /** Narrow container: WeKnora's embedded layout, no header or minimap. */
  compact?: boolean
  /** Allow choosing the agent in the welcome state (standalone page). */
  allowAgentSelect?: boolean
}>(), { sessionId: '', compact: false, allowAgentSelect: false })
const emit = defineEmits<{ (e: 'session-created', id: string): void }>()

/** Concurrent event reads when rebuilding the timelines of a session's finished Runs. */
const EVENT_READ_CONCURRENCY = 4
/** Distance from the bottom still treated as "at the bottom" (WeKnora SCROLL_BOTTOM_THRESHOLD). */
const SCROLL_BOTTOM_THRESHOLD = 80

const activeSessionId = computed(() => props.sessionId)
type ChatTabId = 'conversation' | 'trajectory'
const activeTab = ref<ChatTabId>('conversation')
const chatTabs = [
  { id: 'conversation' as const, label: 'nexusChat.trajectory.conversation' },
  { id: 'trajectory' as const, label: 'nexusChat.trajectory.title' },
]
function moveChatTab(direction: 1 | -1) {
  const current = chatTabs.findIndex(tab => tab.id === activeTab.value)
  const next = chatTabs[(current + direction + chatTabs.length) % chatTabs.length]
  activeTab.value = next.id
  void nextTick(() => document.getElementById(`chat-tab-${next.id}`)?.focus())
}
const isWelcome = computed(() => !activeSessionId.value)
const tenantId = computed(() => authStore.effectiveTenantId)
const native = useNativeRun(() => tenantId.value)

const messages = ref<ConversationMessage[]>([])
const eventsByRun = ref(new Map<string, RunEvent[]>())
const trajectoryByRun = ref(new Map<string, RunTrajectoryRecord[]>())
const trajectoryLoading = ref(false)
const trajectoryError = ref(false)
const trajectoryRecords = computed(() => [...trajectoryByRun.value.values()].flat()
  .sort((a, b) => a.started_at.localeCompare(b.started_at) || a.sequence - b.sequence))
let trajectoryGeneration = 0
const trajectoryPending = new Set<string>()
/** 切换会话或重新查看轨迹时丢弃先前授权下的响应。 */
function resetTrajectory() {
  trajectoryGeneration++
  trajectoryByRun.value = new Map()
  trajectoryPending.clear()
  trajectoryLoading.value = false
}
let trajectoryTimer: ReturnType<typeof setInterval> | null = null
const approvalArgs = ref(new Map<string, Record<string, unknown>>())
const loading = ref(false)
const errorText = ref('')
const agents = ref<AgentView[]>([])
const selectedAgent = ref<string | undefined>(undefined)
const pendingUsers = ref<PendingUserEntry[]>([])
const sending = ref(false)
const sentAt = ref(0)
const localRunOrigin = ref<{ runId: string; startedAt: number }>()
const chatDisplay = useChatDisplayStore()
let sendGeneration = 0
const showWelcome = computed(() => isWelcome.value && !props.compact && !sending.value && !pendingUsers.value.length)
const inputFieldRef = ref<{ prefill?: (text: string) => void } | null>(null)
/** Agent the open session is bound to; shown on the composer's agent button or readonly notice. */
const sessionAgentId = ref('')
/** Session kind ('chat' | 'automation') resolved from conversation metadata. */
const sessionKind = ref<string>('chat')
const sessionKindLoaded = ref(false)
const sessionAutomation = ref<{ id: string; name: string; agent_name: string } | null>(null)
const isAutomationSession = computed(() => sessionKind.value === 'automation')
const canMutateMessages = computed(() => !props.compact && !isAutomationSession.value)
/** WeKnora: true on entering a session (history renders without the typewriter), false after sending. */
const isFirstEnter = ref(true)
const userHasScrolledUp = ref(false)
const scrollContainer = ref<HTMLElement | null>(null)
const composerElement = ref<HTMLElement | null>(null)
const composerHeight = ref(0)
const scrollbarGutter = ref(0)
/** Session created from the welcome state; the route change to it must not reload over the live Run. */
let createdSessionId = ''

const run = computed(() => native.state.value.run)
const steerReady = computed(() => canSteer(run.value, native.state.value.events))
const receipts = computed(() => steerReceipts(native.state.value))
const trajectoryEvents = computed(() => run.value && native.state.value.events.length
  ? new Map(eventsByRun.value).set(run.value.id, native.state.value.events)
  : eventsByRun.value)
const activeCompaction = computed(() => compactionPhase(native.state.value))
/** Live events win; a reloaded session falls back to its persisted model-request records. */
const contextUsage = computed(() => usageFromEvents(native.state.value.events)
  ?? usageFromTrajectory(trajectoryRecords.value))
const streamError = computed(() => native.streamError.value)
const blockedSession = computed(() => native.blocked.value)
const releasing = ref(false)

/** Release the session a lost worker's Run left blocked; the interrupted Run is not run again. */
async function releaseBlockedSession() {
  releasing.value = true
  try {
    await native.releaseBlocked()
    MessagePlugin.success(t('nativeRuns.blocked.released'))
  } catch (error) {
    MessagePlugin.error(t('nativeRuns.blocked.failed', { message: messageOf(error, '') }))
  } finally {
    releasing.value = false
  }
}

const rows = computed<ChatRow[]>(() => {
  const current = run.value
  const live = current ? {
    id: current.id,
    status: current.status,
    events: trajectoryEvents.value.get(current.id) ?? [],
    options: { approvalArgs: approvalArgs.value, failureCode: current.error_code ?? current.status, failureDetails: current.error_details },
  } : null
  return buildChatRows(messages.value, eventsByRun.value, pendingUsers.value, live, { failureMessage })
})

// The prompt dock (WeKnora PendingPromptDock) reads a reactive message list.
const dockRows = reactive<ChatRow[]>([])
watchEffect(() => { dockRows.splice(0, dockRows.length, ...rows.value) })
providePromptDock(dockRows as unknown as Record<string, unknown>[])

const agentOptions = computed(() => agents.value.map(agent => ({
  id: agent.id,
  name: agent.name,
  description: agent.description,
})))

const isReplying = computed(() => isActive(run.value))
/** WeKnora shows a run-level error as the answer text; the code identifies the cause. */
function failureMessage(code: string, details?: unknown): string {
  return describeRunFailure(code, details, t)
}
const displayAgentName = computed(() => agents.value.find(agent => agent.id === sessionAgentId.value)?.name
  || sessionAutomation.value?.agent_name
  || '')
const assistantName = computed(() => displayAgentName.value
  || agents.value.find(agent => agent.id === selectedAgent.value)?.name
  || 'Nexus')

/** One preview at the transcript tail, including the round trip before Run admission. */
const liveActivity = computed(() => {
  const current = run.value
  if (!sending.value && (!current || !isActive(current))) return null
  const row = rows.value.find(row => row.role === 'assistant' && row.run_id === current?.id)
  const process = row?.role === 'assistant' ? partitionRunReplies(row.agentEventStream, false) : null
  // Hide the activity card when waiting on user interaction or once the final
  // answer is sealed. While reply text is streaming, keep the card visible
  // under "正在思考" with stale reasoning cleared.
  if (process && shouldHideLiveActivity(process)) return null
  const prefs = chatDisplay.preferences
  const activity = runPreview(process?.steps ?? [], prefs.mode !== 'off')
  const displayName = (name: string) => prefs.friendly_tool_labels ? toolDisplayName(name, key => t(key), te) : name
  const name = activity.toolName ? displayName(activity.toolName) : undefined
  const phase = activeCompaction.value
  const compactionLabels = {
    tool: 'nexusChat.compactingTools', model: 'nexusChat.compactingModel',
    history: 'nexusChat.compactingHistory', unknown: 'nexusChat.compactingContext',
  } as const
  const isQueued = !sending.value && current?.status === 'queued' && !process?.draft && activity.toolCount === 0 && !name
  const label = phase ? t(compactionLabels[phase])
    : activity.toolCount > 1 ? t('nexusChat.runningTools', { count: activity.toolCount })
    : name ? t('nativeRuns.toolRunning', { name })
    : isQueued ? t('nativeRuns.status.queued')
    : t('chat.thinkingAlt')
  const serverStart = current ? parseUtcTimestamp(current.created_at) : NaN
  const origin = localRunOrigin.value
  const startedAt = sending.value ? sentAt.value
    : origin && origin.runId === current?.id ? origin.startedAt
    : Number.isFinite(serverStart) ? serverStart : Date.now()
  const fallback = process?.draft ? t('nexusChat.generatingReply')
    : sending.value || current?.status === 'queued' ? t('nexusChat.preparingReply')
    : t('nexusChat.waitingForModel')
  const completed = activity.toolCount === 0 ? activity.completed : undefined
  // Only in-flight invocations list their names; a completed tool folds into the
  // preview text, so "正在思考" does not keep a stale tool row beneath it.
  const toolLines = activity.toolCount > 0 ? activity.toolNames.slice(0, 2).map(displayName) : []
  // Once the model starts streaming reply text, clear the previous reasoning
  // tail so "正在思考" switches to the generating-reply status instead.
  const progress = activity.toolCount ? activity.text || t('nexusChat.waitingForTool')
    : process?.draft ? fallback
    : activity.text || completed?.tool_data.summary || fallback
  return { label, preview: phase ? t('nexusChat.preparingReply') : progress, startedAt,
    toolLines: phase ? [] : toolLines }
})

watch([tenantId, activeSessionId, selectedAgent, () => authStore.user?.id],
  ([tenant, session, agent], [previousTenant, previousSession, previousAgent, previousUser]) => {
    if (!tenant) return
    const sameAccount = tenant === previousTenant && authStore.user?.id === previousUser
    if (session) {
      if (!sameAccount || session !== previousSession) {
        void warmConversation(tenant, 'sessions', session).catch(() => {})
      }
    } else if (agent && (!sameAccount || previousSession || agent !== previousAgent)) {
      void warmConversation(tenant, 'agents', agent).catch(() => {})
    }
  }, { immediate: true })

function messageOf(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message
  const data = error as { message?: unknown; error?: unknown } | null
  if (data && typeof data.message === 'string') return data.message
  if (data && typeof data.error === 'string') return data.error
  return fallback
}

/** Entries kept from WeKnora whose platform backend does not exist yet. */
function planned(feature: string) {
  void feature
  MessagePlugin.info({ content: t('nexusChat.planned'), duration: 2000 })
}

function userQueryBefore(index: number): string {
  for (let i = index - 1; i >= 0; i--) {
    const row = rows.value[i]
    if (row.role === 'user') return row.content
  }
  return ''
}

// ---- data loading -----------------------------------------------------------------------------

async function loadAgents() {
  const tenant = tenantId.value
  if (!tenant) return
  try {
    agents.value = (await listAgents(tenant)).filter(agent => agent.status === 'active')
    // From the agent list's "start chat": `?agent=<agent id>` preselects that agent (standalone page only).
    const requested = props.allowAgentSelect && typeof route.query.agent === 'string' ? route.query.agent : ''
    if (requested && agents.value.some(agent => agent.id === requested)) {
      selectedAgent.value = requested
    } else if (!selectedAgent.value || !agents.value.some(agent => agent.id === selectedAgent.value)) {
      selectedAgent.value = agents.value[0]?.id ?? undefined
    }
  } catch (error) {
    errorText.value = messageOf(error, t('nativeRuns.loadError'))
  }
}

async function loadSessionAgent(id: string) {
  const tenant = tenantId.value
  if (!tenant || !id) return
  try {
    const session = (await listSessions(tenant)).find(item => item.id === id)
    if (activeSessionId.value === id && session?.agent_id && !sessionAgentId.value) {
      sessionAgentId.value = session.agent_id
    }
  } catch { /* session metadata from getConversation is authoritative */ }
}

async function loadSessionAutomation(id: string) {
  try {
    const res = await getAutomationBySession(id)
    if (activeSessionId.value === id && res.data?.id) {
      sessionAutomation.value = {
        id: res.data.id,
        name: res.data.name,
        agent_name: res.data.agent_name || '',
      }
      if (!sessionAgentId.value && res.data.agent_id) {
        sessionAgentId.value = res.data.agent_id
      }
    }
  } catch {
    /* keep generic automation badge when the task was deleted */
  }
}

/** Read the events of finished Runs, a few at a time; a failed read leaves that answer as plain text. */
async function loadRunEvents(sessionId: string) {
  const tenant = tenantId.value
  if (!tenant) return
  const queue = runsNeedingEvents(messages.value, new Set(eventsByRun.value.keys()), isActive(run.value) ? run.value?.id ?? null : null)
  const worker = async () => {
    for (let id = queue.shift(); id; id = queue.shift()) {
      try {
        const events = await listRunEvents(tenant, id)
        if (activeSessionId.value !== sessionId) return
        eventsByRun.value = new Map(eventsByRun.value).set(id, events)
        if (run.value?.id === id) native.seedEvents(id, events)
      } catch {
        /* the row keeps its persisted text */
      }
    }
  }
  await Promise.all(Array.from({ length: EVENT_READ_CONCURRENCY }, worker))
}

async function loadRunTrajectory(runId: string, sessionId: string) {
  const tenant = tenantId.value
  if (!tenant || !runId || trajectoryPending.has(runId)) return
  const generation = trajectoryGeneration
  const current = () => generation === trajectoryGeneration && activeSessionId.value === sessionId && tenantId.value === tenant
  trajectoryPending.add(runId)
  trajectoryLoading.value = true
  try {
    const records = await listRunTrajectoryRecords(tenant, runId)
    if (current()) {
      trajectoryByRun.value = new Map(trajectoryByRun.value).set(runId, records)
    }
  } catch {
    if (current()) {
      const retained = new Map(trajectoryByRun.value)
      retained.delete(runId)
      trajectoryByRun.value = retained
      trajectoryError.value = true
    }
  } finally {
    if (generation === trajectoryGeneration) {
      trajectoryPending.delete(runId)
      trajectoryLoading.value = trajectoryPending.size > 0
    }
  }
}

async function loadSessionTrajectory(sessionId: string) {
  const generation = trajectoryGeneration
  const ids = [...new Set([
    ...messages.value.map(message => message.run_id).filter((id): id is string => !!id),
    ...(run.value?.id ? [run.value.id] : []),
  ])]
  trajectoryError.value = false
  let cursor = 0
  const worker = async () => {
    while (generation === trajectoryGeneration && cursor < ids.length) {
      const id = ids[cursor++]
      if (id) await loadRunTrajectory(id, sessionId)
    }
  }
  await Promise.all(Array.from({ length: Math.min(EVENT_READ_CONCURRENCY, ids.length) }, worker))
}

watch(activeTab, tab => {
  if (tab === 'trajectory' && activeSessionId.value) {
    resetTrajectory()
    void loadSessionTrajectory(activeSessionId.value)
  }
})

watch(() => [activeTab.value, activeSessionId.value, run.value?.id, run.value?.status], () => {
  if (trajectoryTimer) clearInterval(trajectoryTimer)
  trajectoryTimer = null
  if (activeTab.value !== 'trajectory' || !isActive(run.value) || !run.value?.id) return
  const currentRunId = run.value.id
  const sessionId = activeSessionId.value
  void loadRunTrajectory(currentRunId, sessionId)
  trajectoryTimer = setInterval(() => void loadRunTrajectory(currentRunId, sessionId), 1500)
})

/** Files the session's Runs left under /outputs (openspec 2026-11-07-tool-expansion 4.6), shown under their answers. */
const sessionArtifacts = ref<ArtifactLibraryItem[]>([])
const artifactsLoading = ref(false), artifactsError = ref(false)
let artifactRequest = 0
const workspace = useWorkspacePanelStore()
const byMessage = computed(() => {
  const last = new Map(rows.value.filter(row => row.role === 'assistant').map(row => [row.run_id, row.id]))
  const groups = new Map<string, ArtifactLibraryItem[]>()
  for (const file of sessionArtifacts.value) {
    const id = file.run_id && last.get(file.run_id)
    if (id) groups.set(id, [...(groups.get(id) || []), file])
  }
  return groups
})
watch([activeSessionId, tenantId, () => authStore.user?.id], ([id, tenant, user], [, prevTenant, prevUser]) => {
  if (props.compact) return
  if (id && String(id) === createdSessionId && tenant === prevTenant && user === prevUser) return
  workspace.resetChat()
}, { flush: 'sync' })
watchEffect(() => {
  if (props.compact) return
  workspace.sessionId = activeSessionId.value
  workspace.agentId = selectedAgent.value || ''
  workspace.chat = !isAutomationSession.value
  workspace.artifacts = sessionArtifacts.value
  workspace.busy = artifactsLoading.value
  workspace.failed = artifactsError.value
  const pendingRefs = pendingUsers.value.flatMap(item =>
    typeof item === 'object' && 'file_refs' in item && item.file_refs ? item.file_refs : [],
  )
  const refs = [...messages.value.flatMap(m => m.file_refs || []), ...pendingRefs]
  workspace.history = [...new Map(refs.map(r => [r.artifact_id || r.path, r])).values()]
})
watch(() => workspace.retry, () => { if (!props.compact) void loadArtifacts(activeSessionId.value) })
watch(() => workspace.editRequest, () => {
  if (!props.compact) {
    const prompt = workspace.prefillText || t('workspacePanel.editPrompt')
    workspace.prefillText = ''
    inputFieldRef.value?.prefill?.(prompt)
  }
})
const canUploadFiles = computed(() => !props.compact && !isAutomationSession.value)
const dragFileActive = ref(false)
let dragDepth = 0

function hasDraggedLocalFiles(event: DragEvent): boolean {
  const dt = event.dataTransfer
  if (!dt) return false
  if (dt.files && dt.files.length > 0) return true
  return Array.from(dt.types || []).includes('Files')
}

function dragEnter(event: DragEvent) {
  if (!canUploadFiles.value) return
  if (!workspace.dragged && !hasDraggedLocalFiles(event)) return
  event.preventDefault()
  dragDepth += 1
  dragFileActive.value = true
}

function dragOver(event: DragEvent) {
  if (!canUploadFiles.value) return
  if (workspace.dragged || hasDraggedLocalFiles(event)) {
    event.preventDefault()
  }
}

function dragLeave() {
  if (dragDepth > 0) {
    dragDepth -= 1
    if (dragDepth === 0) dragFileActive.value = false
  }
}

function uploadErrorReason(error: unknown): string {
  const code = workspaceErrorCode(error)
  if (code) {
    const key = `workspacePanel.errors.${code}`
    const translated = t(key)
    if (translated !== key) return translated
  }
  return t('workspacePanel.errors.unknown')
}

async function onUploadFiles(files: File[]) {
  if (!canUploadFiles.value || !files.length || !tenantId.value) return
  await uploadLocalFilesToChat(files, {
    store: workspace,
    getScopeKey: () => `${tenantId.value || ''}:${authStore.user?.id || ''}:${activeSessionId.value}`,
    uploadFile: (file, path, options) => uploadWorkspaceFile(file, path, options),
    onLimitReached: () => {
      MessagePlugin.warning(t('workspacePanel.attachmentLimitReached', { max: WORKSPACE_MAX_ATTACHMENTS }))
    },
    onFileError: (name, error) => {
      MessagePlugin.error(t('workspacePanel.uploadFailedWithName', { name, reason: uploadErrorReason(error) }))
    },
  })
}

function dropReference(event: DragEvent) {
  dragDepth = 0
  dragFileActive.value = false
  if (!canUploadFiles.value) return
  if (workspace.dragged) {
    event.preventDefault()
    event.stopPropagation()
    workspace.attach(workspace.dragged)
    workspace.dragged = null
    return
  }
  const files = event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : []
  if (files.length > 0) {
    event.preventDefault()
    event.stopPropagation()
    void onUploadFiles(files)
  }
}

async function loadArtifacts(sessionId: string) {
  const request = ++artifactRequest
  artifactsError.value = false; artifactsLoading.value = true
  if (!sessionId) { sessionArtifacts.value = []; artifactsLoading.value = false; return }
  try { const items = await listSessionArtifacts(sessionId); if (request === artifactRequest && activeSessionId.value === sessionId) sessionArtifacts.value = items }
  catch { if (request === artifactRequest && activeSessionId.value === sessionId) artifactsError.value = true }
  finally { if (request === artifactRequest && activeSessionId.value === sessionId) artifactsLoading.value = false }
}

async function openSession() {
  activeTab.value = 'conversation'
  errorText.value = ''
  if (!tenantId.value) {
    errorText.value = t('nativeRuns.noSpace')
    return
  }
  const id = activeSessionId.value
  loading.value = true
  userHasScrolledUp.value = false
  isFirstEnter.value = true
  eventsByRun.value = new Map()
  resetTrajectory()
  trajectoryError.value = false
  approvalArgs.value = new Map()
  sessionArtifacts.value = []
  sessionKind.value = 'chat'
  sessionKindLoaded.value = false
  sessionAutomation.value = null
  void loadArtifacts(id)
  void loadAgents()
  try {
    const loaded = await native.loadSession(id)
    if (activeSessionId.value !== id) return
    const meta = native.sessionMeta.value
    if (meta) {
      sessionAgentId.value = meta.agent_id || ''
      sessionKind.value = meta.kind || 'chat'
    } else {
      void loadSessionAgent(id)
    }
    sessionKindLoaded.value = true
    if (sessionKind.value === 'automation') {
      void loadSessionAutomation(id)
    }
    messages.value = loaded
    if (run.value?.status === 'waiting_approval') void loadApprovals()
    void loadRunEvents(id)
    void loadSessionTrajectory(id)
  } catch (error) {
    if (activeSessionId.value === id) {
      sessionKindLoaded.value = true
      errorText.value = messageOf(error, t('nativeRuns.loadError'))
    }
  } finally {
    if (activeSessionId.value === id) loading.value = false
  }
}

/** After a Run ends: keep its events for the timeline and reload the persisted messages. */
async function settleRun() {
  const current = run.value
  if (!tenantId.value || !activeSessionId.value || !current) return
  eventsByRun.value = new Map(eventsByRun.value).set(current.id, [...native.state.value.events])
  const sessionId = activeSessionId.value
  const tenant = tenantId.value
  const userId = authStore.user?.id
  const pendingCount = pendingUsers.value.length
  const page = await getConversation(tenant, sessionId)
  if (tenantId.value !== tenant || activeSessionId.value !== sessionId || authStore.user?.id !== userId
    || run.value?.id !== current.id) return
  messages.value = page.messages
  // A new send may have presented its bubble while the previous Run's history loaded.
  pendingUsers.value = pendingUsers.value.slice(pendingCount)
  void loadRunTrajectory(current.id, activeSessionId.value)
  if (!props.compact) workspace.changed++
  // The worker registers a Run's outputs before it finishes, so they exist by now.
  void loadArtifacts(activeSessionId.value)
}

/** Approval arguments are only exposed to the Run owner through the approvals API. */
async function loadApprovals() {
  const current = run.value
  if (!tenantId.value || !current) return
  try {
    const pending = await listPendingApprovals(tenantId.value, current.id)
    const next = new Map(approvalArgs.value)
    for (const item of pending) next.set(item.id, item.arguments)
    approvalArgs.value = next
  } catch {
    /* the card shows without arguments */
  }
}

// ---- sending and run actions ------------------------------------------------------------------

async function sendText(text: string) {
  if (isAutomationSession.value) return
  const tenant = tenantId.value
  if (!tenant || sending.value) return
  const sessionId = activeSessionId.value
  const agentId = selectedAgent.value
  if (!sessionId && !agentId) {
    MessagePlugin.warning(t('nexusChat.needAgent'))
    return
  }

  const files = props.compact ? [] : [...workspace.pending]
  const generation = ++sendGeneration
  const previousRunId = run.value?.id
  sentAt.value = Date.now()
  sending.value = true
  errorText.value = ''
  isFirstEnter.value = false
  const pendingEntry: PendingUserEntry = files.length ? { content: text, file_refs: files } : text
  pendingUsers.value = [...pendingUsers.value, pendingEntry]
  try {
    if (sessionId) {
      await native.send(sessionId, text, files)
    } else if (agentId) {
      const session = await createSessionApi(tenant, agentId, deriveSessionTitle(text))
      if (generation !== sendGeneration) return
      createdSessionId = session.id
      sessionAgentId.value = session.agent_id
      await native.send(session.id, text, files)
      if (generation === sendGeneration) emit('session-created', session.id)
    }
    if (generation === sendGeneration && run.value && run.value.id !== previousRunId) {
      workspace.pending = workspace.pending.filter(ref => !files.includes(ref))
      localRunOrigin.value = { runId: run.value.id, startedAt: sentAt.value }
    }
  } catch (error) {
    if (generation !== sendGeneration) return
    const index = pendingUsers.value.lastIndexOf(pendingEntry)
    pendingUsers.value = pendingUsers.value.filter((_, position) => position !== index)
    errorText.value = messageOf(error, t('nativeRuns.sendError'))
    if (sessionId) MessagePlugin.error(errorText.value)
  } finally {
    if (generation === sendGeneration) sending.value = false
  }
}

const onSendMsg = (text: string) => { void sendText(text) }

/** Branch the current session at a persisted user or assistant message. */
async function handleFork(messageId: string) {
  if (isAutomationSession.value || !tenantId.value || !activeSessionId.value || !messageId || isReplying.value) return
  try {
    const branch = await forkSessionAtMessage(tenantId.value, activeSessionId.value, messageId)
    if (!branch.id) throw new Error(t('nexusChat.forkFailed'))
    MessagePlugin.success(t('nexusChat.forkSuccess'))
    emit('session-created', branch.id)
  } catch (error) {
    MessagePlugin.error(messageOf(error, t('nexusChat.forkFailed')))
  }
}

/** Rewind only when the server can keep the transcript and execution side effects consistent. */
async function handleRewind(messageId: string) {
  const sessionId = activeSessionId.value
  if (isAutomationSession.value || !tenantId.value || !sessionId || !messageId || isReplying.value) return
  try {
    const result = await rewindSessionToMessage(tenantId.value, sessionId, messageId)
    eventsByRun.value = new Map()
    resetTrajectory()
    pendingUsers.value = []
    messages.value = await native.loadSession(sessionId)
    await loadRunEvents(sessionId)
    await loadSessionTrajectory(sessionId)
    void loadArtifacts(sessionId)
    if (result.prefill) {
      await nextTick()
      inputFieldRef.value?.prefill?.(result.prefill)
    }
    MessagePlugin.success(t('chat.rewind.success'))
  } catch (error) {
    MessagePlugin.error(messageOf(error, t('chat.rewind.failed')))
  }
}

/** Show accepted steer messages in the conversation. The existing Run streams the reply. */
async function onSteerMsg(text: string) {
  if (isAutomationSession.value) return
  const current = run.value
  if (!current || !steerReady.value) return
  const sessionId = activeSessionId.value
  const tenant = tenantId.value
  const userId = authStore.user?.id
  const isCurrent = () => activeSessionId.value === sessionId && tenantId.value === tenant
    && authStore.user?.id === userId && run.value?.id === current.id

  try {
    const id = await native.steer(text)
    if (id && isCurrent() && !isTerminal(run.value)) {
      pendingUsers.value = [...pendingUsers.value, { id, runId: current.id, content: text }]
    }
  } catch (error) {
    if (isCurrent()) MessagePlugin.error(messageOf(error, t('nativeRuns.sendError')))
  }
}

async function act(action: () => Promise<void>, fallback: string) {
  try {
    await action()
  } catch (error) {
    MessagePlugin.error(messageOf(error, fallback))
  }
}

const cancelRun = () => act(() => native.cancel(), t('nativeRuns.loadError'))

function promptRequest(pendingId: string): AskUserQuestion {
  for (const row of rows.value) {
    if (row.role !== 'assistant') continue
    for (const event of row.agentEventStream) {
      if (event.type === 'agent_prompt_required' && event.pending_id === pendingId) return event.request as AskUserQuestion
    }
  }
  return { question: '' } as AskUserQuestion
}
/** Pending draft ids of the caller (memory draft cards); reset after a review so the next read is fresh. */
let pendingDrafts: Promise<Set<string>> | null = null

provideNexusChatActions({
  async resolveApproval(pendingId, decision, args, rememberForSession) {
    const current = run.value
    if (!tenantId.value || !current) throw new Error(t('nativeRuns.loadError'))
    await resolveApproval(tenantId.value, current.id, pendingId, decision === 'approve', args, rememberForSession)
    await native.resume()
  },
  async answerPrompt(pendingId, response) {
    const text = response.declined ? t('agentStream.askUser.declinedTag')
      : summarizeAskUserAnswer(promptRequest(pendingId), response)
    await native.answerInput(text, pendingId)
  },
  planned,
  async reviewMemoryDraft(draftId, approve, title) {
    if (!tenantId.value) throw new Error(t('nativeRuns.loadError'))
    try {
      const result = await reviewMemoryDraft(tenantId.value, draftId, approve, title)
      pendingDrafts = null
      return result.status
    } catch (error) {
      if ((error as { status?: number })?.status === 409) return 'handled'
      throw error
    }
  },
  async isMemoryDraftPending(draftId) {
    if (!tenantId.value) return null
    try {
      // One request serves every card rendered together; a draft proposed after the last read refetches.
      if (!pendingDrafts || !(await pendingDrafts).has(draftId)) pendingDrafts = listPendingDraftIds(tenantId.value)
      return (await pendingDrafts).has(draftId)
    } catch {
      pendingDrafts = null
      return null
    }
  },
  async forgetMemory(entryId) {
    if (!tenantId.value) throw new Error(t('nativeRuns.loadError'))
    await archiveMemoryEntry(tenantId.value, entryId)
  },
  showArtifacts() {
    if (!props.compact) workspace.locate()
  },
})

// ---- scrolling (WeKnora index.vue) ------------------------------------------------------------

function scrollToBottom(smooth = false) {
  if (!props.compact && activeTab.value !== 'conversation') return
  const el = scrollContainer.value
  if (!el) return
  el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  userHasScrolledUp.value = false
}

function handleScroll() {
  if (!props.compact && activeTab.value !== 'conversation') return
  const el = scrollContainer.value
  if (!el) return
  userHasScrolledUp.value = el.scrollHeight - el.scrollTop - el.clientHeight > SCROLL_BOTTOM_THRESHOLD
}

function jumpToQuestion(id: string) {
  const root = scrollContainer.value
  if (!root || !id) return
  const el = root.querySelector(`[data-message-id="${CSS.escape(id)}"]`)
  if (!el) return
  const offset = el.getBoundingClientRect().top - root.getBoundingClientRect().top + root.scrollTop
  userHasScrolledUp.value = root.scrollHeight - offset >= root.clientHeight + SCROLL_BOTTOM_THRESHOLD
  el.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

/** The composer floats over the thread (WeKnora); its height pads the scroll content. */
let composerObserver: ResizeObserver | null = null
function measureLayout() {
  if (!props.compact && activeTab.value !== 'conversation') return
  composerHeight.value = composerElement.value?.offsetHeight ?? 0
  const el = scrollContainer.value
  scrollbarGutter.value = el ? el.offsetWidth - el.clientWidth : 0
}
watch(composerElement, (el, previous) => {
  if (previous && composerObserver) composerObserver.unobserve(previous)
  if (!el || typeof ResizeObserver === 'undefined') return
  composerObserver ??= new ResizeObserver(measureLayout)
  composerObserver.observe(el)
  measureLayout()
})

// v-show keeps the same scroller. Hidden layout reports zeros, so never use it to update the
// read position. On return, recompute follow mode before any newly streamed content can follow.
watch(activeTab, async (tab) => {
  if (props.compact || tab !== 'conversation' || loading.value) return
  userHasScrolledUp.value = true
  await nextTick()
  if (activeTab.value !== 'conversation') return
  measureLayout()
  handleScroll()
})

// Follow new content unless the user scrolled up to read (WeKnora).
watch(() => [rows.value.length, native.state.value.events.length, Boolean(liveActivity.value)], async () => {
  if (userHasScrolledUp.value) return
  await nextTick()
  scrollToBottom()
})
watch(() => pendingUsers.value.length, async (length, previous) => {
  if (length > (previous ?? 0)) {
    await nextTick()
    scrollToBottom()
  }
})

// ---- lifecycle --------------------------------------------------------------------------------

watch(() => run.value?.status, (status, previous) => {
  if (!status || status === previous) return
  if (status === 'waiting_approval') void loadApprovals()
  if (previous && (status === 'failed' || status === 'interrupted')) {
    // WeKnora reportError: a toast next to the error text in the answer.
    MessagePlugin.error(failureMessage(failureCode(run.value) ?? run.value?.status ?? '', run.value?.error_details))
  }
  if (previous && isTerminal(run.value)) {
    settleRun().catch(() => { /* keep current rows and pending inputs */ })
  }
})

// Fetch pending approval arguments as soon as `approval.requested` arrives over SSE,
// without waiting for the follow-up Run status refresh to reach `waiting_approval`.
watch(() => native.state.value.events.at(-1)?.event_type, (eventType) => {
  if (eventType === 'approval.requested') void loadApprovals()
})

watch(activeSessionId, (id) => {
  // A session just created from the welcome state already has its Run streaming.
  if (id && String(id) === createdSessionId) {
    createdSessionId = ''
    sessionKind.value = 'chat'
    sessionKindLoaded.value = true
    return
  }
  createdSessionId = ''
  if (!props.compact) workspace.resetChat()
  native.dispose()
  sendGeneration++
  sending.value = false
  localRunOrigin.value = undefined
  pendingUsers.value = []
  sessionAgentId.value = ''
  sessionKind.value = 'chat'
  sessionKindLoaded.value = false
  sessionAutomation.value = null
  if (!id) {
    messages.value = []
    eventsByRun.value = new Map()
    // A new session created from the welcome screen skips openSession() so its live Run
    // can keep streaming. Clear the old session's trajectory here or its request/token
    // totals leak into that new session's header.
    resetTrajectory()
    trajectoryError.value = false
    artifactRequest++; artifactsError.value = false; artifactsLoading.value = false
    sessionArtifacts.value = []
    errorText.value = ''
    void loadAgents()
    return
  }
  void openSession()
})

watch([tenantId, () => authStore.user?.id], () => {
  artifactRequest++; sessionArtifacts.value = []; artifactsError.value = false; artifactsLoading.value = false
  sendGeneration++
  sending.value = false
  localRunOrigin.value = undefined
  pendingUsers.value = []
  if (isWelcome.value) void loadAgents()
  else void openSession()
}, { flush: 'sync' })

onMounted(() => {
  if (isWelcome.value) void loadAgents()
  else void openSession()
})
onBeforeUnmount(() => {
  sendGeneration++
  if (trajectoryTimer) clearInterval(trajectoryTimer)
  artifactRequest++
  if (!props.compact) workspace.resetChat()
  native.dispose()
  composerObserver?.disconnect()
})

// Parent containers send through this: to the session, or create one from the welcome state.
defineExpose({ sendText })
</script>

<!-- Copied from WeKnora views/chat/index.vue -->
<style lang="less" scoped>
@import '../../components/css/chat-scrollbar.less';
.chat {
    // 水平方向不留 padding，让滚动条贴到内容区最右缘；
    // 消息列与输入列各自用 --chat-content-inset 做左右对称的留白（窄屏时才可见）。
    padding: 0;
    --chat-content-inset: 20px;
    box-sizing: border-box;
    flex: 1;
    // The parent .platform-route-outlet is a flex column with min-height:0
    // and overflow:hidden — we also need min-height:0 here so that our
    // own flex:1 child (.chat_thread) can shrink below its content height.
    min-height: 0;
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    max-width: 100%;
    min-width: 400px;

    &.is-embedded {
        max-width: 100%;
        min-width: 100%;
        padding: 0;
        overflow-x: hidden;
    }

    &:not(.is-embedded) {
        @media (min-width: 960px) {
            transition: padding-right var(--app-motion-slow) cubic-bezier(0.22, 0.61, 0.36, 1);
        }
    }

    &.has-references-panel:not(.is-embedded) {
        @media (min-width: 960px) {
            padding-right: var(--references-panel-width, 420px);
            box-sizing: border-box;

            .chat_scroll_box {
                padding-top: 0;
            }
        }
    }

    // 沙箱可视化右侧面板：宽度可拖拽调整（--sandbox-panel-width 由
    // composable 持久化），聊天区 padding 跟随面板宽度让位。
    &.has-sandbox-panel:not(.is-embedded) {
        @media (min-width: 960px) {
            padding-right: var(--sandbox-panel-width, 420px);
            box-sizing: border-box;
        }
    }

    &.has-sandbox-panel.has-references-panel:not(.is-embedded) {
        @media (min-width: 1400px) {
            padding-right: calc(var(--references-panel-width, 420px) + var(--sandbox-panel-width, 420px));
        }

        @media (max-width: 1399.98px) and (min-width: 960px) {
            padding-right: var(--sandbox-panel-width, 420px);
        }
    }

    &.is-embedded :deep(.answers-input) {
        position: relative;
        transform: translateX(0);
        width: 100%;
        left: 0;
        bottom: auto;
        display: flex;
        justify-content: center;
    }

    &.is-embedded :deep(.control-bar) {
        justify-content: flex-end;
    }

    &:not(.is-embedded) :deep(.answers-input) {
        position: static;
        transform: translateX(0);

        .t-textarea__inner {
            width: 100% !important;
        }
    }

    &.is-embedded :deep(.answers-input) .t-textarea__inner {
        width: 100% !important;
    }
}

.chat-child-detail { flex: 1; min-height: 0; width: 100%; overflow: hidden; }

.chat_thread {
    position: relative;
    flex: 1;
    min-height: 0;
    width: 100%;
    display: flex;
    flex-direction: column;
    overflow: hidden;
}

.chat-topbar {
    display: flex;
    align-items: center;
    gap: 12px;
    flex: 0 0 auto;
    min-height: var(--app-chat-header-height);
    width: 100%;
    min-width: 0;
    padding: 0 12px 0 var(--chat-content-inset, 20px);
    box-sizing: border-box;
    border-bottom: 1px solid var(--td-component-stroke);
    background: var(--td-bg-color-container);
}

.chat_scroll_box {
    flex: 1;
    min-height: 0;
    width: 100%;
    padding: 8px 0 0;
    box-sizing: border-box;
    overflow-y: auto;
    // Keep native message bounce without chaining scroll to the outer page.
    overscroll-behavior-y: contain;
    scroll-padding-bottom: var(--chat-composer-height, 0px);
    .chat-scrollbar();
}

// Keep the full-height message scrollbar and reserve space below the last
// message for the composer, which sits outside the bouncing scroll viewport.
.chat_scroll_content {
    display: flex;
    flex-direction: column;
    min-height: 100%;

    // Use an in-flow spacer so the content ResizeObserver also detects composer
    // height changes and keeps the last message visible when following replies.
    &::after {
        content: '';
        flex: 0 0 var(--chat-composer-height, 0px);
    }
}

.chat_composer {
    position: absolute;
    bottom: 0;
    left: 0;
    right: var(--chat-scrollbar-gutter, 0px);
    z-index: 12;
    padding: 16px 0 max(8px, env(safe-area-inset-bottom));
    background: var(--td-bg-color-container);
}

.is-embedded .chat_composer {
    padding: 0;
}

.chat_overlays {
    position: absolute;
    inset: 0 0 var(--chat-composer-height, 0px);
    pointer-events: none;

    :deep(.browser-task-preview) {
        pointer-events: auto;
    }
}

.scroll-to-bottom-btn {
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    bottom: calc(100% + 8px);
    z-index: 10;
    width: 32px;
    height: 32px;
    border-radius: 50%;
    background: var(--td-bg-color-container);
    border: 1px solid var(--td-component-stroke);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    color: var(--td-text-color-secondary);
    transition: background-color var(--app-motion-base) ease, color var(--app-motion-base) ease, box-shadow var(--app-motion-base) ease;

    &:hover {
        background: var(--td-bg-color-container-hover);
        color: var(--td-text-color-primary);
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
    }

    &:active {
        transform: translateX(-50%) scale(0.92);
    }
}

.scroll-btn-fade-enter-active,
.scroll-btn-fade-leave-active {
    transition: opacity var(--app-motion-base) ease, transform var(--app-motion-base) ease;
}

.scroll-btn-fade-enter-from,
.scroll-btn-fade-leave-to {
    opacity: 0;
    transform: translateX(-50%) translateY(8px);
}

@keyframes contentFadeIn {
    from {
        opacity: 0;
        transform: translateY(6px);
    }

    to {
        opacity: 1;
        transform: translateY(0);
    }
}

.msg-skeleton-list {
    display: flex;
    flex-direction: column;
    gap: 20px;
    max-width: 960px;
    padding: 16px 0;
    animation: contentFadeIn 0.3s ease-out;
}

.msg-skeleton-user {
    display: flex;
    justify-content: flex-end;
}

.msg-skeleton-bot {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding-left: 4px;
}

.input-container {
    min-height: 0;
    flex-shrink: 0;
    margin: 0 auto;
    width: 100%;
    max-width: 960px;
    box-sizing: border-box;
    position: relative;

    &:not(.is-embedded) {
        padding: 0 var(--chat-content-inset, 20px);
        max-width: calc(960px + 2 * var(--chat-content-inset, 20px));
    }

    &.is-embedded {
        max-width: 100%;
        width: 100%;
        margin: 0;
        padding: 12px 16px 16px;
        min-height: auto;
        box-sizing: border-box;
        overflow-x: clip;
    }
}

.chat-topbar__automation {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
    min-width: 0;
}

.chat-topbar__agent {
    padding: 2px 8px;
    border-radius: var(--app-radius-sm);
    background: var(--td-bg-color-secondarycontainer);
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-xs);
    white-space: nowrap;
}

.chat-topbar__automation-link {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: var(--app-radius-sm);
    background: color-mix(in srgb, var(--td-brand-color) 8%, var(--td-bg-color-container));
    color: var(--td-brand-color);
    font-size: var(--app-text-xs);
    text-decoration: none;
    white-space: nowrap;

    &:hover {
        background: color-mix(in srgb, var(--td-brand-color) 14%, var(--td-bg-color-container));
    }
}

.steer-receipts {
    padding: 4px 8px;
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-sm);

    span { color: var(--td-warning-color-active); }
}

.automation-session-notice {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 8px 12px;
    padding: 14px 18px;
    border: 1px solid var(--td-component-stroke);
    border-radius: var(--app-radius-lg);
    background: var(--td-bg-color-secondarycontainer);
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-sm);
    line-height: 1.6;

    > .t-icon { flex-shrink: 0; color: var(--td-brand-color); }
}

.automation-session-notice__agent {
    padding: 1px 8px;
    border-radius: var(--app-radius-sm);
    background: var(--td-bg-color-container);
    color: var(--td-text-color-primary);
    font-size: var(--app-text-xs);
    font-weight: 500;
}

.automation-session-notice__link {
    color: var(--td-brand-color);
    font-size: var(--app-text-xs);
    text-decoration: none;

    &:hover { text-decoration: underline; }
}

.msg_list {
    display: flex;
    flex-direction: column;
    gap: 16px;
    max-width: 960px;
    flex: 1;
    margin: 0 auto;
    width: 100%;
    box-sizing: border-box;

    &:not(.is-embedded) {
        padding: 0 var(--chat-content-inset, 20px);
        max-width: calc(960px + 2 * var(--chat-content-inset, 20px));
    }

    // Matches the composer's inset, and keeps text clear of the scrollbar,
    // which overlays content where the platform uses overlay scrollbars.
    &.is-embedded {
        padding: 0 16px;
    }

    /*
      给每条消息加 layout/style containment：
      - 一条消息的内部布局变化不再让浏览器去 invalidate 整个文档，
        这是修掉"hover 到 session 列表也变白"那个问题的关键。
      - 不要再用 content-visibility: auto / contain-intrinsic-size：
        agent 消息真实高度差异巨大（几百 ~ 数千 px），估的占位高度会让消息进入视口时
        反复发生"占位 -> 真实高度"的大幅 layout shift + 首次 paint 滞后，
        反而在向上滚动时制造"未画完"的白屏闪烁。
        当前 handleMsgList 全流程 ~50ms，根本无需跳过渲染，老老实实正常渲染最稳。
      - 不开 contain: paint：AgentStreamDisplay 里有 tooltip / popover 等会溢出的浮层，
        paint containment 会把它们裁掉。
    */
    .msg-item-wrapper {
        contain: layout style;
        &.is-empty-segment { display: none; }
        &.is-steer-prefix { margin-bottom: -4px; }
    }

    .message-row {
        display: flex;
        flex-direction: column;
        width: 100%;

    }

    .botanswer_laoding_gif {
        width: 24px;
        height: 18px;
        margin-left: 16px;
    }


}

</style>

<style lang="less">
.chat-rewind-popconfirm {
    .t-popconfirm__content {
        width: 280px;
        max-width: calc(100vw - 24px);
        padding: 14px 16px 12px;
        box-sizing: border-box;
    }

    .t-popconfirm__body {
        gap: 8px;
    }

    .t-popconfirm__body > .t-icon {
        flex-shrink: 0;
        margin: 0;
        padding: 3px 0 0;
        font-size: var(--app-text-xl);
    }

    .t-popconfirm__inner {
        flex: 1;
        min-width: 0;
        max-width: none;
        white-space: normal;
    }

    .chat-rewind-confirm__title {
        font-size: var(--app-text-base);
        font-weight: 500;
        line-height: 22px;
        color: var(--td-text-color-primary);
    }

    .chat-rewind-confirm__body {
        margin-top: 2px;
        font-size: var(--app-text-md);
        line-height: 20px;
        color: var(--td-text-color-secondary);
    }

    .t-popconfirm__buttons {
        display: flex;
        justify-content: flex-end;
        gap: 8px;
        margin-top: 12px;

        .t-popconfirm__confirm {
            margin-left: 0;
        }
    }
}
</style>

<!-- Copied from WeKnora views/creatChat/creatChat.vue -->
<style lang="less" scoped>
.dialogue-wrap {
    flex: 1;
    display: flex;
    justify-content: center;
    align-items: center;
    // position: relative;
}

.dialogue-answers {
    display: flex;
    flex-flow: column;
    align-items: center;
    width: 100%;
    max-width: 960px;
    gap: 24px;

    :deep(.answers-input) {
        position: static;
        transform: translateX(0);
    }
}

.create-chat-composer {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
    width: 100%;

    &.is-drag-over {
        outline: 2px dashed var(--td-brand-color);
        outline-offset: 4px;
        border-radius: var(--app-radius-lg);
    }
}

.input-container.is-drag-over {
    outline: 2px dashed var(--td-brand-color);
    outline-offset: 2px;
    border-radius: var(--app-radius-lg);
}

.project-dir-bar {
    display: flex;
    align-items: center;
    gap: 4px;
    width: 100%;
    max-width: 960px;
    padding: 0;
    box-sizing: border-box;
}

.project-dir-bar__btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    max-width: 100%;
    height: 28px;
    padding: 0 10px;
    border: 0.5px solid var(--td-component-border);
    border-radius: var(--app-radius-md);
    background: var(--td-bg-color-container);
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-sm);
    cursor: pointer;
}

.project-dir-bar__btn.is-bound {
    color: var(--td-text-color-primary);
}

.project-dir-bar__btn.is-picking,
.project-dir-bar__btn:disabled {
    cursor: default;
    opacity: 0.75;
}

.project-dir-bar__name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.project-dir-bar__clear {
    flex: 0 0 auto;
    border: none;
    background: transparent;
    padding: 0 4px;
    color: var(--td-text-color-placeholder);
    font-size: var(--app-text-base);
    line-height: 1;
    cursor: pointer;
}

.dialogue-title {
    display: flex;
    color: var(--td-text-color-primary);
    font-family: var(--app-font-family);
    font-size: clamp(var(--app-text-4xl), 2.5vw, calc(var(--app-text-4xl) + 4px));
    font-weight: 600;
    line-height: 1.25;
    text-align: center;
    text-wrap: balance;
    align-items: center;
    margin-bottom: 0;

    .icon {
        display: flex;
        width: 32px;
        height: 32px;
        justify-content: center;
        align-items: center;
        border-radius: var(--app-radius-sm);
        background: var(--td-bg-color-container);
        box-shadow: var(--td-shadow-1);
        margin-right: 12px;

        .logo_img {
            height: 24px;
            width: 24px;
        }
    }
}

</style>

<style lang="less" scoped>
/* Request errors (load or stream failures) shown above the messages. */
.nexus-chat-alert {
  width: 100%;
}

</style>

<style scoped>
.chat-view-tabs { display: flex; flex: 0 0 auto; align-items: center; gap: 4px; max-width: 100%; padding: 0; overflow-x: auto; }
.chat-view-tab { position: relative; display: inline-flex; align-items: center; gap: 7px; min-height: 42px; padding: 0 12px; border: 0; border-bottom: 2px solid transparent; background: transparent; color: var(--td-text-color-secondary); cursor: pointer; }
.chat-view-tab[aria-selected="true"] { border-bottom-color: var(--td-brand-color); color: var(--td-brand-color); font-weight: 600; }
.chat-view-tab:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: -2px; }
.chat-view-tab span { padding: 1px 6px; border-radius: 10px; background: var(--td-bg-color-secondarycontainer); font-size: var(--app-text-xs); }
.chat-tab-panel { flex: 1; min-height: 0; overflow: auto; }
.chat-trajectory-panel { width: 100%; display: flex; flex-direction: column; overflow: hidden; }

</style>
