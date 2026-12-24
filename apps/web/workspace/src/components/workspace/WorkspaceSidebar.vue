<template>
  <aside
    class="workspace-panel"
    :class="{ 'workspace-panel--collapsed': store.collapsed, 'workspace-panel--resizing': store.resizing }"
    :style="{ width: `${store.displayWidth}px` }"
    role="complementary"
    :aria-label="t('workspacePanel.title')"
  >
    <PanelResizeHandle
      v-if="!store.collapsed"
      edge="left"
      :label="t('knowledgeStages.resizeDrawer')"
      :value="store.width"
      :min="WORKSPACE_PANEL_MIN_WIDTH"
      :max="WORKSPACE_PANEL_MAX_WIDTH"
      @start="startResize"
      @resize="resizePanel"
      @end="store.resizing = false"
    />

    <div v-if="store.collapsed" class="workspace-panel__rail">
      <t-tooltip :content="t('workspacePanel.expand')" placement="left">
        <button
          type="button"
          class="workspace-panel__rail-button"
          :aria-label="t('workspacePanel.expand')"
          @click="store.expand()"
        >
          <t-icon name="chevron-left" size="18px" />
        </button>
      </t-tooltip>
      <t-tooltip :content="t('workspacePanel.title')" placement="left">
        <button
          type="button"
          class="workspace-panel__rail-button"
          :aria-label="t('workspacePanel.title')"
          @click="store.expand()"
        >
          <t-icon name="folder" size="20px" />
        </button>
      </t-tooltip>
    </div>

    <template v-else>
      <header class="workspace-panel__header">
        <div class="workspace-panel__title">
          <t-icon name="folder" size="18px" />
          <button type="button" class="ws-title" :disabled="editing" @click="goRoot()">
            {{ t('workspacePanel.title') }}
          </button>
          <t-tag v-if="activeTab === 'skills' || (activeTab === 'files' && listing?.readonly)" size="small" variant="light" theme="default">
            {{ t('workspacePanel.readonlyTag') }}
          </t-tag>
        </div>
        <div class="workspace-panel__actions">
          <template v-if="activeTab === 'files' && !editing && !listing?.readonly">
            <t-button
              v-for="action in (['create', 'mkdir', 'upload'] as const)"
              :key="action"
              size="small"
              variant="text"
              shape="square"
              :title="label(action)"
              :aria-label="label(action)"
              @click="action === 'upload' ? picker?.click() : promptAction(action)"
            >
              <t-icon :name="action === 'create' ? 'file-add' : action === 'mkdir' ? 'folder-add' : 'upload'" />
            </t-button>
            <input ref="picker" type="file" hidden @change="upload" />
          </template>
          <t-tooltip :content="t('workspacePanel.refresh')" placement="bottom">
            <button
              type="button"
              class="workspace-panel__icon-button"
              :aria-label="t('workspacePanel.refresh')"
              :disabled="loading"
              @click="refresh()"
            >
              <t-icon name="refresh" size="16px" />
            </button>
          </t-tooltip>
          <t-tooltip :content="t('workspacePanel.collapse')" placement="bottom">
            <button
              type="button"
              class="workspace-panel__icon-button"
              :aria-label="t('workspacePanel.collapse')"
              @click="store.collapse()"
            >
              <t-icon name="chevron-right" size="16px" />
            </button>
          </t-tooltip>
        </div>
      </header>

      <div v-if="!selected" class="workspace-panel__search">
        <t-input
          v-model="searchQuery"
          size="small"
          clearable
          :maxlength="255"
          :placeholder="activeTab === 'skills' ? t('workspacePanel.searchSkillsPlaceholder') : t('workspacePanel.searchPlaceholder')"
        >
          <template #prefix-icon><t-icon name="search" size="14px" /></template>
        </t-input>
      </div>

      <WorkspaceCurrentSession
        v-if="!selected && store.sessionId"
        :saved-paths="savedByArtifact"
        :focus-artifact-id="focusArtifactId"
        :refresh-key="panelRefreshSeq"
        @save="saveCopy"
        @open-saved="openPathDirectly"
        @open-skill="openSkillFromCurrent"
        @locate-ref="locateReference"
      />

      <nav v-if="!selected" class="workspace-panel__tabs" role="tablist" :aria-label="t('workspacePanel.title')">
        <button
          v-for="(tab, idx) in TABS"
          :key="tab"
          type="button"
          role="tab"
          class="workspace-panel__tab"
          :class="{ 'is-active': activeTab === tab }"
          :aria-selected="activeTab === tab"
          :tabindex="activeTab === tab ? 0 : -1"
          @click="switchTab(tab)"
          @keydown.right.prevent="moveTab(idx, 1)"
          @keydown.left.prevent="moveTab(idx, -1)"
        >
          {{ t(`workspacePanel.tabs.${tab}`) }}
        </button>
      </nav>

      <t-dialog
        v-model:visible="dialog"
        :header="label(command)"
        :confirm-btn="{ loading: processing }"
        :on-confirm="submitAction"
        width="min(440px, 94vw)"
      >
        <t-input v-model="target" :aria-label="t('workspacePanel.pathLabel')" @enter="submitAction" />
        <p class="workspace-panel__dialog-hint">{{ t('workspacePanel.targetHint') }}</p>
        <t-alert v-if="actionError" theme="error" :message="actionError" />
      </t-dialog>

      <!-- File detail view (shared across files / search / recent / favorites) -->
      <template v-if="selected">
        <div class="workspace-panel__detail">
          <div class="workspace-panel__detail-head">
            <button
              type="button"
              class="workspace-panel__icon-button"
              :aria-label="t('workspacePanel.back')"
              @click="closeDetail()"
            >
              <t-icon name="chevron-left" size="16px" />
            </button>
            <span class="workspace-panel__detail-name" :title="selected.path">{{ selected.name }}</span>
          </div>

          <div class="workspace-panel__detail-actions">
            <t-button
              v-if="store.chat && usable(selected) && !editing"
              size="small"
              theme="primary"
              variant="outline"
              :disabled="store.pending?.length >= 12"
              @click="attach(false)"
            >
              <template #icon><t-icon name="attach" /></template>
              {{ label('attach') }}
            </t-button>
            <t-button
              v-if="store.chat && canEdit && !editing"
              size="small"
              variant="outline"
              @click="attach(true)"
            >
              <template #icon><t-icon name="edit-1" /></template>
              {{ label('aiEdit') }}
            </t-button>
            <t-button v-if="canEdit" size="small" variant="outline" :disabled="editing" @click="startEdit()">
              <template #icon><t-icon name="edit" /></template>
              {{ t('workspacePanel.edit') }}
            </t-button>
            <t-button
              v-if="file && !file.binary && !editing"
              size="small"
              variant="outline"
              @click="expandedPreviewVisible = true"
            >
              <template #icon><t-icon name="fullscreen-1" /></template>
              {{ label('expandPreview') }}
            </t-button>
            <t-button size="small" variant="outline" :loading="downloading" @click="download(selected)">
              <template #icon><t-icon name="download" /></template>
              {{ t('workspacePanel.download') }}
            </t-button>
            <t-button
              v-if="!selected.readonly"
              size="small"
              theme="danger"
              variant="outline"
              :loading="deleting"
              @click="remove(selected)"
            >
              <template #icon><t-icon name="delete" /></template>
              {{ t('workspacePanel.delete') }}
            </t-button>
          </div>

          <div v-if="usable(selected) && !editing" class="workspace-panel__detail-subactions">
            <t-button size="small" variant="text" @click="toggleFavorite">
              <template #icon><t-icon :name="favorite ? 'star-filled' : 'star'" /></template>
              {{ label(favorite ? 'unstar' : 'favorites') }}
            </t-button>
            <t-button
              v-for="action in (['rename', 'copy', 'move'] as const)"
              :key="action"
              size="small"
              variant="text"
              @click="promptAction(action)"
            >
              {{ label(action) }}
            </t-button>
            <t-button size="small" variant="text" @click="copyPath">{{ label('copyPath') }}</t-button>
          </div>

          <t-alert v-if="changed" theme="warning" :message="label('changed')" />
          <p v-if="selected.readonly" class="workspace-panel__notice">
            <t-icon name="lock-on" size="14px" />
            {{ t('workspacePanel.readonlyHint', { reason: readonlyReason(selected.readonly_reason) }) }}
          </p>

          <div v-if="fileLoading" class="workspace-panel__state">
            <t-loading size="20px" />
            <span>{{ t('workspacePanel.loading') }}</span>
          </div>
          <div v-else-if="fileError" class="workspace-panel__state workspace-panel__state--error">
            <t-icon name="error-circle" size="20px" />
            <span>{{ errorText(fileError) }}</span>
            <t-button size="small" variant="outline" @click="openFile(selected)">
              {{ t('workspacePanel.retry') }}
            </t-button>
          </div>
          <template v-else-if="file">
            <div v-if="saveError" class="workspace-panel__notice workspace-panel__notice--error">
              <t-icon name="error-circle" size="14px" />
              <span>{{ errorText(saveError) }}</span>
              <t-button size="small" variant="text" @click="reloadFile()">{{ t('workspacePanel.reload') }}</t-button>
            </div>

            <template v-if="editing">
              <textarea
                v-model="draft"
                class="workspace-panel__editor"
                spellcheck="false"
                :aria-label="t('workspacePanel.editorLabel', { name: selected.name })"
              />
              <div class="workspace-panel__editor-actions">
                <t-button size="small" theme="primary" :loading="saving" @click="save()">
                  {{ t('workspacePanel.save') }}
                </t-button>
                <t-button size="small" variant="outline" :disabled="saving" @click="cancelEdit()">
                  {{ t('workspacePanel.cancel') }}
                </t-button>
              </div>
            </template>

            <template v-else-if="file.binary">
              <div class="workspace-panel__state">
                <t-icon :name="previewUrl ? 'image' : 'file'" size="24px" />
                <span>{{ previewUrl ? selected.name : t('workspacePanel.binaryHint') }}</span>
              </div>
              <div v-if="previewUrl" class="workspace-panel__preview">
                <img :src="previewUrl" :alt="selected.name" />
              </div>
              <t-button
                v-if="!previewUrl"
                size="small"
                variant="outline"
                :loading="downloading"
                @click="download(selected)"
              >
                <template #icon><t-icon name="download" /></template>
                {{ t('workspacePanel.download') }}
              </t-button>
            </template>

            <template v-else>
              <div class="workspace-panel__file-meta">
                {{ selected.path }} · {{ formatFileSize(file.size) }} · {{ t('workspacePanel.lines', { count: file.total_lines }) }}
              </div>
              <div v-if="file.next_line" class="workspace-panel__file-meta">
                {{ t('workspacePanel.previewLimited', { shown: contentLines, total: file.total_lines }) }}
              </div>
              <pre class="workspace-panel__preview-text">{{ file.content }}</pre>
            </template>
          </template>
        </div>

        <t-dialog
          v-model:visible="expandedPreviewVisible"
          :header="selected.path"
          :footer="false"
          width="min(880px, 94vw)"
        >
          <pre class="workspace-panel__preview-text workspace-panel__preview-text--dialog">{{ file?.content }}</pre>
        </t-dialog>
      </template>

      <!-- Skills tab (read-only) -->
      <WorkspaceSkillBrowser
        v-else-if="activeTab === 'skills'"
        :query="searchQuery"
        :refresh-key="panelRefreshSeq"
        :focus-skill="focusedSkill"
      />

      <!-- Cross-session Artifacts tab -->
      <div v-else-if="activeTab === 'artifacts'" class="workspace-panel__artifacts">
        <p class="workspace-panel__caption">
          <t-icon name="info-circle" size="13px" />
          <span>{{ t('workspacePanel.artifactsHint') }}</span>
        </p>
        <div class="workspace-panel__artifacts-body">
          <NexusArtifactPanel :items="[]" :loading="false" :error="false" initial="all" no-session :focus-id="focusArtifactId">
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
                v-if="savedByArtifact.get(item.id)"
                size="small"
                theme="success"
                variant="light"
                class="workspace-panel__saved-tag"
                @click="openPathDirectly(savedByArtifact.get(item.id)!)"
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
                @click="saveCopy(item)"
              >
                <t-icon name="save" />
              </t-button>
            </template>
          </NexusArtifactPanel>
        </div>
      </div>

      <!-- Overview lists: Search / Recent / Favorites -->
      <div v-else-if="isSearchActive || activeTab === 'recent' || activeTab === 'favorites'" class="workspace-panel__body" role="list">
        <div v-if="overviewLoading && !overviewRows.length" class="workspace-panel__state">
          <t-loading size="20px" />
          <span>{{ t('workspacePanel.loading') }}</span>
        </div>
        <div v-else-if="overviewFailed" class="workspace-panel__state workspace-panel__state--error">
          <t-icon name="error-circle" size="20px" />
          <span>{{ t('workspacePanel.errors.unknown') }}</span>
          <t-button size="small" variant="outline" @click="loadOverview()">{{ t('workspacePanel.retry') }}</t-button>
        </div>
        <div v-else-if="!overviewRows.length" class="workspace-panel__state">
          <t-icon name="folder-open" size="24px" />
          <span>
            {{ isSearchActive ? t('workspacePanel.emptySearch')
              : activeTab === 'recent' ? t('workspacePanel.emptyRecent')
                : t('workspacePanel.emptyFavorites') }}
          </span>
        </div>
        <template v-else>
          <div
            v-for="entry in overviewRows"
            :key="entry.path"
            class="workspace-panel__row-wrap"
            role="listitem"
            :draggable="store.chat && usable(entry)"
            @dragstart="store.dragged = entry"
            @dragend="store.dragged = null"
          >
            <button type="button" class="workspace-panel__row" @click="openOverviewEntry(entry)">
              <span class="workspace-panel__row-icon" aria-hidden="true">
                <t-icon :name="entryIcon(entry)" size="18px" />
              </span>
              <span class="workspace-panel__row-main">
                <span class="workspace-panel__row-name" :title="entry.name">{{ entry.name }}</span>
                <span class="workspace-panel__row-meta">{{ entry.path }} · {{ formatFileSize(entry.size) }}</span>
              </span>
            </button>
            <div class="workspace-panel__row-actions">
              <button
                v-if="store.chat && usable(entry)"
                type="button"
                class="workspace-panel__mini-btn"
                :title="t('workspacePanel.attach')"
                :aria-label="t('workspacePanel.attach')"
                @click.stop="store.attach({ name: entry.name, path: entry.path, revision: entry.revision })"
              >
                <t-icon name="attach" size="14px" />
              </button>
            </div>
          </div>
          <div v-if="overviewMore" class="workspace-panel__more">
            <t-button size="small" variant="text" :loading="overviewLoading" @click="loadOverview(overviewRows.length)">
              {{ t('workspacePanel.more') }}
            </t-button>
          </div>
        </template>
      </div>

      <!-- Default: Direct `/` File Tree -->
      <template v-else>
        <nav class="workspace-panel__crumbs" :aria-label="t('workspacePanel.pathLabel')">
          <button
            type="button"
            class="workspace-panel__crumb"
            :class="{ 'is-current': currentPath === '/' }"
            @click="loadDirectory('/')"
          >
            /
          </button>
          <template v-for="crumb in breadcrumbs" :key="crumb.path">
            <span class="workspace-panel__crumb-separator" aria-hidden="true">›</span>
            <button
              type="button"
              class="workspace-panel__crumb"
              :class="{ 'is-current': crumb.path === currentPath }"
              @click="loadDirectory(crumb.path)"
            >
              {{ crumb.name }}
            </button>
          </template>
        </nav>

        <div class="workspace-panel__body" role="list" :aria-busy="loading">
          <div v-if="loading && !listing" class="workspace-panel__state">
            <t-loading size="20px" />
            <span>{{ t('workspacePanel.loading') }}</span>
          </div>
          <div v-else-if="error" class="workspace-panel__state workspace-panel__state--error">
            <t-icon name="error-circle" size="20px" />
            <span>{{ errorText(error) }}</span>
            <t-button size="small" variant="outline" @click="refresh()">{{ t('workspacePanel.retry') }}</t-button>
          </div>
          <div v-else-if="!listing || listing.entries.length === 0" class="workspace-panel__state">
            <t-icon name="folder-open" size="24px" />
            <span>{{ t('workspacePanel.empty') }}</span>
          </div>
          <template v-else>
            <div
              v-for="entry in listing.entries"
              :key="entry.path"
              class="workspace-panel__row-wrap"
              role="listitem"
              :draggable="store.chat && usable(entry)"
              @dragstart="store.dragged = entry"
              @dragend="store.dragged = null"
            >
              <button
                type="button"
                class="workspace-panel__row"
                :class="{ 'is-readonly': entry.readonly }"
                @click="openEntry(entry)"
              >
                <span class="workspace-panel__row-icon" aria-hidden="true">
                  <t-icon :name="entryIcon(entry)" size="18px" />
                </span>
                <span class="workspace-panel__row-main">
                  <span class="workspace-panel__row-name" :title="entry.name">{{ entry.name }}</span>
                  <span class="workspace-panel__row-meta">
                    <template v-if="entry.directory">{{ t('workspacePanel.directory') }}</template>
                    <template v-else>{{ formatFileSize(entry.size) }} · {{ formatDate(entry.modified_at) }}</template>
                    <span v-if="entry.readonly" class="workspace-panel__lock">
                      <t-icon name="lock-on" size="12px" />
                      {{ readonlyReason(entry.readonly_reason) }}
                    </span>
                  </span>
                </span>
              </button>
              <div class="workspace-panel__row-actions">
                <button
                  v-if="store.chat && usable(entry)"
                  type="button"
                  class="workspace-panel__mini-btn"
                  :title="t('workspacePanel.attach')"
                  :aria-label="t('workspacePanel.attach')"
                  @click.stop="store.attach({ name: entry.name, path: entry.path, revision: entry.revision })"
                >
                  <t-icon name="attach" size="14px" />
                </button>
                <button
                  v-if="!entry.readonly"
                  type="button"
                  class="workspace-panel__mini-btn workspace-panel__mini-btn--danger"
                  :title="t('workspacePanel.delete')"
                  :aria-label="t('workspacePanel.delete')"
                  @click.stop="remove(entry)"
                >
                  <t-icon name="delete" size="14px" />
                </button>
              </div>
            </div>
            <p v-if="listing.truncated" class="workspace-panel__truncated">
              {{ t('workspacePanel.truncated') }}
            </p>
          </template>
        </div>
      </template>

      <footer v-if="quota.quota > 0" class="workspace-panel__footer">
        <div class="workspace-panel__quota-text">
          {{ t('workspacePanel.quotaLabel', { used: formatFileSize(quota.used), quota: formatFileSize(quota.quota) }) }}
        </div>
        <div class="workspace-panel__quota-track" role="progressbar" :aria-valuenow="quotaPercent" aria-valuemin="0" aria-valuemax="100">
          <div class="workspace-panel__quota-fill" :style="{ width: `${quotaPercent}%` }" />
        </div>
      </footer>
    </template>
  </aside>
