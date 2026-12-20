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
        <button type="button" class="workspace-panel__rail-button" :aria-label="t('workspacePanel.expand')"
          @click="store.expand()">
          <t-icon name="chevron-left" size="18px" />
        </button>
      </t-tooltip>
      <t-tooltip :content="t('workspacePanel.title')" placement="left">
        <button type="button" class="workspace-panel__rail-button" :aria-label="t('workspacePanel.title')"
          @click="store.expand()">
          <t-icon name="folder" size="20px" />
        </button>
      </t-tooltip>
    </div>

    <template v-else>
      <header class="workspace-panel__header">
        <div class="workspace-panel__title">
          <t-icon name="folder" size="18px" />
          <span>{{ t('workspacePanel.title') }}</span>
          <t-tag v-if="listing?.readonly" size="small" variant="light" theme="default">
            {{ t('workspacePanel.readonlyTag') }}
          </t-tag>
        </div>
        <div class="workspace-panel__actions">
          <t-tooltip :content="t('workspacePanel.refresh')" placement="bottom">
            <button type="button" class="workspace-panel__icon-button" :aria-label="t('workspacePanel.refresh')"
              :disabled="loading" @click="refresh()">
              <t-icon name="refresh" size="16px" />
            </button>
          </t-tooltip>
          <t-tooltip :content="t('workspacePanel.collapse')" placement="bottom">
            <button type="button" class="workspace-panel__icon-button" :aria-label="t('workspacePanel.collapse')"
              @click="store.collapse()">
              <t-icon name="chevron-right" size="16px" />
            </button>
          </t-tooltip>
        </div>
      </header>

      <nav class="workspace-panel__crumbs" :aria-label="t('workspacePanel.pathLabel')">
        <button type="button" class="workspace-panel__crumb" :class="{ 'is-current': currentPath === '/' }"
          @click="loadDirectory('/')">{{ t('workspacePanel.root') }}</button>
        <template v-for="crumb in breadcrumbs" :key="crumb.path">
          <span class="workspace-panel__crumb-separator" aria-hidden="true">/</span>
          <button type="button" class="workspace-panel__crumb" :class="{ 'is-current': crumb.path === currentPath }"
            @click="loadDirectory(crumb.path)">{{ crumb.name }}</button>
        </template>
      </nav>

      <template v-if="!selected">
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
            <button
              v-for="entry in listing.entries"
              :key="entry.path"
              type="button"
              class="workspace-panel__row"
              role="listitem"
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
            <p v-if="listing.truncated" class="workspace-panel__truncated">
              {{ t('workspacePanel.truncated') }}
            </p>
          </template>
        </div>
      </template>

      <template v-else>
        <div class="workspace-panel__detail">
          <div class="workspace-panel__detail-head">
            <button type="button" class="workspace-panel__icon-button" :aria-label="t('workspacePanel.back')"
              @click="closeDetail()">
              <t-icon name="chevron-left" size="16px" />
            </button>
            <span class="workspace-panel__detail-name" :title="selected.name">{{ selected.name }}</span>
          </div>

          <div class="workspace-panel__detail-actions">
            <t-button size="small" variant="outline" :loading="downloading" @click="download(selected)">
              <template #icon><t-icon name="download" /></template>
              {{ t('workspacePanel.download') }}
            </t-button>
            <t-button v-if="canEdit" size="small" variant="outline" :disabled="editing"
              @click="startEdit()">
              <template #icon><t-icon name="edit" /></template>
              {{ t('workspacePanel.edit') }}
            </t-button>
            <t-button v-if="!selected.readonly" size="small" theme="danger" variant="outline"
              :loading="deleting" @click="remove(selected)">
              <template #icon><t-icon name="delete" /></template>
              {{ t('workspacePanel.delete') }}
            </t-button>
          </div>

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
              <textarea v-model="draft" class="workspace-panel__editor" spellcheck="false"
                :aria-label="t('workspacePanel.editorLabel', { name: selected.name })" />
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
              <t-button v-if="!previewUrl" size="small" variant="outline" :loading="downloading"
                @click="download(selected)">
                <template #icon><t-icon name="download" /></template>
                {{ t('workspacePanel.download') }}
              </t-button>
            </template>

            <template v-else>
              <div class="workspace-panel__file-meta">
                {{ formatFileSize(file.size) }} · {{ t('workspacePanel.lines', { count: file.total_lines }) }}
              </div>
              <div v-if="file.next_line" class="workspace-panel__file-meta">
                {{ t('workspacePanel.previewLimited', { shown: contentLines, total: file.total_lines }) }}
              </div>
              <pre class="workspace-panel__preview-text">{{ file.content }}</pre>
            </template>
          </template>
        </div>
      </template>
    </template>
  </aside>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import {
  deleteWorkspaceFile,
  downloadWorkspaceFile,
  listWorkspaceFiles,
  readWorkspaceFile,
  saveWorkspaceFile,
  workspaceErrorCode,
  type WorkspaceEntry,
  type WorkspaceFile,
  type WorkspaceListing,
} from '@nexus-web/core/api/workspace-files'
import { formatFileSize } from '@nexus-web/core/utils/files'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useConfirmDelete } from '@nexus-web/core/components/settings/useConfirmDelete'
import PanelResizeHandle from '@/components/PanelResizeHandle.vue'
import {
  useWorkspacePanelStore,
  WORKSPACE_PANEL_MAX_WIDTH,
  WORKSPACE_PANEL_MIN_WIDTH,
} from '@/stores/workspacePanel'
import {
  workspaceBreadcrumbs,
  workspaceChild,
  workspaceImageType,
  workspaceParent,
  workspaceTextEditable,
} from '@/utils/workspacePath'

