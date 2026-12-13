<script setup lang="ts">
/** GraphRAG browser: entities, relations, source segments, communities and build diagnostics. */
import { computed, ref, watch } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import {
  fetchGraphBrowse,
  fetchGraphOverview,
  fetchGraphStatus,
  rebuildGraph,
  type GraphBrowseItem,
  type GraphBrowseResource,
  type GraphBuildView,
  type GraphOverview,
  type GraphStatus,
} from '@nexus-web/core/api/nexus-knowledge'

const props = defineProps<{ tenantId: string; kbId: string; canRebuild?: boolean }>()
type GraphTab = GraphBrowseResource | 'build'
interface GraphProgressEvent {
  at: string
  stage: string
  message: string
  done?: number
  total?: number
  model_calls?: number
  entity_count?: number
  relation_count?: number
  community_count?: number
}

const activeTab = ref<GraphTab>('entities')
const query = ref('')
const loading = ref(false)
const statusLoading = ref(false)
const rebuilding = ref(false)
const error = ref('')
const overviewLoading = ref(false)
const overviewError = ref('')
const status = ref<GraphStatus | null>(null)
const overview = ref<GraphOverview | null>(null)
const items = ref<GraphBrowseItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const detail = ref<GraphBrowseItem | null>(null)
const detailVisible = ref(false)
const selectedTaskId = ref('')
const taskDetailVisible = ref(false)
let statusRequest = 0
let browseRequest = 0
let overviewRequest = 0

const tabs: Array<{ key: GraphTab; label: string }> = [
  { key: 'entities', label: '实体' },
  { key: 'relations', label: '关系' },
  { key: 'segments', label: '分段' },
  { key: 'communities', label: '社区' },
  { key: 'build', label: '状态' },
]
const states: Record<string, string> = {
  pending: '排队中', running: '构建中', ready: '已就绪', failed: '失败', cancelled: '已取消', superseded: '已替代',
}
const stages: Record<string, string> = {
  '': '等待开始', recovering: '恢复中', extract: '抽取实体与关系', merge: '合并实体', communities: '发现社区',
  reports: '生成社区报告', write: '写入图谱', index: '建立索引', done: '已完成', failed: '构建失败',
  cancelled: '构建已取消',
}
const resourceLabels: Record<GraphBrowseResource, string> = {
  entities: '实体', relations: '关系', segments: '分段', communities: '社区',
}

const building = computed(() => ['pending', 'running'].includes(status.value?.latest?.state || ''))
const catchingUp = computed(() => !building.value && !status.value?.latest
  && (status.value?.unindexed_documents || 0) > 0)