</template>

<script setup lang="ts">
import type { ArtifactLibraryItem } from '@nexus-web/core/api/artifacts'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import {
  deleteWorkspaceFile,
  downloadWorkspaceFile,
  listWorkspaceFiles,
  organizeFile,
  readWorkspaceFile,
  saveArtifactCopy,
  saveWorkspaceFile,
  uploadWorkspaceFile,
  workspaceErrorCode,
  workspaceOverview,
  workspaceUsage,
  type WorkspaceCategory,
  type WorkspaceEntry,
  type WorkspaceFile,
  type WorkspaceListing,
  type WorkspaceRef,
} from '@nexus-web/core/api/workspace-files'
import { formatFileSize, getFileIcon } from '@nexus-web/core/utils/files'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useConfirmDelete } from '@nexus-web/core/components/settings/useConfirmDelete'
import PanelResizeHandle from '@/components/PanelResizeHandle.vue'
import NexusArtifactPanel from '@/views/chat/components/NexusArtifactPanel.vue'
import {
  useWorkspacePanelStore,
  WORKSPACE_PANEL_MAX_WIDTH,
  WORKSPACE_PANEL_MIN_WIDTH,
  type WorkspaceSidebarTab,
} from '@/stores/workspacePanel'
import {
  workspaceBreadcrumbs,
  workspaceChild,
  workspaceImageType,
  workspaceParent,
  workspaceTextEditable,
} from '@/utils/workspacePath'
import WorkspaceCurrentSession from './WorkspaceCurrentSession.vue'
import WorkspaceSkillBrowser from './WorkspaceSkillBrowser.vue'

