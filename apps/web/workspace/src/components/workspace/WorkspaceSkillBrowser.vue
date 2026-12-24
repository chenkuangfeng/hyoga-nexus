<template>
  <div class="ws-skills">
    <template v-if="!opened">
      <p class="ws-skills__caption">
        <t-icon name="lock-on" size="13px" />
        <span>{{ t('workspacePanel.skillsReadonlyHint') }}</span>
      </p>

      <div v-if="loading && !loaded" class="ws-skills__state">
        <t-loading size="20px" />
        <span>{{ t('workspacePanel.loading') }}</span>
      </div>
      <div v-else-if="failed" class="ws-skills__state ws-skills__state--error">
        <t-icon name="error-circle" size="20px" />
        <span>{{ t('workspacePanel.errors.unknown') }}</span>
        <t-button size="small" variant="outline" @click="load()">{{ t('workspacePanel.retry') }}</t-button>
      </div>
      <div v-else-if="!filteredDrafts.length && !filteredSkills.length" class="ws-skills__state">
        <t-icon name="layers" size="24px" />
        <span>{{ t('workspacePanel.emptySkills') }}</span>
      </div>
      <div v-else class="ws-skills__list">
        <section v-if="filteredDrafts.length" class="ws-skills__group">
          <div class="ws-skills__group-title">{{ t('workspacePanel.skillDraftsGroup') }}</div>
          <button
            v-for="item in filteredDrafts"
            :key="`draft:${item.agent_id}:${item.name}:${item.draft_id || ''}`"
            type="button"
            class="ws-skills__row"
            @click="openDraft(item)"
          >
            <t-icon name="edit-1" size="16px" class="ws-skills__row-icon" />
            <span class="ws-skills__row-body">
              <span class="ws-skills__row-head">
                <span class="ws-skills__row-name" :title="item.name">{{ item.name }}</span>
                <t-tag size="small" theme="warning" variant="light">{{ t('workspacePanel.skillStateDraft') }}</t-tag>
              </span>
              <span class="ws-skills__row-meta">
                <span v-if="item.agent_name">{{ item.agent_name }}</span>
                <span v-if="store.agentId && item.agent_id === store.agentId" class="ws-skills__agent-pill">
                  {{ t('workspacePanel.skillCurrentAgent') }}
                </span>
                <span>{{ formatDate(item.updated_at) }}</span>
              </span>
            </span>
            <t-icon name="chevron-right" size="14px" class="ws-skills__chevron" />
          </button>
        </section>

        <section v-if="filteredSkills.length" class="ws-skills__group">
          <div class="ws-skills__group-title">{{ t('workspacePanel.skillSavedGroup') }}</div>
          <button
            v-for="skill in filteredSkills"
            :key="`skill:${skill.id || skill.name}`"
            type="button"
            class="ws-skills__row"
            @click="openSavedSkill(skill)"
          >
            <t-icon name="layers" size="16px" class="ws-skills__row-icon" />
            <span class="ws-skills__row-body">
              <span class="ws-skills__row-head">
                <span class="ws-skills__row-name" :title="skill.name">{{ skill.name }}</span>
                <t-tag size="small" :theme="skillBadgeTheme(skill)" variant="light">
                  {{ skillBadgeLabel(skill) }}
                </t-tag>
              </span>
              <span class="ws-skills__row-meta">
                <span v-if="skill.agent_name">{{ skill.agent_name }}</span>
                <span v-if="store.agentId && skill.agent_id === store.agentId" class="ws-skills__agent-pill">
                  {{ t('workspacePanel.skillCurrentAgent') }}
                </span>
                <span v-if="skill.description" class="ws-skills__desc">{{ skill.description }}</span>
              </span>
              <span v-if="skill.latest_state === 'failed' && skill.latest_error" class="ws-skills__error-line">
                {{ skill.latest_error }}
              </span>
            </span>
            <t-icon name="chevron-right" size="14px" class="ws-skills__chevron" />
          </button>
        </section>
      </div>
    </template>

    <template v-else>
      <div class="ws-skills__detail">
        <div class="ws-skills__detail-head">
          <button
            type="button"
            class="ws-skills__icon-btn"
            :aria-label="t('workspacePanel.back')"
            @click="stepBack()"
          >
            <t-icon name="chevron-left" size="16px" />
          </button>
          <span class="ws-skills__detail-title" :title="selectedFile || opened.name">
            {{ selectedFile ? selectedFile.split('/').pop() : opened.name }}
          </span>
          <t-tag size="small" :theme="opened.badgeTheme" variant="light">{{ opened.badgeLabel }}</t-tag>
          <t-tag size="small" theme="default" variant="light">
            <t-icon name="lock-on" size="12px" /> {{ t('workspacePanel.readonlyTag') }}
          </t-tag>
        </div>

        <nav class="ws-skills__crumbs" :aria-label="t('workspacePanel.pathLabel')">
          <button type="button" class="ws-skills__crumb" @click="closeSkill()">
            {{ t('workspacePanel.tabs.skills') }}
          </button>
          <span class="ws-skills__sep">/</span>
          <button
            type="button"
            class="ws-skills__crumb"
            :class="{ 'is-current': !subDir && !selectedFile }"
            @click="subDir = ''; selectedFile = ''"
          >
            {{ opened.name }}
          </button>
          <template v-for="crumb in dirCrumbs" :key="crumb.path">
            <span class="ws-skills__sep">/</span>
            <button
              type="button"
              class="ws-skills__crumb"
              :class="{ 'is-current': subDir === crumb.path && !selectedFile }"
              @click="subDir = crumb.path; selectedFile = ''"
            >
              {{ crumb.name }}
            </button>
          </template>
        </nav>

        <t-alert v-if="opened.buildError" theme="error" :message="opened.buildError" class="ws-skills__alert" />

        <div class="ws-skills__actions">
          <t-button v-if="store.chat" size="small" variant="outline" @click="askAiToRefine()">
            <template #icon><t-icon name="edit-1" /></template>
            {{ t('workspacePanel.skillEditWithAi') }}
          </t-button>
          <template v-if="selectedFile">
            <t-button size="small" variant="outline" @click="expandedVisible = true">
              <template #icon><t-icon name="fullscreen-1" /></template>
              {{ t('workspacePanel.expandPreview') }}
            </t-button>
            <t-button size="small" variant="outline" @click="downloadCurrentFile()">
              <template #icon><t-icon name="download" /></template>
              {{ t('workspacePanel.download') }}
            </t-button>
          </template>
        </div>

        <div v-if="detailLoading" class="ws-skills__state">
          <t-loading size="20px" />
          <span>{{ t('workspacePanel.loading') }}</span>
        </div>
        <div v-else-if="detailFailed" class="ws-skills__state ws-skills__state--error">
          <t-icon name="error-circle" size="20px" />
          <span>{{ t('workspacePanel.errors.unknown') }}</span>
        </div>
        <template v-else-if="selectedFile">
          <div class="ws-skills__file-meta">
            {{ formatFileSize(selectedFileBytes) }} · {{ t('workspacePanel.lines', { count: selectedFileLines }) }}
          </div>
          <pre class="ws-skills__code">{{ selectedFileContent }}</pre>
        </template>
        <div v-else class="ws-skills__entries" role="list">
          <button
            v-for="entry in visibleTreeEntries"
            :key="entry.path"
            type="button"
            role="listitem"
            class="ws-skills__entry"
            @click="entry.directory ? (subDir = entry.path) : (selectedFile = entry.path)"
          >
            <t-icon :name="entry.directory ? 'folder' : 'file-code'" size="17px" class="ws-skills__row-icon" />
            <span class="ws-skills__row-body">
              <span class="ws-skills__row-name" :title="entry.name">{{ entry.name }}</span>
              <span class="ws-skills__row-meta">
                <template v-if="entry.directory">{{ t('workspacePanel.directory') }}</template>
                <template v-else>{{ formatFileSize(entry.size) }}</template>
              </span>
            </span>
            <t-icon name="chevron-right" size="14px" class="ws-skills__chevron" />
          </button>
        </div>
      </div>

      <t-dialog
        v-model:visible="expandedVisible"
        :header="`${opened.name} / ${selectedFile}`"
        :footer="false"
        width="min(880px, 94vw)"
      >
        <pre class="ws-skills__code ws-skills__code--dialog">{{ selectedFileContent }}</pre>
      </t-dialog>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  getMySkillFiles,
  listMySkills,
  previewMyDraft,
  type MySkill,
  type MySkillDraft,
} from '@nexus-web/core/api/nexus-agents'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { formatFileSize } from '@nexus-web/core/utils/files'
import { useWorkspacePanelStore } from '@/stores/workspacePanel'