const ready = computed(() => status.value?.ready || null)
const currentBuild = computed(() => status.value?.latest || status.value?.ready || null)
const history = computed(() => status.value?.history || [])
const activeTasks = computed(() => history.value.filter(item => ['pending', 'running'].includes(item.state)))
const failedTasks = computed(() => history.value.filter(item => item.state === 'failed'))
const selectedTask = computed(() => history.value.find(item => item.id === selectedTaskId.value) || null)
const selectedTaskEvents = computed(() => buildEvents(selectedTask.value))
const statusCards = computed(() => [
  { key: 'active', label: '进行中任务', value: activeTasks.value.length },
  { key: 'failed', label: '失败任务', value: failedTasks.value.length },
  { key: 'entities', label: '可用实体', value: ready.value?.entity_count || 0 },
  { key: 'relations', label: '可用关系', value: ready.value?.relation_count || 0 },
  { key: 'communities', label: '可用社区', value: ready.value?.community_count || 0 },
  { key: 'unindexed', label: '未进入图谱文档', value: status.value?.unindexed_documents || 0 },
])
const isDataTab = computed(() => activeTab.value !== 'build')
const activeResourceLabel = computed(() => activeTab.value === 'build' ? '' : resourceLabels[activeTab.value])
const detailTitle = computed(() => {
  if (!detail.value) return ''
  if (activeTab.value === 'entities') return detail.value.name || '实体详情'
  if (activeTab.value === 'relations') return `${detail.value.source || ''} → ${detail.value.target || ''}`
  if (activeTab.value === 'segments') return detail.value.document_name || '分段详情'
  return detail.value.title || '社区详情'
})
const taskStatusHint = computed(() => {
  if (activeTasks.value.length) return `正在执行 ${activeTasks.value.length} 个构建任务，进展会随状态轮询自动更新。`
  if (failedTasks.value.length) return `最近有 ${failedTasks.value.length} 个构建任务失败，可打开任务详情查看原因。`
  return '当前没有运行中的图谱构建任务。'
})
const columns = computed(() => {
  if (activeTab.value === 'entities') return [
    { colKey: 'name', title: '实体', width: 180, ellipsis: true },
    { colKey: 'type', title: '类型', width: 110 },
    { colKey: 'degree', title: '连接数', width: 90 },
    { colKey: 'source_count', title: '来源分段', width: 100 },
    { colKey: 'description', title: '描述', ellipsis: true },
  ]
  if (activeTab.value === 'relations') return [
    { colKey: 'source', title: '源实体', width: 150, ellipsis: true },
    { colKey: 'target', title: '目标实体', width: 150, ellipsis: true },
    { colKey: 'weight', title: '权重', width: 80 },
    { colKey: 'source_count', title: '来源分段', width: 100 },
    { colKey: 'description', title: '关系描述', ellipsis: true },
  ]
  if (activeTab.value === 'segments') return [
    { colKey: 'document_name', title: '文档', width: 170, ellipsis: true },
    { colKey: 'ordinal', title: '序号', width: 80 },
    { colKey: 'section', title: '章节', width: 130, ellipsis: true },
    { colKey: 'content', title: '内容', ellipsis: true },
  ]
  return [
    { colKey: 'title', title: '社区', width: 220, ellipsis: true },
    { colKey: 'level', title: '层级', width: 80 },
    { colKey: 'size', title: '实体数', width: 90 },
    { colKey: 'summary', title: '摘要', ellipsis: true },
  ]
})
const statusColumns = [
  { colKey: 'state', title: '状态', width: 96 },
  { colKey: 'stage', title: '阶段', width: 118 },
  { colKey: 'attempts', title: '尝试', width: 64 },
  { colKey: 'created_at', title: '创建时间', width: 168 },
  { colKey: 'updated_at', title: '更新时间', width: 168 },
  { colKey: 'error', title: '错误', ellipsis: true },
  { colKey: 'operation', title: '', width: 72 },
]

function stateLabel(build: GraphBuildView | null) {
  return build ? states[build.state] || build.state : '无构建'
}

function stateTheme(build: GraphBuildView | null) {
  if (build?.state === 'failed') return 'danger'
  if (build?.state === 'ready') return 'success'
  if (build?.state === 'cancelled' || build?.state === 'superseded') return 'default'
  return 'primary'
}

function stageLabel(build: GraphBuildView | null) {
  return build ? stageText(build.stage) : '-'
}

function stageText(stage: string) {
  return stages[stage] || stage || '等待开始'
}

function formatDate(value?: string | null) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function formatCounts(item: GraphBrowseItem) {
  return item.source_count ?? item.entity_count ?? '-'
}

function buildEvents(build: GraphBuildView | null): GraphProgressEvent[] {
  const raw = build?.progress?.events
  if (!Array.isArray(raw)) return []
  return raw.flatMap(value => {
    if (!value || typeof value !== 'object') return []
    const event = value as Record<string, unknown>
    const at = typeof event.at === 'string' ? event.at : ''
    if (!at && !event.stage && !event.message) return []
    return [{
      at,
      stage: typeof event.stage === 'string' ? event.stage : '',
      message: typeof event.message === 'string' ? event.message : '',
      done: typeof event.done === 'number' ? event.done : undefined,
      total: typeof event.total === 'number' ? event.total : undefined,
      model_calls: typeof event.model_calls === 'number' ? event.model_calls : undefined,
      entity_count: typeof event.entity_count === 'number' ? event.entity_count : undefined,
      relation_count: typeof event.relation_count === 'number' ? event.relation_count : undefined,
      community_count: typeof event.community_count === 'number' ? event.community_count : undefined,
    }]
  }).reverse()
}