const TABS: readonly WorkspaceSidebarTab[] = ['files', 'recent', 'favorites', 'artifacts', 'skills']

const { t } = useI18n()
const authStore = useAuthStore()
const store = useWorkspacePanelStore()
const confirmDelete = useConfirmDelete()

const activeTab = ref<WorkspaceSidebarTab>('files')
const searchQuery = ref('')
const panelRefreshSeq = ref(0)
const focusArtifactId = ref<string | undefined>(undefined)
const focusedSkill = ref<{ name: string; draft?: boolean } | null>(null)
const expandedPreviewVisible = ref(false)

const picker = ref<HTMLInputElement>()
const dialog = ref(false)
const processing = ref(false)
const favorite = ref(false)
const changed = ref(false)
type Command = 'create' | 'mkdir' | 'rename' | 'copy' | 'move' | 'saveAs'
const command = ref<Command>('create')
const target = ref('')
const actionError = ref('')
const artifact = ref('')
const label = (key: string) => t('workspacePanel.' + key)

const currentPath = ref('/')
const listing = ref<WorkspaceListing | null>(null)
const loading = ref(false)
const error = ref('')
const selected = ref<WorkspaceEntry | null>(null)
const file = ref<WorkspaceFile | null>(null)
const fileLoading = ref(false)
const fileError = ref('')
const editing = ref(false)
const draft = ref('')
const saving = ref(false)
const saveError = ref('')
const downloading = ref(false)
const deleting = ref(false)
const previewUrl = ref('')