const props = defineProps<{
  query?: string
  refreshKey?: number
  focusSkill?: { name: string; draft?: boolean } | null
}>()

const { t } = useI18n()
const authStore = useAuthStore()
const store = useWorkspacePanelStore()

const loading = ref(false)
const loaded = ref(false)
const failed = ref(false)
const skills = ref<MySkill[]>([])
const drafts = ref<MySkillDraft[]>([])

interface OpenedSkillView {
  name: string
  agentName: string
  badgeLabel: string
  badgeTheme: 'default' | 'primary' | 'warning' | 'danger' | 'success'
  buildError: string | null
  files: Record<string, string>
}

const opened = ref<OpenedSkillView | null>(null)
const detailLoading = ref(false)
const detailFailed = ref(false)
const subDir = ref('')
const selectedFile = ref('')
const expandedVisible = ref(false)

let listSeq = 0
let detailSeq = 0
let buildingTimer: ReturnType<typeof setInterval> | undefined

const needle = computed(() => (props.query || '').trim().toLowerCase())

const sortedDrafts = computed(() => {
  const activeAgent = store.agentId
  return [...drafts.value].sort((a, b) => {
    const aMine = activeAgent && a.agent_id === activeAgent ? 0 : 1
    const bMine = activeAgent && b.agent_id === activeAgent ? 0 : 1
    if (aMine !== bMine) return aMine - bMine
    return b.updated_at.localeCompare(a.updated_at)
  })
})