function eventProgress(event: GraphProgressEvent) {
  const parts: string[] = []
  if (event.done !== undefined && event.total !== undefined) parts.push(`${event.done}/${event.total}`)
  else if (event.total !== undefined) parts.push(`共 ${event.total} 项`)
  if (event.model_calls !== undefined) parts.push(`模型调用 ${event.model_calls} 次`)
  if (event.entity_count !== undefined) parts.push(`实体 ${event.entity_count}`)
  if (event.relation_count !== undefined) parts.push(`关系 ${event.relation_count}`)
  if (event.community_count !== undefined) parts.push(`社区 ${event.community_count}`)
  return parts.join(' · ')
}

function openTask(task: GraphBuildView) {
  selectedTaskId.value = task.id
  taskDetailVisible.value = true
}

function onTaskRowClick({ row }: { row: GraphBuildView }) {
  openTask(row)
}

async function loadStatus(reloadData = false, background = false) {
  const current = ++statusRequest
  const { tenantId, kbId } = props
  if (!background) statusLoading.value = true
  error.value = ''
  try {
    const next = await fetchGraphStatus(tenantId, kbId)
    if (current !== statusRequest || tenantId !== props.tenantId || kbId !== props.kbId) return
    const changed = next.ready?.id !== status.value?.ready?.id
    status.value = next
    if (changed || reloadData) {
      if (activeTab.value === 'entities') await loadOverview()
      if (isDataTab.value) await loadBrowse()
    }
  } catch {
    if (current === statusRequest) error.value = '读取图谱失败，请重试。'
  } finally {
    if (current === statusRequest && !background) statusLoading.value = false
  }
}

async function loadOverview() {
  const current = ++overviewRequest
  const { tenantId, kbId } = props
  if (!status.value?.ready) {
    overview.value = null
    overviewLoading.value = false
    overviewError.value = ''
    return
  }
  overviewLoading.value = true
  overviewError.value = ''
  try {
    const wanted = query.value.split(/[,，、]+/).map(name => name.trim()).filter(Boolean)
    const result = await fetchGraphOverview(tenantId, kbId, wanted, 1)
    if (current === overviewRequest && tenantId === props.tenantId && kbId === props.kbId) overview.value = result
  } catch {
    if (current === overviewRequest && tenantId === props.tenantId && kbId === props.kbId) {
      overview.value = null
      overviewError.value = '图谱数据加载失败，请点击刷新重试。'
    }
  } finally {
    if (current === overviewRequest) overviewLoading.value = false
  }
}

async function loadBrowse() {
  if (!isDataTab.value) return
  const resource = activeTab.value
  if (resource === 'build') return
  const current = ++browseRequest
  const { tenantId, kbId } = props
  loading.value = true
  error.value = ''
  try {
    const result = await fetchGraphBrowse(tenantId, kbId, resource, {
      q: query.value, offset: (page.value - 1) * pageSize, limit: pageSize,
    })
    if (current !== browseRequest || tenantId !== props.tenantId || kbId !== props.kbId) return
    items.value = result.items || []
    total.value = result.total || 0
    if (!result.build) overview.value = null
  } catch {
    if (current === browseRequest) error.value = '读取图谱数据失败，请重试。'
  } finally {
    if (current === browseRequest) loading.value = false
  }
}

async function rebuild() {
  if (!props.canRebuild || rebuilding.value || building.value) return
  const { tenantId, kbId } = props
  rebuilding.value = true
  error.value = ''
  try {
    await rebuildGraph(tenantId, kbId)
    if (tenantId !== props.tenantId || kbId !== props.kbId) return
    MessagePlugin.success('已加入构建队列')
    await loadStatus(true)
  } catch {
    if (tenantId === props.tenantId && kbId === props.kbId) error.value = '重新构建失败，请重试。'
  } finally {
    rebuilding.value = false
  }
}

function search() {
  page.value = 1
  if (activeTab.value === 'entities') void loadOverview()
  void loadBrowse()
}