const overviewRows = ref<WorkspaceEntry[]>([])
const overviewMore = ref(false)
const overviewLoading = ref(false)
const overviewFailed = ref(false)
const savedByArtifact = ref(new Map<string, string>())
const quota = ref({ used: 0, quota: 0 })

let listRequest = 0
let fileRequest = 0
let overviewRequest = 0
let savedRequest = 0
let searchDebounce: ReturnType<typeof setTimeout> | undefined
let pollTimer: ReturnType<typeof setInterval> | undefined
let previewObjectUrl = ''

const isSearchActive = computed(() => activeTab.value !== 'skills' && activeTab.value !== 'artifacts' && Boolean(searchQuery.value.trim()))
const breadcrumbs = computed(() => workspaceBreadcrumbs(currentPath.value))
const contentLines = computed(() => file.value?.content ? file.value.content.split('\n').length : 0)
const canEdit = computed(() => Boolean(
  selected.value && file.value && !selected.value.readonly && !file.value.readonly
  && !file.value.binary && workspaceTextEditable(selected.value.name),
))
const quotaPercent = computed(() => (
  quota.value.quota > 0 ? Math.min(100, Math.round((quota.value.used / quota.value.quota) * 100)) : 0
))

function releasePreview() {
  if (previewObjectUrl) URL.revokeObjectURL(previewObjectUrl)
  previewObjectUrl = ''
  previewUrl.value = ''
}