const { t } = useI18n()
const authStore = useAuthStore()
const store = useWorkspacePanelStore()
const confirmDelete = useConfirmDelete()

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

let listRequest = 0
let fileRequest = 0
let pollTimer: ReturnType<typeof setInterval> | undefined
let previewObjectUrl = ''

const breadcrumbs = computed(() => workspaceBreadcrumbs(currentPath.value))
const contentLines = computed(() => file.value?.content ? file.value.content.split('\n').length : 0)
const canEdit = computed(() => Boolean(
  selected.value && file.value && !selected.value.readonly && !file.value.readonly
  && !file.value.binary && workspaceTextEditable(selected.value.name),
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

function entryIcon(entry: WorkspaceEntry): string {
  if (entry.directory) return 'folder'
  if (entry.readonly) return 'lock-on'
  return 'file'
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
    error.value = workspaceErrorCode(failure) || 'unknown'
    listing.value = null
  } finally {
    if (request === listRequest && !options.silent) loading.value = false
  }
}

function refresh() {
  if (editing.value) return
  if (selected.value) return reloadFile()
  return loadDirectory(currentPath.value)
}

async function openEntry(entry: WorkspaceEntry) {
  if (entry.directory) return loadDirectory(entry.path)
  return openFile(entry)
}

async function openFile(entry: WorkspaceEntry) {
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
    editing.value = false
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
        closeDetail()
        await loadDirectory(entry.path.replace(/\/[^/]+$/, '') || '/', { silent: true })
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
  if (selected.value) return
  void loadDirectory(currentPath.value, { silent: true })
}

function onVisibility() {
  if (document.visibilityState === 'visible') refreshVisible()
}

function onViewportResize() {
  // Narrow windows fold the panel once; the user may reopen it manually.
  if (window.innerWidth < 1100 && !store.collapsed) store.collapse()
}

watch(() => store.collapsed, collapsed => {
  if (!collapsed) void loadDirectory(currentPath.value, { silent: Boolean(listing.value) })
})

watch(() => authStore.effectiveTenantId, tenantId => {
  if (!tenantId) return
  closeDetail()
  void loadDirectory('/')
})

onMounted(() => {
  if (!store.collapsed) void loadDirectory(currentPath.value)
  document.addEventListener?.('visibilitychange', onVisibility)
  window.addEventListener('focus', refreshVisible)
  window.addEventListener('resize', onViewportResize)
  pollTimer = setInterval(() => {
    if (document.visibilityState !== 'visible' || store.collapsed || editing.value || selected.value) return
    void loadDirectory(currentPath.value, { silent: true })
  }, 10000)
})

onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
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

  span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.workspace-panel__actions {
  display: inline-flex;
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
  padding: 2px 4px;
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

.workspace-panel__row {
  width: 100%;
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

  &:hover {
    background: var(--td-bg-color-container-hover);
  }

  &.is-readonly {
    .workspace-panel__row-name {
      color: var(--td-text-color-secondary);
    }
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
}

.workspace-panel__lock {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.workspace-panel__truncated {
  padding: 8px;
  margin: 0;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-xs);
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

.workspace-panel__detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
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

@media (max-width: 1100px) {
  .workspace-panel:not(.workspace-panel--collapsed) {
    width: min(var(--workspace-panel-width, 340px), 60vw) !important;
  }
}
</style>