function focus(name: string) {
  query.value = name
  void search()
}

function openDetail(item: GraphBrowseItem) {
  detail.value = item
  detailVisible.value = true
}

function onRowClick({ row }: { row: GraphBrowseItem }) {
  openDetail(row)
}

function onPageChange() {
  void loadBrowse()
}

watch(activeTab, (tab, previous) => {
  if (tab === previous) return
  page.value = 1
  query.value = ''
  items.value = []
  total.value = 0
  detailVisible.value = false
  if (tab === 'build') {
    overviewRequest++
    overviewLoading.value = false
    overviewError.value = ''
    return
  }
  selectedTaskId.value = ''
  taskDetailVisible.value = false
  overview.value = null
  overviewError.value = ''
  if (tab === 'entities') void loadOverview()
  void loadBrowse()
})

watch(() => [props.tenantId, props.kbId] as const, (_, __, cleanup) => {
  status.value = null
  overview.value = null
  overviewLoading.value = false
  overviewError.value = ''
  items.value = []
  total.value = 0
  error.value = ''
  activeTab.value = 'entities'
  selectedTaskId.value = ''
  taskDetailVisible.value = false
  page.value = 1
  query.value = ''
  void loadStatus(true)
  const timer = setInterval(() => {
    if ((building.value || catchingUp.value) && !statusLoading.value && !rebuilding.value) void loadStatus(false, true)
  }, 5000)
  cleanup(() => {
    statusRequest++
    browseRequest++
    overviewRequest++
    clearInterval(timer)
  })
}, { immediate: true, flush: 'sync' })
</script>