function readonlyReason(reason: WorkspaceEntry['readonly_reason']): string {
  return reason ? t(`workspacePanel.readonly.${reason}`) : ''
}

function errorText(code: string): string {
  const key = `workspacePanel.errors.${code}`
  const text = t(key)
  return text === key ? t('workspacePanel.errors.unknown') : text
}

function formatDate(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString()
}

function usable(entry: WorkspaceEntry) {
  return !entry.readonly && entry.kind === 'file'
}

function switchTab(tab: WorkspaceSidebarTab) {
  if (editing.value) return
  closeDetail()
  activeTab.value = tab
  focusedSkill.value = null
  focusArtifactId.value = undefined
  if (tab === 'files' && !isSearchActive.value) {
    void loadDirectory(currentPath.value)
  } else if (tab === 'recent' || tab === 'favorites') {
    void loadOverview(0)
  } else if (tab === 'artifacts') {
    void refreshSavedMap()
  }
}

function moveTab(currentIndex: number, delta: number) {
  const next = (currentIndex + delta + TABS.length) % TABS.length
  switchTab(TABS[next])
}

function goRoot() {
  if (editing.value) return
  searchQuery.value = ''
  switchTab('files')
  void loadDirectory('/')
}

async function refreshUsage() {
  if (!authStore.effectiveTenantId || typeof workspaceUsage !== 'function') return
  try {
    quota.value = await workspaceUsage()
  } catch {
    // Usage is informational; never disrupt primary directory actions.
  }
}

async function refreshSavedMap() {
  if (!authStore.effectiveTenantId || typeof workspaceOverview !== 'function') return
  const seq = ++savedRequest
  try {
    const map = new Map<string, string>()
    let offset = 0
    for (let page = 0; page < 4; page++) {
      const res = await workspaceOverview('saved', '', offset)
      if (seq !== savedRequest) return
      for (const row of res.entries) {
        if (row.artifact_id) map.set(row.artifact_id, row.path)
      }
      if (!res.more) break
      offset += res.entries.length
    }
    savedByArtifact.value = map
  } catch {
    // Ignore transient failures on auxiliary saved badges.
  }
}

async function loadOverview(offset = 0) {
  if (!authStore.effectiveTenantId || typeof workspaceOverview !== 'function') return
  const category: WorkspaceCategory = isSearchActive.value
    ? 'search'
    : activeTab.value === 'favorites'
      ? 'favorites'
      : 'recent'
  const q = isSearchActive.value ? searchQuery.value.trim() : ''
  const seq = ++overviewRequest
  overviewLoading.value = true
  overviewFailed.value = false
  if (!offset) overviewRows.value = []
  try {
    const res = await workspaceOverview(category, q, offset)
    if (seq !== overviewRequest) return
    overviewRows.value = offset ? [...overviewRows.value, ...res.entries] : res.entries
    overviewMore.value = res.more
  } catch {
    if (seq === overviewRequest) overviewFailed.value = true
  } finally {
    if (seq === overviewRequest) overviewLoading.value = false
  }
}

function openOverviewEntry(entry: WorkspaceEntry) {
  currentPath.value = workspaceParent(entry.path) || '/'
  void openFile(entry)
}

async function openPathDirectly(path: string) {
  searchQuery.value = ''
  activeTab.value = 'files'
  const parent = workspaceParent(path) || '/'
  await loadDirectory(parent)
  const found = listing.value?.entries.find(item => item.path === path)
  if (found) void openFile(found)
}

function openSkillFromCurrent(payload: { name: string; draft: boolean }) {
  closeDetail()
  activeTab.value = 'skills'
  focusedSkill.value = { ...payload }
}

function locateReference(refItem: WorkspaceRef) {
  if (refItem.path) {
    void openPathDirectly(refItem.path)
  } else if (refItem.artifact_id) {
    focusArtifactId.value = refItem.artifact_id
    if (!store.artifacts.some(a => a.id === refItem.artifact_id)) {
      switchTab('artifacts')
      focusArtifactId.value = refItem.artifact_id
    }
  }
}

function attach(edit: boolean) {
  if (!selected.value) return
  store.attach({
    name: selected.value.name,
    path: selected.value.path,
    revision: file.value?.revision || selected.value.revision,
  })
  if (edit) store.requestPrefill(t('workspacePanel.editPrompt'))
}

async function copyPath() {
  if (!selected.value) return
  try {
    await navigator.clipboard.writeText('/workspace' + selected.value.path)
    MessagePlugin.success(label('copied'))
  } catch {
    MessagePlugin.error(label('errors.unknown'))
  }
}

async function toggleFavorite() {
  if (!selected.value || typeof organizeFile !== 'function') return
  const entry = selected.value
  try {
    const result = await organizeFile('favorite', entry.path, entry, !favorite.value)
    if (entry === selected.value) favorite.value = result.favorite
  } catch (failure) {
    MessagePlugin.error(errorText(workspaceErrorCode(failure)))
  }
}

function baseFolderPrefix(): string {
  return currentPath.value === '/' ? '/' : `${currentPath.value.replace(/\/$/, '')}/`
}

function promptAction(action: Command) {
  command.value = action
  target.value = action === 'create' || action === 'mkdir'
    ? baseFolderPrefix()
    : selected.value?.path || ''
  actionError.value = ''
  dialog.value = true
}

function saveCopy(item: ArtifactLibraryItem) {
  command.value = 'saveAs'
  target.value = `${baseFolderPrefix()}${item.file_name}`
  artifact.value = item.id
  actionError.value = ''
  dialog.value = true
}

