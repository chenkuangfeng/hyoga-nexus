<template>
  <section v-if="store.sessionId && (totalCount > 0 || store.busy || store.failed)" class="ws-current">
    <button
      type="button"
      class="ws-current__toggle"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="ws-current__title">
        <t-icon :name="expanded ? 'chevron-down' : 'chevron-right'" size="14px" />
        <t-icon name="chat" size="15px" />
        <span>{{ t('workspacePanel.current') }}</span>
      </span>
      <span class="ws-current__badge">{{ totalCount }}</span>
    </button>

    <div v-if="expanded" class="ws-current__body">
      <div v-if="store.busy && !latestArtifacts.length" class="ws-current__status">
        <t-loading size="16px" />
        <span>{{ t('workspacePanel.loading') }}</span>
      </div>
      <div v-else-if="store.failed" class="ws-current__status ws-current__status--error">
        <span>{{ t('consoleLayout.artifactFailed') }}</span>
        <t-button size="small" variant="text" @click="store.retry++">{{ t('workspacePanel.retry') }}</t-button>
      </div>

      <div v-if="agentSkills.length" class="ws-current__group">
        <div class="ws-current__group-label">{{ t('workspacePanel.currentSkills') }}</div>
        <button
          v-for="item in agentSkills"
          :key="item.key"
          type="button"
          class="ws-current__skill-row"
          @click="$emit('openSkill', { name: item.name, draft: item.draft })"
        >
          <t-icon :name="item.draft ? 'edit-1' : 'layers'" size="14px" />
          <span class="ws-current__name" :title="item.name">{{ item.name }}</span>
          <t-tag size="small" :theme="item.theme" variant="light">{{ item.label }}</t-tag>
        </button>
      </div>

      <div v-if="latestArtifacts.length" class="ws-current__group">
        <div class="ws-current__group-label">{{ t('workspacePanel.currentDeliverables') }}</div>
        <RunArtifactCards :items="latestArtifacts" sidebar :focus-id="focusArtifactId">
          <template #actions="{ item }">
            <t-button
              v-if="store.chat"
              size="small"
              variant="text"
              shape="square"
              :title="t('workspacePanel.attach')"
              :aria-label="t('workspacePanel.attach')"
              @click="store.attach({ artifact_id: item.id, name: item.file_name })"
            >
              <t-icon name="attach" />
            </t-button>
            <t-tag
              v-if="savedPaths.get(item.id)"
              size="small"
              theme="success"
              variant="light"
              class="ws-current__saved-tag"
              @click="$emit('openSaved', savedPaths.get(item.id)!)"
            >
              {{ t('workspacePanel.savedBadge') }}
            </t-tag>
            <t-button
              v-else
              size="small"
              variant="text"
              shape="square"
              :title="t('workspacePanel.saveAs')"
              :aria-label="t('workspacePanel.saveAs')"
              @click="$emit('save', item)"
            >
              <t-icon name="save" />
            </t-button>
          </template>
        </RunArtifactCards>
      </div>

      <div v-if="referencedItems.length" class="ws-current__group">
        <div class="ws-current__group-label">{{ t('workspacePanel.currentReferences') }}</div>
        <button
          v-for="refItem in referencedItems"
          :key="refItem.artifact_id || refItem.path"
          type="button"
          class="ws-current__ref-row"
          @click="$emit('locateRef', refItem)"
        >
          <t-icon :name="getFileIcon(refItem.name || refItem.path || '')" size="14px" />
          <span class="ws-current__name" :title="refItem.path || refItem.name">
            {{ refItem.path || refItem.name }}
          </span>
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ArtifactLibraryItem } from '@nexus-web/core/api/artifacts'
import type { WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { listMySkills, type MySkill, type MySkillDraft } from '@nexus-web/core/api/nexus-agents'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { getFileIcon } from '@nexus-web/core/utils/files'
import { useWorkspacePanelStore } from '@/stores/workspacePanel'
import RunArtifactCards from '@/views/chat/components/RunArtifactCards.vue'

const props = defineProps<{
  savedPaths: Map<string, string>
  focusArtifactId?: string
  refreshKey?: number
}>()

defineEmits<{
  save: [item: ArtifactLibraryItem]
  openSaved: [path: string]
  openSkill: [payload: { name: string; draft: boolean }]
  locateRef: [target: WorkspaceRef]
}>()

const { t } = useI18n()
const authStore = useAuthStore()
const store = useWorkspacePanelStore()

const expanded = ref(true)
const drafts = ref<MySkillDraft[]>([])
const skills = ref<MySkill[]>([])
let skillReq = 0

/** Collapse earlier versions of the same file within the active session so the latest output is shown cleanly. */
const latestArtifacts = computed(() => {
  const byKey = new Map<string, ArtifactLibraryItem>()
  for (const item of store.artifacts) {
    byKey.set(item.source_path || item.file_name || item.id, item)
  }
  return [...byKey.values()].reverse()
})

const referencedItems = computed(() => {
  const merged = new Map<string, WorkspaceRef>()
  for (const item of [...store.pending, ...store.history]) {
    const key = item.artifact_id || item.path || item.name
    if (key) merged.set(key, item)
  }
  return [...merged.values()]
})

const agentSkills = computed(() => {
  const rows: Array<{
    key: string
    name: string
    draft: boolean
    label: string
    theme: 'warning' | 'danger' | 'success'
  }> = []
  for (const d of drafts.value) {
    rows.push({
      key: `draft:${d.name}:${d.draft_id || ''}`,
      name: d.name,
      draft: true,
      label: t('workspacePanel.skillStateDraft'),
      theme: 'warning',
    })
  }
  for (const s of skills.value.filter(x => !x.archived && !x.superseded).slice(0, 3)) {
    const ver = s.latest_version ?? s.version ?? 1
    const failed = s.latest_state === 'failed'
    const building = s.latest_state === 'installing' || s.latest_state === 'building' || s.latest_state === 'pending'
    rows.push({
      key: `skill:${s.id || s.name}`,
      name: s.name,
      draft: false,
      label: failed
        ? t('workspacePanel.skillStateFailed', { version: ver })
        : building
          ? t('workspacePanel.skillStateBuilding', { version: ver })
          : t('workspacePanel.skillStateReady', { version: s.version ?? ver }),
      theme: failed ? 'danger' : building ? 'warning' : 'success',
    })
  }
  return rows
})

const totalCount = computed(() => (
  latestArtifacts.value.length + referencedItems.value.length + agentSkills.value.length
))

async function loadAgentSkills() {
  const tenantId = authStore.effectiveTenantId
  const agentId = store.agentId
  const seq = ++skillReq
  if (!tenantId || !agentId) {
    drafts.value = []
    skills.value = []
    return
  }
  try {
    const res = await listMySkills(tenantId, agentId)
    if (seq !== skillReq) return
    drafts.value = Array.isArray(res?.drafts) ? res.drafts : []
    skills.value = Array.isArray(res?.skills) ? res.skills : []
  } catch {
    if (seq === skillReq) {
      drafts.value = []
      skills.value = []
    }
  }
}

watch([() => authStore.effectiveTenantId, () => store.agentId, () => props.refreshKey], () => {
  void loadAgentSkills()
}, { immediate: true })

watch(() => props.focusArtifactId, id => {
  if (id) expanded.value = true
})
</script>

<style scoped lang="less">
.ws-current {
  flex-shrink: 0;
  border-bottom: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-container);
}

.ws-current__toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border: 0;
  background: transparent;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-sm);
  font-weight: 600;
  cursor: pointer;

  &:hover {
    background: var(--td-bg-color-container-hover);
  }
}

.ws-current__title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.ws-current__badge {
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--td-brand-color-light);
  color: var(--td-brand-color);
  font-size: var(--app-text-xs);
  line-height: 18px;
  text-align: center;
}

.ws-current__body {
  max-height: 220px;
  overflow-y: auto;
  padding: 2px 8px 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ws-current__group {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ws-current__group-label {
  padding: 2px 4px;
  font-size: var(--app-text-xs);
  color: var(--td-text-color-placeholder);
}

.ws-current__skill-row,
.ws-current__ref-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 6px;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-sm);
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--td-bg-color-container-hover);
  }
}

.ws-current__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-current__saved-tag {
  cursor: pointer;
}

.ws-current__status {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  font-size: var(--app-text-xs);
  color: var(--td-text-color-secondary);

  &--error {
    color: var(--td-error-color);
  }
}
</style>