<template>
  <section class="graph-browser" aria-label="知识图谱">
    <nav class="graph-tabs" role="tablist" aria-label="图谱查看" aria-orientation="vertical">
      <button v-for="tab in tabs" :key="tab.key" type="button" role="tab" :aria-selected="activeTab === tab.key"
        :class="{ active: activeTab === tab.key }" @click="activeTab = tab.key">{{ tab.label }}</button>
    </nav>

    <section v-if="activeTab === 'build'" class="graph-status" aria-label="图谱状态与任务">
      <header class="status-heading">
        <div>
          <h3>状态与任务</h3>
          <p>{{ taskStatusHint }}</p>
        </div>
        <div class="status-actions">
          <t-button size="small" variant="outline" :loading="statusLoading" @click="loadStatus(true)">刷新</t-button>
          <t-button v-if="canRebuild && status?.enabled" size="small" variant="outline" :loading="rebuilding"
            :disabled="building || statusLoading" @click="rebuild">重新构建</t-button>
        </div>
      </header>

      <div class="status-cards">
        <article v-for="card in statusCards" :key="card.key"
          :class="{ 'status-card-warning': card.key === 'failed' && card.value > 0 }">
          <span>{{ card.label }}</span>
          <strong>{{ card.value }}</strong>
        </article>
      </div>

      <t-alert v-if="status?.artifact_error" theme="warning" :message="status.artifact_error" />
      <t-alert v-if="error || status?.latest?.error" theme="error" :message="error || status?.latest?.error || ''" />
      <p v-if="currentBuild?.mode === 'microsoft_graphrag' && building" class="graph-note">
        Microsoft GraphRAG 由原生管线执行，只展示实际报告的阶段和抽取分段数，不伪造内部模型百分比。
      </p>

      <section class="task-section">
        <header><strong>最近任务</strong><span>{{ history.length }} 条</span></header>
        <t-table row-key="id" :data="history" :columns="statusColumns" :loading="statusLoading" size="small"
          hover :empty="'暂无构建任务'" @row-click="onTaskRowClick">
          <template #state="{ row }">
            <t-tag size="small" :theme="stateTheme(row)" variant="light-outline">{{ stateLabel(row) }}</t-tag>
          </template>
          <template #stage="{ row }">{{ stageLabel(row) }}</template>
          <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
          <template #updated_at="{ row }">{{ formatDate(row.updated_at) }}</template>
          <template #error="{ row }"><span :class="{ 'task-error': row.error }" :title="row.error || ''">{{ row.error || '-' }}</span></template>
          <template #operation="{ row }">
            <t-button size="small" variant="text" @click.stop="openTask(row)">详情</t-button>
          </template>
        </t-table>
      </section>
    </section>

    <section v-else class="graph-data" :aria-label="`图谱${activeResourceLabel}`">
      <div class="graph-toolbar">
        <form class="graph-search" role="search" @submit.prevent="search">
          <t-input v-model="query" clearable :placeholder="`搜索${activeResourceLabel}`" @clear="search">
            <template #prefix-icon><t-icon name="search" /></template>
          </t-input>
          <t-button type="submit" variant="outline" :disabled="loading">查找</t-button>
        </form>
        <span class="graph-count">共 {{ total }} 项</span>
      </div>

      <t-alert v-if="error" theme="error" :message="error" />

      <t-loading v-if="loading && !items.length" size="small" />
      <template v-if="!ready && !statusLoading">
        <t-empty description="尚无可用图谱，请先完成构建" />
      </template>
      <template v-else>
        <template v-if="activeTab === 'entities'">
          <t-loading v-if="overviewLoading && !overview?.nodes.length" size="small" />
          <t-alert v-else-if="overviewError" theme="warning" :message="overviewError" />
          <KnowledgeGraphCanvas v-else-if="overview?.nodes.length" :nodes="overview.nodes" :edges="overview.edges"
            @focus="focus" />
        </template>
        <t-empty v-if="!loading && !items.length" :description="`没有匹配的${activeResourceLabel}`" />
        <t-table v-else row-key="id" :data="items" :columns="columns" :loading="loading" size="small"
          hover @row-click="onRowClick">
          <template #degree="{ row }">{{ row.degree ?? '-' }}</template>
          <template #source_count="{ row }">{{ formatCounts(row) }}</template>
          <template #weight="{ row }">{{ row.weight ?? '-' }}</template>
          <template #section="{ row }">{{ (row.section || []).join(' / ') || '-' }}</template>
          <template #content="{ row }">{{ row.content || '-' }}</template>
          <template #size="{ row }">{{ row.size ?? '-' }}</template>
          <template #summary="{ row }">{{ row.summary || '-' }}</template>
        </t-table>
        <t-pagination v-if="total > pageSize" v-model="page" :page-size="pageSize" :total="total"
          :show-page-size="false" size="small" @change="onPageChange" />
      </template>
    </section>

    <t-drawer v-model:visible="detailVisible" size="560px" :header="detailTitle" :footer="false">
      <template v-if="detail">
        <template v-if="activeTab === 'entities'">
          <dl class="detail-list">
            <div><dt>名称</dt><dd>{{ detail.name }}</dd></div>
            <div><dt>类型</dt><dd>{{ detail.type || '-' }}</dd></div>
            <div><dt>连接数</dt><dd>{{ detail.degree ?? '-' }}</dd></div>
            <div><dt>来源分段</dt><dd>{{ detail.source_count ?? '-' }}</dd></div>
          </dl>
          <p class="detail-description">{{ detail.description || '暂无描述' }}</p>
        </template>
        <template v-else-if="activeTab === 'relations'">
          <dl class="detail-list">
            <div><dt>源实体</dt><dd>{{ detail.source }}</dd></div>
            <div><dt>目标实体</dt><dd>{{ detail.target }}</dd></div>
            <div><dt>权重</dt><dd>{{ detail.weight ?? '-' }}</dd></div>
            <div><dt>关键词</dt><dd>{{ (detail.keywords || []).join('、') || '-' }}</dd></div>
          </dl>
          <p class="detail-description">{{ detail.description || '暂无描述' }}</p>
        </template>
        <template v-else-if="activeTab === 'segments'">
          <dl class="detail-list">
            <div><dt>文档</dt><dd>{{ detail.document_name || '-' }}</dd></div>
            <div><dt>序号</dt><dd>{{ detail.ordinal ?? '-' }}</dd></div>
            <div><dt>章节</dt><dd>{{ (detail.section || []).join(' / ') || '-' }}</dd></div>
            <div><dt>关联实体</dt><dd>{{ detail.entity_count ?? '-' }}</dd></div>
            <div><dt>关联关系</dt><dd>{{ detail.relationship_count ?? '-' }}</dd></div>
          </dl>
          <pre class="segment-content">{{ detail.content || '' }}</pre>
        </template>
        <template v-else>
          <dl class="detail-list">
            <div><dt>层级</dt><dd>{{ detail.level ?? '-' }}</dd></div>
            <div><dt>实体数</dt><dd>{{ detail.size ?? '-' }}</dd></div>
          </dl>
          <p class="detail-description">{{ detail.summary || '暂无摘要' }}</p>
        </template>
      </template>
    </t-drawer>

    <t-drawer v-model:visible="taskDetailVisible" size="560px" header="任务详情" :footer="false">
      <section v-if="selectedTask" class="task-detail" aria-label="构建任务详情">
        <header class="task-detail-head">
          <div>
            <h3>{{ selectedTask.mode === 'microsoft_graphrag' ? 'Microsoft GraphRAG' : 'Nexus GraphRAG' }}</h3>
            <p>{{ selectedTask.id }}</p>
          </div>
          <t-tag :theme="stateTheme(selectedTask)" variant="light-outline">{{ stateLabel(selectedTask) }}</t-tag>
        </header>

        <div class="task-detail-metrics">
          <article><span>实体</span><strong>{{ selectedTask.entity_count }}</strong></article>
          <article><span>关系</span><strong>{{ selectedTask.relation_count }}</strong></article>
          <article><span>社区</span><strong>{{ selectedTask.community_count }}</strong></article>
          <article><span>尝试</span><strong>{{ selectedTask.attempts }}</strong></article>
        </div>

        <dl class="build-meta">
          <div><dt>状态</dt><dd>{{ stateLabel(selectedTask) }} · {{ stageLabel(selectedTask) }}</dd></div>
          <div><dt>最近心跳</dt><dd>{{ formatDate(selectedTask.updated_at) }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(selectedTask.created_at) }}</dd></div>
          <div><dt>更新时间</dt><dd>{{ formatDate(selectedTask.updated_at) }}</dd></div>
        </dl>

        <t-alert v-if="selectedTask.error" theme="error" :message="selectedTask.error" />

        <section class="task-events">
          <header>
            <strong>最近进展</strong>
            <span>{{ selectedTaskEvents.length }} 条</span>
          </header>
          <ol v-if="selectedTaskEvents.length" class="task-timeline">
            <li v-for="(event, index) in selectedTaskEvents" :key="`${event.at}-${index}`">
              <div class="task-event-head">
                <time>{{ formatDate(event.at) }}</time>
                <t-tag size="small" variant="light-outline">{{ stageText(event.stage) }}</t-tag>
              </div>
              <p>{{ event.message || '阶段更新' }}</p>
              <span v-if="eventProgress(event)">{{ eventProgress(event) }}</span>
            </li>
          </ol>
          <t-empty v-else description="该任务暂无进展记录" />
        </section>
      </section>
      <t-empty v-else description="任务记录已不可用" />
    </t-drawer>
  </section>