async function submitAction() {
  if (processing.value) return
  const action = command.value
  const path = target.value.trim()
  if (!path.startsWith('/') || path.endsWith('/') || path === '/' || (action === 'rename' && workspaceParent(path) !== (workspaceParent(selected.value?.path || '') || currentPath.value))) {
    actionError.value = label('errors.workspace_path_invalid')
    return
  }
  processing.value = true
  try {
    if (action === 'saveAs') {
      await saveArtifactCopy(artifact.value, path)
      void refreshSavedMap()
    } else {
      await organizeFile(
        action === 'rename' ? 'move' : action,
        path,
        ['move', 'rename', 'copy'].includes(action) ? selected.value! : undefined,
      )
    }
    if (!dialog.value) return
    dialog.value = false
    MessagePlugin.success(label('saved'))
    void refreshUsage()
    searchQuery.value = ''
    activeTab.value = 'files'
    await loadDirectory(workspaceParent(path) || '/')
  } catch (failure) {
    actionError.value = errorText(workspaceErrorCode(failure) || 'unknown')
  } finally {
    processing.value = false
  }
}

async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const local = input.files?.[0]
  input.value = ''
  if (!local) return
  const scope = authStore.effectiveTenantId
  const user = authStore.user?.id
  const uploadDir = currentPath.value === '/' ? '/uploads' : currentPath.value
  try {
    const entry = await uploadWorkspaceFile(local, workspaceChild(uploadDir, local.name))
    if (scope !== authStore.effectiveTenantId || user !== authStore.user?.id) return
    void refreshUsage()
    searchQuery.value = ''
    activeTab.value = 'files'
    await loadDirectory(workspaceParent(entry.path) || '/')
    await openFile(entry)
    if (store.chat) store.attach(entry)
  } catch (failure) {
    MessagePlugin.error(errorText(workspaceErrorCode(failure) || 'unknown'))
  }
}

function entryIcon(entry: WorkspaceEntry): string {
  if (entry.directory) return 'folder'
  if (entry.readonly) return 'lock-on'
  return getFileIcon(entry.name)
}

async function loadDirectory(path: string, options: { silent?: boolean } = {}) {
  if (!authStore.effectiveTenantId) return
  const request = ++listRequest
  if (!options.silent) {
    loading.value = true
    error.value = ''
  }
  try {
    const result = await listWorkspaceFiles(path)
    if (request !== listRequest) return
    listing.value = result
    currentPath.value = result.path
    selected.value = null
    file.value = null
    editing.value = false
    saveError.value = ''
    releasePreview()
  } catch (failure) {
    if (request !== listRequest || options.silent) return
    if (['/projects', '/uploads', '/data'].includes(path) && ['sandbox_not_found', 'workspace_not_found'].includes(workspaceErrorCode(failure))) {
      currentPath.value = path
      listing.value = { path, parent: '/', readonly: false, readonly_reason: null, entries: [], truncated: false }
      return
    }
    error.value = workspaceErrorCode(failure) || 'unknown'
    listing.value = null
  } finally {
    if (request === listRequest && !options.silent) loading.value = false
  }
}

function refresh() {
  panelRefreshSeq.value++
  store.retry++
  void refreshUsage()
  void refreshSavedMap()
  if (editing.value) return
  if (selected.value) return reloadFile()
  if (activeTab.value === 'skills' || activeTab.value === 'artifacts') return
  if (isSearchActive.value || activeTab.value === 'recent' || activeTab.value === 'favorites') {
    return loadOverview(0)
  }
  return loadDirectory(currentPath.value)
}

async function openEntry(entry: WorkspaceEntry) {
  if (entry.directory) return loadDirectory(entry.path)
  return openFile(entry)
}

async function openFile(entry: WorkspaceEntry) {
  listRequest++
  loading.value = false
  changed.value = false
  favorite.value = false
  const request = ++fileRequest
  selected.value = entry
  file.value = null
  fileLoading.value = true
  fileError.value = ''
  editing.value = false
  saveError.value = ''
  releasePreview()
  try {
    const result = await readWorkspaceFile(entry.path)
    if (request !== fileRequest) return
    file.value = result
    if (entry.revision && entry.revision !== result.revision) changed.value = true
    if (usable(entry) && typeof organizeFile === 'function') {
      void organizeFile('visit', entry.path, { ...entry, revision: result.revision }).then(value => {
        if (request === fileRequest) favorite.value = value.favorite
      }).catch(() => {})
    }
    draft.value = result.content
    const imageType = workspaceImageType(entry.name)
    if (result.binary && imageType) {
      const blob = await downloadWorkspaceFile(entry.path)
      if (request !== fileRequest) return
      previewObjectUrl = URL.createObjectURL(new Blob([blob], { type: imageType }))
      previewUrl.value = previewObjectUrl
    }
  } catch (failure) {
    if (request === fileRequest) fileError.value = workspaceErrorCode(failure) || 'unknown'
  } finally {
    if (request === fileRequest) fileLoading.value = false
  }
}

async function reloadFile() {
  if (selected.value) await openFile(selected.value)
}

function closeDetail() {
  fileRequest++
  selected.value = null
  file.value = null
  editing.value = false
  expandedPreviewVisible.value = false
  saveError.value = ''
  releasePreview()
}

function startEdit() {
  if (!file.value || !canEdit.value) return
  draft.value = file.value.content
  saveError.value = ''
  editing.value = true
}

function cancelEdit() {
  if (!file.value) return
  draft.value = file.value.content
  editing.value = false
  saveError.value = ''
}

async function save() {
  if (!file.value || !selected.value || saving.value) return
  saving.value = true
  saveError.value = ''
  try {
    const result = await saveWorkspaceFile(selected.value.path, draft.value, file.value.revision)
    file.value = { ...file.value, content: draft.value, revision: result.revision }
    selected.value = { ...selected.value, revision: result.revision }
    changed.value = false
    editing.value = false
    void refreshUsage()
    MessagePlugin.success(t('workspacePanel.saved'))
  } catch (failure) {
    const code = workspaceErrorCode(failure)
    saveError.value = code || 'save_failed'
  } finally {
    saving.value = false
  }
}