const sortedSkills = computed(() => {
  const activeAgent = store.agentId
  return skills.value
    .filter(item => !item.archived)
    .sort((a, b) => {
      const aMine = activeAgent && a.agent_id === activeAgent ? 0 : 1
      const bMine = activeAgent && b.agent_id === activeAgent ? 0 : 1
      if (aMine !== bMine) return aMine - bMine
      return b.created_at.localeCompare(a.created_at)
    })
})

const filteredDrafts = computed(() => (
  needle.value
    ? sortedDrafts.value.filter(d => d.name.toLowerCase().includes(needle.value) || (d.agent_name || '').toLowerCase().includes(needle.value))
    : sortedDrafts.value
))

const filteredSkills = computed(() => (
  needle.value
    ? sortedSkills.value.filter(s => s.name.toLowerCase().includes(needle.value)
      || s.description.toLowerCase().includes(needle.value)
      || (s.agent_name || '').toLowerCase().includes(needle.value))
    : sortedSkills.value
))

function isBuildingState(state: string | null | undefined): boolean {
  return state === 'installing' || state === 'building' || state === 'pending'
}

function skillBadgeTheme(skill: MySkill): 'default' | 'warning' | 'danger' | 'success' {
  if (skill.superseded) return 'default'
  if (skill.latest_state === 'failed') return 'danger'
  if (isBuildingState(skill.latest_state)) return 'warning'
  return 'success'
}

function skillBadgeLabel(skill: MySkill): string {
  if (skill.superseded) return t('workspacePanel.skillStateSuperseded')
  const ver = skill.latest_version ?? skill.version ?? 1
  if (skill.latest_state === 'failed') return t('workspacePanel.skillStateFailed', { version: ver })
  if (isBuildingState(skill.latest_state)) return t('workspacePanel.skillStateBuilding', { version: ver })
  return t('workspacePanel.skillStateReady', { version: skill.version ?? ver })
}

function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString()
}

const dirCrumbs = computed(() => {
  const folder = selectedFile.value
    ? selectedFile.value.split('/').slice(0, -1).join('/')
    : subDir.value
  if (!folder) return []
  const parts = folder.split('/').filter(Boolean)
  return parts.map((name, idx) => ({ name, path: parts.slice(0, idx + 1).join('/') }))
})

function utf8Bytes(text: string): number {
  return typeof TextEncoder === 'function' ? new TextEncoder().encode(text).length : text.length
}

const visibleTreeEntries = computed(() => {
  if (!opened.value) return []
  const prefix = subDir.value ? `${subDir.value}/` : ''
  const folders = new Set<string>()
  const files: Array<{ name: string; path: string; directory: false; size: number }> = []
  for (const [path, body] of Object.entries(opened.value.files)) {
    if (!path.startsWith(prefix)) continue
    const rest = path.slice(prefix.length)
    if (!rest) continue
    const slash = rest.indexOf('/')
    if (slash >= 0) {
      folders.add(rest.slice(0, slash))
    } else {
      files.push({
        name: rest,
        path,
        directory: false,
        size: utf8Bytes(body),
      })
    }
  }
  const dirRows = [...folders].sort().map(name => ({
    name,
    path: prefix + name,
    directory: true as const,
    size: 0,
  }))
  files.sort((a, b) => (a.name === 'SKILL.md' ? -1 : b.name === 'SKILL.md' ? 1 : a.name.localeCompare(b.name)))
  return [...dirRows, ...files]
})