</template>

<style scoped>
.graph-browser { align-items: start; display: grid; gap: 18px; grid-template-columns: 150px minmax(0, 1fr); min-width: 0; }
.graph-tabs { background: var(--td-bg-color-secondarycontainer); border-radius: var(--app-radius-lg); display: flex; flex-direction: column; gap: 2px; padding: 4px; position: sticky; top: 12px; }
.graph-tabs button { background: transparent; border: 0; border-radius: var(--app-radius-md); color: var(--td-text-color-secondary); cursor: pointer; font: inherit; font-size: var(--app-text-base); font-weight: 500; min-height: 44px; padding: 0 12px; position: relative; text-align: start; }
.graph-tabs button:hover { background: var(--td-bg-color-container-hover); color: var(--td-text-color-primary); }
.graph-tabs button.active { background: var(--td-bg-color-container); color: var(--td-brand-color); font-weight: 600; }
.graph-tabs button.active::before { background: var(--td-brand-color); border-radius: 2px; content: ''; height: 18px; inset-inline-start: 0; position: absolute; top: 13px; width: 3px; }
.graph-tabs button:focus-visible { outline: 2px solid var(--app-focus-border); outline-offset: 1px; }
.graph-data, .graph-status { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.graph-toolbar { align-items: center; display: flex; flex-wrap: wrap; gap: 8px; }
.graph-search { align-items: center; display: flex; gap: 8px; width: min(100%, 345px); }
.graph-search :deep(.t-input__wrap) { min-width: 0; }
.graph-count { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); margin-inline-start: auto; }
.graph-note { color: var(--td-warning-color); margin: 0; }
.status-heading { align-items: flex-start; display: flex; gap: 16px; justify-content: space-between; }
.status-heading h3, .task-detail h3 { font-size: var(--app-text-lg); margin: 0; }
.status-heading p { color: var(--td-text-color-secondary); margin: 4px 0 0; }
.status-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
.status-cards { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); }
.status-cards article, .task-detail-metrics article { background: var(--td-bg-color-container-hover); border-radius: var(--td-radius-medium); display: flex; flex-direction: column; gap: 6px; padding: 12px; }
.status-cards article.status-card-warning { background: var(--td-error-color-1); }
.status-cards span, .task-detail-metrics span, .build-meta dt { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.status-cards strong, .task-detail-metrics strong { font-size: 24px; font-variant-numeric: tabular-nums; }
.task-section, .task-events { border: 1px solid var(--td-component-stroke); border-radius: var(--td-radius-medium); padding: 14px; }
.task-section { display: flex; flex-direction: column; gap: 8px; overflow: hidden; }
.task-section > header, .task-events > header { align-items: center; display: flex; justify-content: space-between; }
.task-section > header span, .task-events > header span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.build-meta, .detail-list { display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 12px 0; }
.build-meta div, .detail-list div { display: flex; flex-direction: column; gap: 2px; }
.build-meta dd, .detail-list dd { margin: 0; overflow-wrap: anywhere; }
.task-error { color: var(--td-error-color); }
.task-detail { display: flex; flex-direction: column; gap: 12px; }
.task-detail-head { align-items: flex-start; display: flex; gap: 12px; justify-content: space-between; }
.task-detail-head p { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); margin: 4px 0 0; overflow-wrap: anywhere; }
.task-detail-metrics { display: grid; gap: 10px; grid-template-columns: repeat(4, minmax(0, 1fr)); }
.task-events { display: flex; flex-direction: column; gap: 12px; }
.task-timeline { list-style: none; margin: 0; padding: 0; }
.task-timeline li { border-inline-start: 1px solid var(--td-component-stroke); padding: 0 0 16px 20px; position: relative; }
.task-timeline li:last-child { border-inline-start-color: transparent; padding-bottom: 0; }
.task-timeline li::before { background: var(--td-brand-color); border-radius: 50%; content: ''; height: 8px; inset-inline-start: -5px; position: absolute; top: 5px; width: 8px; }
.task-event-head { align-items: center; display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; }
.task-event-head time, .task-timeline li > span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); font-variant-numeric: tabular-nums; }
.task-timeline li > p { margin: 6px 0 4px; overflow-wrap: anywhere; }
.detail-description { color: var(--td-text-color-secondary); line-height: 1.7; white-space: pre-wrap; }
.segment-content { background: var(--td-bg-color-secondarycontainer); border-radius: var(--td-radius-medium); font: inherit; line-height: 1.7; margin: 12px 0 0; max-height: 60vh; overflow: auto; padding: 12px; white-space: pre-wrap; }
@media (max-width: 760px) {
  .graph-browser { gap: 10px; grid-template-columns: 112px minmax(0, 1fr); }
  .graph-tabs button { padding-inline: 8px; }
  .status-heading { flex-direction: column; }
  .status-actions { justify-content: flex-start; }
  .build-meta, .detail-list, .task-detail-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