async function download(entry: WorkspaceEntry) {
  if (downloading.value) return
  downloading.value = true
  try {
    const blob = await downloadWorkspaceFile(entry.path)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement?.('a')
    if (!anchor) return
    anchor.href = url
    anchor.download = entry.name
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (failure) {
    MessagePlugin.error(errorText(workspaceErrorCode(failure) || 'unknown'))
  } finally {
    downloading.value = false
  }
}

async function remove(entry: WorkspaceEntry) {
  confirmDelete({
    title: t('workspacePanel.deleteTitle'),
    body: t('workspacePanel.deleteConfirm', { name: entry.name }),
    onConfirm: async () => {
      deleting.value = true
      try {
        await deleteWorkspaceFile(entry.path)
        MessagePlugin.success(t('workspacePanel.deleted'))
        if (selected.value?.path === entry.path) closeDetail()
        void refreshUsage()
        void refreshSavedMap()
        const parentDir = entry.path.replace(/\/[^/]+$/, '') || '/'
        await loadDirectory(parentDir, { silent: true })
      } catch (failure) {
        MessagePlugin.error(errorText(workspaceErrorCode(failure) || 'delete_failed'))
      } finally {
        deleting.value = false
      }
    },
  })
}

let resizeStartWidth = 0
function startResize() {
  resizeStartWidth = store.displayWidth
  store.resizing = true
}

function resizePanel(delta: number) {
  store.resize(resizeStartWidth - delta)
}

function refreshVisible() {
  if (store.collapsed) return
  panelRefreshSeq.value++
  void refreshUsage()
  void refreshSavedMap()
  if (selected.value) {
    const entry = selected.value
    void listWorkspaceFiles(workspaceParent(entry.path) || '/').then(result => {
      if (selected.value !== entry) return
      const latest = result.entries.find(x => x.path === entry.path)
      if (latest || !result.truncated) {
        changed.value = latest?.revision !== (file.value?.revision || entry.revision)
      }
    }).catch(() => {})
    return
  }
  if (activeTab.value === 'files' && !isSearchActive.value) {
    void loadDirectory(currentPath.value, { silent: true })
  } else if (isSearchActive.value || activeTab.value === 'recent' || activeTab.value === 'favorites') {
    void loadOverview(0)
  }
}

function onVisibility() {
  if (document.visibilityState === 'visible') refreshVisible()
}

function onViewportResize() {
  if (window.innerWidth < 1100 && !store.collapsed) store.collapse()
}

watch(searchQuery, () => {
  if (searchDebounce) clearTimeout(searchDebounce)
  if (activeTab.value === 'skills' || activeTab.value === 'artifacts') return
  if (!searchQuery.value.trim()) {
    overviewRequest++
    if (activeTab.value === 'files') void loadDirectory(currentPath.value, { silent: true })
    else void loadOverview(0)
    return
  }
  searchDebounce = setTimeout(() => { void loadOverview(0) }, 220)
})

watch(() => store.collapsed, collapsed => {
  if (!collapsed) refreshVisible()
})

watch([() => authStore.effectiveTenantId, () => authStore.user?.id], () => {
  dialog.value = false
  closeDetail()
  listing.value = null
  currentPath.value = '/'
  searchQuery.value = ''
  activeTab.value = 'files'
  savedByArtifact.value = new Map()
  quota.value = { used: 0, quota: 0 }
  if (!store.collapsed) {
    void loadDirectory('/')
    void refreshUsage()
    void refreshSavedMap()
  }
}, { flush: 'sync' })

watch(() => store.changed, refreshVisible)

watch(() => store.navigation, async nav => {
  if (!nav) return
  if (editing.value) {
    MessagePlugin.warning(label('changed'))
    return
  }
  closeDetail()
  if (nav.view === 'skills' && nav.skillName) {
    activeTab.value = 'skills'
    focusedSkill.value = { name: nav.skillName, draft: nav.draft }
    return
  }
  if (!nav.target?.path) {
    focusArtifactId.value = nav.target?.artifact_id
    if (nav.target?.artifact_id && !store.artifacts.some(a => a.id === nav.target?.artifact_id)) {
      activeTab.value = 'artifacts'
    }
    return
  }
  const path = nav.target.path
  searchQuery.value = ''
  activeTab.value = 'files'
  await loadDirectory(workspaceParent(path) || '/')
  if (nav !== store.navigation) return
  const entry = listing.value?.entries.find(x => x.path === path)
  if (!entry) MessagePlugin.warning(label('errors.workspace_not_found'))
  else void openFile(entry)
})

onMounted(() => {
  if (!store.collapsed) {
    void loadDirectory(currentPath.value)
    void refreshUsage()
    void refreshSavedMap()
  }
  document.addEventListener?.('visibilitychange', onVisibility)
  window.addEventListener('focus', refreshVisible)
  window.addEventListener('resize', onViewportResize)
  pollTimer = setInterval(() => {
    if (document.visibilityState === 'visible') refreshVisible()
  }, 10000)
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
  if (searchDebounce) clearTimeout(searchDebounce)
  document.removeEventListener?.('visibilitychange', onVisibility)
  window.removeEventListener('focus', refreshVisible)
  window.removeEventListener('resize', onViewportResize)
  releasePreview()
})
</script>

<style scoped lang="less">
.workspace-panel {
  position: relative;
  flex-shrink: 0;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--td-bg-color-sidebar);
  border-left: 1px solid var(--td-component-stroke);
  box-shadow: -1px 0 0 rgba(0, 0, 0, 0.02);
  box-sizing: border-box;
  overflow: hidden;
  transition: width 0.25s ease;

  &--resizing {
    transition: none;
    user-select: none;

    .workspace-panel__body,
    .workspace-panel__detail {
      pointer-events: none;
    }
  }

  &--collapsed {
    width: 48px;
  }
}

.workspace-panel__rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 10px 0;
}

.workspace-panel__rail-button {
  width: 32px;
  height: 32px;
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

.workspace-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  height: 48px;
  flex-shrink: 0;
  padding: 0 8px 0 12px;
  border-bottom: 1px solid var(--td-component-stroke);
}

