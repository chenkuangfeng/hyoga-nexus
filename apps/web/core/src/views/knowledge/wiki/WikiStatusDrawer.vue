<script setup lang="ts">
/** Wiki execution status and recent synthesis/retraction jobs for one knowledge base. */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { listWikiTasks, type WikiStats, type WikiTask } from '@nexus-web/core/api/wiki/index'

const props = defineProps<{ visible: boolean; knowledgeBaseId: string; stats: WikiStats | null }>()
const emit = defineEmits<{ 'update:visible': [value: boolean]; refresh: [] }>()
const { t } = useI18n()

const drawerVisible = computed({
  get: () => props.visible,
  set: value => emit('update:visible', value),
})
const tasks = ref<WikiTask[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
let request = 0

const stateLabel = (task: WikiTask) => {
  if (task.state === 'pending' && task.attempts > 0 && task.last_error) {
    return t('knowledgeEditor.wikiBrowser.statusDrawer.stateRetrying')
  }
  return t(`knowledgeEditor.wikiBrowser.statusDrawer.state.${task.state}`)
}

const stateTheme = (task: WikiTask) => ({
  pending: task.attempts > 0 && task.last_error ? 'warning' : 'primary',
  done: 'success',
  failed: 'danger',
  cancelled: 'default',
}[task.state] || 'default')

const actionLabel = (task: WikiTask) => t(
  `knowledgeEditor.wikiBrowser.statusDrawer.action.${task.action}`)

const cards = computed(() => [
  { key: 'pending', label: t('knowledgeEditor.wikiBrowser.statusDrawer.pendingTasks'), value: props.stats?.pending_tasks || 0 },
  { key: 'failed', label: t('knowledgeEditor.wikiBrowser.statusDrawer.failedTasks'), value: props.stats?.failed_tasks || 0 },
  { key: 'index', label: t('knowledgeEditor.wikiBrowser.statusDrawer.pendingIndexPages'), value: props.stats?.pending_index_pages || 0 },
  { key: 'indexFailed', label: t('knowledgeEditor.wikiBrowser.statusDrawer.failedIndexPages'), value: props.stats?.failed_index_pages || 0 },
  { key: 'issues', label: t('knowledgeEditor.wikiBrowser.statusDrawer.pendingIssues'), value: props.stats?.pending_issues || 0 },
])

const columns = computed(() => [
  { colKey: 'document_name', title: t('knowledgeEditor.wikiBrowser.statusDrawer.document'), ellipsis: true },
  { colKey: 'action', title: t('knowledgeEditor.wikiBrowser.statusDrawer.actionLabel'), width: 90 },
  { colKey: 'state', title: t('knowledgeEditor.wikiBrowser.statusDrawer.stateLabel'), width: 100 },
  { colKey: 'attempts', title: t('knowledgeEditor.wikiBrowser.statusDrawer.attempts'), width: 70 },
  { colKey: 'updated_at', title: t('knowledgeEditor.wikiBrowser.statusDrawer.updatedAt'), width: 170 },
  { colKey: 'last_error', title: t('knowledgeEditor.wikiBrowser.statusDrawer.error'), ellipsis: true },
])

function formatDate(value: string) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

async function loadTasks() {
  if (!props.knowledgeBaseId) return
  const current = ++request
  const kbId = props.knowledgeBaseId
  loading.value = true
  error.value = ''
  try {
    const result = await listWikiTasks(kbId, { limit: 100 })
    if (current !== request || kbId !== props.knowledgeBaseId) return
    tasks.value = result.items || []
    total.value = result.total || 0
  } catch {
    if (current === request) error.value = t('knowledgeEditor.wikiBrowser.statusDrawer.loadFailed')
  } finally {
    if (current === request) loading.value = false
  }
}

function refresh() {
  emit('refresh')
  void loadTasks()
}

watch(() => [props.visible, props.knowledgeBaseId] as const, ([visible, kbId], _, cleanup) => {
  if (!visible || !kbId) {
    request++
    return
  }
  void loadTasks()
  cleanup(() => { request++ })
}, { immediate: true })
</script>

<template>
  <t-drawer v-model:visible="drawerVisible" size="720px" :header="t('knowledgeEditor.wikiBrowser.statusDrawer.title')"
    :footer="false">
    <section class="wiki-status-drawer" aria-label="Wiki 状态与任务">
      <div class="wiki-status-heading">
        <div>
          <div class="wiki-status-title">{{ t('knowledgeEditor.wikiBrowser.statusDrawer.execution') }}</div>
          <p class="wiki-status-hint">{{ stats?.is_active
            ? t('knowledgeEditor.wikiBrowser.statusDrawer.activeHint')
            : t('knowledgeEditor.wikiBrowser.statusDrawer.idleHint') }}</p>
        </div>
        <t-button size="small" variant="outline" :loading="loading" @click="refresh">
          {{ t('knowledgeEditor.wikiBrowser.statusDrawer.refresh') }}
        </t-button>
      </div>

      <div class="wiki-status-cards">
        <article v-for="card in cards" :key="card.key" class="wiki-status-card">
          <span>{{ card.label }}</span>
          <strong>{{ card.value }}</strong>
        </article>
      </div>

      <t-alert v-if="error" theme="error" :message="error" />

      <section class="wiki-task-section">
        <header>
          <strong>{{ t('knowledgeEditor.wikiBrowser.statusDrawer.recentTasks') }}</strong>
          <span>{{ total }}</span>
        </header>
        <t-table row-key="id" :data="tasks" :columns="columns" :loading="loading" size="small"
          :empty="t('knowledgeEditor.wikiBrowser.statusDrawer.noTasks')">
          <template #document_name="{ row }">
            <span :title="row.document_name">{{ row.document_name || t('knowledgeEditor.wikiBrowser.statusDrawer.deletedDocument') }}</span>
          </template>
          <template #action="{ row }">{{ actionLabel(row) }}</template>
          <template #state="{ row }">
            <t-tag size="small" :theme="stateTheme(row)" variant="light-outline">{{ stateLabel(row) }}</t-tag>
          </template>
          <template #updated_at="{ row }">{{ formatDate(row.updated_at) }}</template>
          <template #last_error="{ row }">
            <span :class="{ 'task-error': row.last_error }" :title="row.last_error || ''">{{ row.last_error || '-' }}</span>
          </template>
        </t-table>
      </section>

      <section v-if="stats?.recent_index_failures?.length" class="wiki-task-section">
        <header>
          <strong>{{ t('knowledgeEditor.wikiBrowser.statusDrawer.indexFailures') }}</strong>
          <span>{{ stats.failed_index_pages }}</span>
        </header>
        <ul class="wiki-index-failures">
          <li v-for="item in stats.recent_index_failures" :key="item.id">
            <div>
              <strong>{{ item.title }}</strong>
              <span>{{ item.slug }} · {{ formatDate(item.updated_at) }}</span>
            </div>
            <p>{{ item.index_error || '-' }}</p>
          </li>
        </ul>
      </section>
    </section>
  </t-drawer>
</template>

<style scoped>
.wiki-status-drawer { display: flex; flex-direction: column; gap: 18px; }
.wiki-status-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.wiki-status-title { font-size: var(--app-text-lg); font-weight: 600; }
.wiki-status-hint { color: var(--td-text-color-secondary); margin: 4px 0 0; }
.wiki-status-cards { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.wiki-status-card { background: var(--td-bg-color-container-hover); border-radius: var(--td-radius-medium); display: flex; flex-direction: column; gap: 6px; padding: 12px; }
.wiki-status-card span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.wiki-status-card strong { font-size: 24px; font-variant-numeric: tabular-nums; }
.wiki-task-section { display: flex; flex-direction: column; gap: 8px; }
.wiki-task-section > header { align-items: center; display: flex; justify-content: space-between; }
.wiki-task-section > header span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.task-error { color: var(--td-error-color); }
.wiki-index-failures { display: flex; flex-direction: column; gap: 8px; list-style: none; margin: 0; padding: 0; }
.wiki-index-failures li { border: 1px solid var(--td-component-stroke); border-radius: var(--td-radius-medium); padding: 10px 12px; }
.wiki-index-failures li > div { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; }
.wiki-index-failures span, .wiki-index-failures p { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.wiki-index-failures p { margin: 6px 0 0; }
@media (max-width: 760px) {
  .wiki-status-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