const selectedFileContent = computed(() => (
  opened.value && selectedFile.value ? (opened.value.files[selectedFile.value] ?? '') : ''
))
const selectedFileBytes = computed(() => utf8Bytes(selectedFileContent.value))
const selectedFileLines = computed(() => (
  selectedFileContent.value ? selectedFileContent.value.split('\n').length : 0
))

async function load(silent = false) {
  const tenantId = authStore.effectiveTenantId
  if (!tenantId) return
  const seq = ++listSeq
  if (!silent) {
    loading.value = true
    failed.value = false
  }
  try {
    const res = await listMySkills(tenantId)
    if (seq !== listSeq) return
    skills.value = Array.isArray(res?.skills) ? res.skills : []
    drafts.value = Array.isArray(res?.drafts) ? res.drafts : []
    loaded.value = true
    if (props.focusSkill) applyFocusSkill(props.focusSkill)
  } catch {
    if (seq === listSeq && !silent) failed.value = true
  } finally {
    if (seq === listSeq && !silent) loading.value = false
  }
}

async function openDraft(item: MySkillDraft) {
  const tenantId = authStore.effectiveTenantId
  if (!tenantId || !item.agent_id) return
  const seq = ++detailSeq
  detailLoading.value = true
  detailFailed.value = false
  subDir.value = ''
  selectedFile.value = ''
  opened.value = {
    name: item.name,
    agentName: item.agent_name || '',
    badgeLabel: t('workspacePanel.skillStateDraft'),
    badgeTheme: 'warning',
    buildError: null,
    files: {},
  }
  try {
    const detail = await previewMyDraft(tenantId, item.name, item.agent_id, item.draft_id)
    if (seq !== detailSeq || !opened.value) return
    opened.value = {
      ...opened.value,
      files: { 'SKILL.md': detail.skill_md, ...detail.files },
    }
  } catch {
    if (seq === detailSeq) detailFailed.value = true
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

async function openSavedSkill(skill: MySkill) {
  const tenantId = authStore.effectiveTenantId
  if (!tenantId || !skill.id) return
  const seq = ++detailSeq
  detailLoading.value = true
  detailFailed.value = false
  subDir.value = ''
  selectedFile.value = ''
  opened.value = {
    name: skill.name,
    agentName: skill.agent_name || '',
    badgeLabel: skillBadgeLabel(skill),
    badgeTheme: skillBadgeTheme(skill),
    buildError: skill.latest_state === 'failed' ? skill.latest_error : null,
    files: {},
  }
  try {
    const detail = await getMySkillFiles(tenantId, skill.id)
    if (seq !== detailSeq || !opened.value) return
    const buildTheme = detail.build_state === 'failed'
      ? 'danger'
      : isBuildingState(detail.build_state)
        ? 'warning'
        : 'success'
    const buildLabel = detail.build_state === 'failed'
      ? t('workspacePanel.skillStateFailed', { version: detail.version })
      : isBuildingState(detail.build_state)
        ? t('workspacePanel.skillStateBuilding', { version: detail.version })
        : t('workspacePanel.skillStateReady', { version: detail.version })
    opened.value = {
      name: detail.name,
      agentName: detail.agent_name || skill.agent_name || '',
      badgeLabel: skill.superseded ? t('workspacePanel.skillStateSuperseded') : buildLabel,
      badgeTheme: skill.superseded ? 'default' : buildTheme,
      buildError: detail.build_state === 'failed' ? detail.build_error : null,
      files: { 'SKILL.md': detail.skill_md, ...detail.files },
    }
  } catch {
    if (seq === detailSeq) detailFailed.value = true
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

function applyFocusSkill(target: { name: string; draft?: boolean }) {
  if (target.draft) {
    const draft = sortedDrafts.value.find(d => d.name === target.name)
    if (draft) { void openDraft(draft); return }
  }
  const saved = sortedSkills.value.find(s => s.name === target.name)
  if (saved) void openSavedSkill(saved)
  else {
    const draft = sortedDrafts.value.find(d => d.name === target.name)
    if (draft) void openDraft(draft)
  }
}

function closeSkill() {
  detailSeq++
  opened.value = null
  subDir.value = ''
  selectedFile.value = ''
}

function stepBack() {
  if (selectedFile.value) {
    selectedFile.value = ''
    return
  }
  if (subDir.value) {
    const slash = subDir.value.lastIndexOf('/')
    subDir.value = slash > 0 ? subDir.value.slice(0, slash) : ''
    return
  }
  closeSkill()
}

function askAiToRefine() {
  if (!opened.value) return
  store.requestPrefill(t('workspacePanel.editSkillPrompt', { name: opened.value.name }))
}

function downloadCurrentFile() {
  if (!opened.value || !selectedFile.value) return
  const blob = new Blob([selectedFileContent.value], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement?.('a')
  if (!anchor) return
  anchor.href = url
  anchor.download = selectedFile.value.split('/').pop() || `${opened.value.name}.txt`
  anchor.click()
  URL.revokeObjectURL(url)
}

watch(() => props.refreshKey, () => { void load(true) })
watch(() => authStore.effectiveTenantId, () => {
  closeSkill()
  loaded.value = false
  void load()
})
watch(() => props.focusSkill, target => {
  if (target && loaded.value) applyFocusSkill(target)
})

onMounted(() => {
  void load()
  buildingTimer = setInterval(() => {
    if (skills.value.some(item => isBuildingState(item.latest_state))) {
      void load(true)
    }
  }, 4000)
})

onBeforeUnmount(() => {
  listSeq++
  detailSeq++
  if (buildingTimer) clearInterval(buildingTimer)
})
</script>

<style scoped lang="less">
.ws-skills {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.ws-skills__caption {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 8px 12px;
  font-size: var(--app-text-xs);
  color: var(--td-text-color-secondary);
  background: var(--td-bg-color-secondarycontainer);
  border-bottom: 1px solid var(--td-component-stroke);
}

.ws-skills__list,
.ws-skills__entries {
  display: flex;
  flex-direction: column;
  padding: 6px;
  gap: 2px;
}

.ws-skills__group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 8px;
}

.ws-skills__group-title {
  padding: 4px 8px;
  font-size: var(--app-text-xs);
  font-weight: 600;
  color: var(--td-text-color-placeholder);
}

.ws-skills__row,
.ws-skills__entry {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-primary);
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--td-bg-color-container-hover);
  }
}

.ws-skills__row-icon {
  flex-shrink: 0;
  margin-top: 2px;
  color: var(--td-text-color-secondary);
}

.ws-skills__row-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ws-skills__row-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}

.ws-skills__row-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--app-text-md);
  font-weight: 500;
}