.workspace-panel__title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-md);
  font-weight: 600;
}

.workspace-panel__actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.workspace-panel__icon-button {
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-secondary);
  cursor: pointer;

  &:hover:not(:disabled) {
    color: var(--td-text-color-primary);
    background: var(--td-bg-color-container-hover);
  }

  &:disabled {
    cursor: default;
    opacity: 0.5;
  }
}

.workspace-panel__search {
  flex-shrink: 0;
  padding: 8px 10px;
  border-bottom: 1px solid var(--td-component-stroke);
}

.workspace-panel__tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 6px 8px;
  border-bottom: 1px solid var(--td-component-stroke);
  flex-shrink: 0;
  overflow-x: auto;
}

.workspace-panel__tab {
  flex: 1;
  min-width: 0;
  padding: 4px 6px;
  border: 0;
  border-radius: var(--app-radius-sm);
  background: transparent;
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-xs);
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  text-align: center;

  &:hover {
    color: var(--td-text-color-primary);
    background: var(--td-bg-color-container-hover);
  }

  &.is-active {
    color: var(--td-brand-color);
    background: var(--td-brand-color-light);
    font-weight: 600;
  }
}

.workspace-panel__crumbs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--td-component-stroke);
  flex-shrink: 0;
}

.workspace-panel__crumb {
  border: 0;
  background: transparent;
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-sm);
  cursor: pointer;
  padding: 2px 5px;
  border-radius: var(--app-radius-sm);
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;

  &:hover,
  &.is-current {
    color: var(--td-text-color-primary);
    background: var(--td-bg-color-container-hover);
  }
}

.workspace-panel__crumb-separator {
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-sm);
}

.workspace-panel__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 4px;
}

.workspace-panel__row-wrap {
  display: flex;
  align-items: center;
  border-radius: var(--app-radius-sm);

  &:hover,
  &:focus-within {
    background: var(--td-bg-color-container-hover);

    .workspace-panel__row-actions {
      opacity: 1;
    }
  }
}

.workspace-panel__row {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  border: 0;
  background: transparent;
  padding: 7px 8px;
  border-radius: var(--app-radius-sm);
  text-align: left;
  cursor: pointer;
  color: var(--td-text-color-primary);

  &.is-readonly {
    .workspace-panel__row-name {
      color: var(--td-text-color-secondary);
    }
  }
}

.workspace-panel__row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding-right: 6px;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.workspace-panel__mini-btn {
  width: 24px;
  height: 24px;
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
    background: var(--td-bg-color-secondarycontainer);
  }

  &--danger:hover {
    color: var(--td-error-color);
  }
}

.workspace-panel__row-icon {
  display: inline-flex;
  padding-top: 2px;
  color: var(--td-text-color-secondary);
}

.workspace-panel__row-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.workspace-panel__row-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--app-text-md);
}

.workspace-panel__row-meta {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-xs);
  overflow: hidden;
  text-overflow: ellipsis;
}

.workspace-panel__lock {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.workspace-panel__more {
  display: flex;
  justify-content: center;
  padding: 6px;
}

.workspace-panel__truncated {
  padding: 8px;
  margin: 0;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-xs);
}

.workspace-panel__artifacts {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

.workspace-panel__artifacts-body {
  padding: 8px;
}

.workspace-panel__caption {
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

.workspace-panel__saved-tag {
  cursor: pointer;
}

.workspace-panel__state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 40px 16px;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-md);
  text-align: center;

  &--error {
    color: var(--td-error-color);
  }
}

.workspace-panel__detail {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 8px;
  gap: 8px;
  overflow-y: auto;
}

.workspace-panel__detail-head {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.workspace-panel__detail-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--app-text-md);
  font-weight: 600;
}

.workspace-panel__detail-actions,
.workspace-panel__detail-subactions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.workspace-panel__dialog-hint {
  margin: 8px 0 0;
  font-size: var(--app-text-xs);
  color: var(--td-text-color-placeholder);
}

.workspace-panel__notice {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 8px;
  border-radius: var(--app-radius-sm);
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-xs);

  &--error {
    color: var(--td-error-color);
    background: var(--td-error-color-1);
  }
}

.workspace-panel__file-meta {
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-xs);
}

.workspace-panel__preview-text {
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

.workspace-panel__editor {
  flex: 1;
  min-height: 220px;
  width: 100%;
  box-sizing: border-box;
  resize: vertical;
  padding: 10px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-sm);
  background: var(--td-bg-color-container);
  color: var(--td-text-color-primary);
  font-family: var(--app-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
  font-size: var(--app-text-sm);
  line-height: 1.5;

  &:focus {
    outline: 2px solid var(--td-brand-color);
    outline-offset: -1px;
  }
}

.workspace-panel__editor-actions {
  display: flex;
  gap: 6px;
}

.workspace-panel__preview {
  display: flex;
  justify-content: center;
  padding: 8px;
  background: var(--td-bg-color-container);
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-sm);

  img {
    max-width: 100%;
    max-height: 360px;
    object-fit: contain;
  }
}

.workspace-panel__footer {
  flex-shrink: 0;
  padding: 8px 12px;
  border-top: 1px solid var(--td-component-stroke);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.workspace-panel__quota-text {
  font-size: var(--app-text-xs);
  color: var(--td-text-color-placeholder);
}

.workspace-panel__quota-track {
  height: 4px;
  border-radius: 999px;
  background: var(--td-bg-color-secondarycontainer);
  overflow: hidden;
}

.workspace-panel__quota-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--td-brand-color);
  transition: width 0.2s ease;
}

@media (max-width: 1100px) {
  .workspace-panel:not(.workspace-panel--collapsed) {
    position: fixed;
    inset: 0 0 0 auto;
    z-index: 500;
    width: min(380px, 100vw) !important;
    box-shadow: var(--td-shadow-3);
  }
}

.ws-title {
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
  padding: 0;
}
</style>