.ws-skills__row-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: var(--app-text-xs);
  color: var(--td-text-color-placeholder);
}

.ws-skills__desc {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.ws-skills__agent-pill {
  padding: 1px 5px;
  border-radius: var(--app-radius-sm);
  background: var(--td-brand-color-light);
  color: var(--td-brand-color);
}

.ws-skills__error-line {
  font-size: var(--app-text-xs);
  color: var(--td-error-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-skills__chevron {
  flex-shrink: 0;
  margin-top: 3px;
  color: var(--td-text-color-placeholder);
}

.ws-skills__detail {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 8px;
  gap: 8px;
}

.ws-skills__detail-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.ws-skills__detail-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--app-text-md);
  font-weight: 600;
}

.ws-skills__icon-btn {
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-secondary);
  cursor: pointer;

  &:hover {
    color: var(--td-text-color-primary);
    background: var(--td-bg-color-container-hover);
  }
}

.ws-skills__crumbs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
  font-size: var(--app-text-xs);
}

.ws-skills__crumb {
  border: 0;
  background: transparent;
  color: var(--td-text-color-secondary);
  cursor: pointer;
  padding: 2px 4px;
  border-radius: var(--app-radius-sm);

  &:hover,
  &.is-current {
    color: var(--td-text-color-primary);
    background: var(--td-bg-color-container-hover);
  }
}

.ws-skills__sep {
  color: var(--td-text-color-placeholder);
}

.ws-skills__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ws-skills__alert {
  margin: 0;
}

.ws-skills__file-meta {
  font-size: var(--app-text-xs);
  color: var(--td-text-color-placeholder);
}

.ws-skills__code {
  flex: 1;
  min-height: 180px;
  margin: 0;
  padding: 10px;
  overflow: auto;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-sm);
  background: var(--td-bg-color-container);
  font-family: var(--app-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
  font-size: var(--app-text-sm);
  white-space: pre;

  &--dialog {
    max-height: 70vh;
  }
}

.ws-skills__state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 36px 16px;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-md);
  text-align: center;

  &--error {
    color: var(--td-error-color);
  }
}
</style>
