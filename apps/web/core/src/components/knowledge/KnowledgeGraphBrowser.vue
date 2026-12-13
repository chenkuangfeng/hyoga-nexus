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
let statusRequest = 0
let browseRequest = 0
let overviewRequest = 0

const tabs: Array<{ key: GraphTab; label: string }> = [
  { key: 'entities', label: '实体' },
  { key: 'relations', label: '关系' },
  { key: 'segments', label: '分段' },
  { key: 'communities', label: '社区' },
  { key: 'build', label: '构建状态' },
]
const states: Record<string, string> = {
  pending: '排队中', running: '构建中', ready: '已就绪', failed: '失败', cancelled: '已取消', superseded: '已替代',
}
const stages: Record<string, string> = {
  '': '等待开始', recovering: '恢复中', extract: '抽取实体与关系', merge: '合并实体', communities: '发现社区',
  reports: '生成社区报告', write: '写入图谱', index: '建立索引', done: '已完成',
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
const isDataTab = computed(() => activeTab.value !== 'build')
const activeResourceLabel = computed(() => activeTab.value === 'build' ? '' : resourceLabels[activeTab.value])
const progress = computed<{ done: number; total: number; calls: number; hasDone: boolean; percent: number | null }>(() => {
  const raw = currentBuild.value?.progress || {}
  const done = Number(raw.done)
  const total = Number(raw.total)
  const calls = Number(raw.model_calls)
  return {
    done: Number.isFinite(done) ? done : 0,
    total: Number.isFinite(total) ? total : 0,
    calls: Number.isFinite(calls) ? calls : 0,
    hasDone: Number.isFinite(done) && Number.isFinite(total) && total > 0,
    percent: Number.isFinite(done) && Number.isFinite(total) && total > 0
      ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : null,
  }
})
const progressText = computed(() => {
  if (progress.value.hasDone) return `${progress.value.done} / ${progress.value.total}`
  // Microsoft GraphRAG reports the submitted segment total but not per-model completion; show that fact rather
  // than rendering an artificial "0 / N" that looks like measured progress.
  if (progress.value.total > 0) return `已提交 ${progress.value.total} 个分段`
  return ''
})
const detailTitle = computed(() => {
  if (!detail.value) return ''
  if (activeTab.value === 'entities') return detail.value.name || '实体详情'
  if (activeTab.value === 'relations') return `${detail.value.source || ''} → ${detail.value.target || ''}`
  if (activeTab.value === 'segments') return detail.value.document_name || '分段详情'
  return detail.value.title || '社区详情'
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

function stateLabel(build: GraphBuildView | null) {
  return build ? states[build.state] || build.state : '无构建'
}

function stageLabel(build: GraphBuildView | null) {
  return build ? stages[build.stage] || build.stage || '等待开始' : '-'
}

function formatDate(value?: string | null) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function formatCounts(item: GraphBrowseItem) {
  return item.source_count ?? item.entity_count ?? '-'
}

async function loadStatus(reloadData = false) {
  const current = ++statusRequest
  const { tenantId, kbId } = props
  statusLoading.value = true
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
    if (current === statusRequest) statusLoading.value = false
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
  page.value = 1
  query.value = ''
  void loadStatus(true)
  const timer = setInterval(() => {
    if ((building.value || catchingUp.value) && !statusLoading.value && !rebuilding.value) void loadStatus(false)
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
    <div class="graph-header">
      <div class="graph-summary" role="status">
        <template v-if="ready">
          <span>{{ ready.entity_count }} 个实体 · {{ ready.relation_count }} 条关系 · {{ ready.community_count }} 个社区</span>
        </template>
        <span v-else-if="!status?.latest && !status?.artifact_error">尚无可用图谱</span>
        <span v-if="currentBuild">
          {{ stateLabel(currentBuild) }}
          <template v-if="building || currentBuild.state === 'failed'"> · {{ stageLabel(currentBuild) }}</template>
        </span>
      </div>
      <div class="graph-actions">
        <t-button size="small" variant="outline" :loading="statusLoading" @click="loadStatus(true)">刷新</t-button>
        <t-button v-if="canRebuild && status?.enabled" size="small" variant="outline" :loading="rebuilding"
          :disabled="building || statusLoading" @click="rebuild">重新构建</t-button>
      </div>
    </div>

    <t-alert v-if="status?.artifact_error" theme="warning" :message="status.artifact_error" />
    <t-alert v-if="error || status?.latest?.error" theme="error" :message="error || status?.latest?.error || ''" />

    <div class="graph-tabs" role="tablist" aria-label="图谱查看">
      <button v-for="tab in tabs" :key="tab.key" type="button" role="tab" :aria-selected="activeTab === tab.key"
        :class="{ active: activeTab === tab.key }" @click="activeTab = tab.key">{{ tab.label }}</button>
    </div>

    <section v-if="activeTab === 'build'" class="graph-build" aria-label="图谱构建状态">
      <div class="graph-stat-cards">
        <article><span>可用实体</span><strong>{{ ready?.entity_count || 0 }}</strong></article>
        <article><span>可用关系</span><strong>{{ ready?.relation_count || 0 }}</strong></article>
        <article><span>可用社区</span><strong>{{ ready?.community_count || 0 }}</strong></article>
        <article><span>未进入图谱文档</span><strong>{{ status?.unindexed_documents || 0 }}</strong></article>
      </div>

      <section v-if="currentBuild" class="build-current">
        <div class="build-current-head">
          <div>
            <h3>当前构建</h3>
            <p>{{ stateLabel(currentBuild) }} · {{ stageLabel(currentBuild) }}</p>
          </div>
          <t-tag :theme="currentBuild.state === 'failed' ? 'danger' : building ? 'primary' : 'success'" variant="light-outline">
            {{ stateLabel(currentBuild) }}
          </t-tag>
        </div>
        <t-progress v-if="progress.percent !== null" :percentage="progress.percent" :label="progressText" />
        <dl class="build-meta">
          <div><dt>构建模式</dt><dd>{{ currentBuild.mode === 'microsoft_graphrag' ? 'Microsoft GraphRAG' : 'Nexus GraphRAG' }}</dd></div>
          <div><dt>抽取进度</dt><dd>{{ progressText || '按阶段执行' }}</dd></div>
          <div v-if="progress.calls"><dt>模型调用</dt><dd>{{ progress.calls }}</dd></div>
          <div><dt>尝试次数</dt><dd>{{ currentBuild.attempts }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(currentBuild.created_at) }}</dd></div>
          <div><dt>更新时间</dt><dd>{{ formatDate(currentBuild.updated_at) }}</dd></div>
        </dl>
        <p v-if="currentBuild.mode === 'microsoft_graphrag' && building" class="graph-note">
          Microsoft GraphRAG 由原生管线执行，当前只能报告抽取分段总数和最终产物计数，内部模型调用不提供细粒度百分比。
        </p>
        <t-alert v-if="currentBuild.error" theme="error" :message="currentBuild.error" />
      </section>
      <t-empty v-else description="尚无构建记录" />

      <section class="build-history">
        <header><strong>最近构建</strong><span>{{ history.length }} 条</span></header>
        <t-table row-key="id" :data="history" :columns="[
          { colKey: 'state', title: '状态', width: 100 },
          { colKey: 'stage', title: '阶段', width: 120 },
          { colKey: 'entity_count', title: '实体', width: 80 },
          { colKey: 'relation_count', title: '关系', width: 80 },
          { colKey: 'community_count', title: '社区', width: 80 },
          { colKey: 'attempts', title: '尝试', width: 70 },
          { colKey: 'updated_at', title: '更新时间', width: 180 },
          { colKey: 'error', title: '错误', ellipsis: true },
        ]" size="small" :empty="'暂无构建历史'">
          <template #state="{ row }"><t-tag size="small" :theme="row.state === 'failed' ? 'danger' : row.state === 'ready' ? 'success' : 'primary'">{{ stateLabel(row) }}</t-tag></template>
          <template #stage="{ row }">{{ stageLabel(row) }}</template>
          <template #updated_at="{ row }">{{ formatDate(row.updated_at) }}</template>
          <template #error="{ row }"><span :class="{ 'task-error': row.error }">{{ row.error || '-' }}</span></template>
        </t-table>
      </section>
    </section>

    <template v-else>
      <div class="graph-toolbar">
        <form class="graph-search" role="search" @submit.prevent="search">
          <t-input v-model="query" clearable :placeholder="`搜索${activeResourceLabel}`" @clear="search">
            <template #prefix-icon><t-icon name="search" /></template>
          </t-input>
          <t-button type="submit" variant="outline" :disabled="loading">查找</t-button>
        </form>
        <span class="graph-count">共 {{ total }} 项</span>
      </div>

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
    </template>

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
  </section>
</template>

<style scoped>
.graph-browser { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.graph-header, .graph-actions, .graph-toolbar, .graph-summary { align-items: center; display: flex; flex-wrap: wrap; gap: 8px; }
.graph-actions { margin-inline-start: auto; }
.graph-summary { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.graph-search { align-items: center; display: flex; gap: 8px; width: min(100%, 345px); }
.graph-search :deep(.t-input__wrap) { min-width: 0; }
.graph-count { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); margin-inline-start: auto; }
.graph-note { color: var(--td-warning-color); margin: 0; }
.graph-tabs { align-self: flex-start; background: var(--td-bg-color-secondarycontainer); border-radius: var(--app-radius-lg); display: inline-flex; gap: 2px; padding: 3px; }
.graph-tabs button { background: transparent; border: 0; border-radius: var(--app-radius-md); color: var(--td-text-color-secondary); cursor: pointer; font: inherit; font-size: var(--app-text-base); font-weight: 500; height: 28px; padding: 0 12px; }
.graph-tabs button:hover { color: var(--td-text-color-primary); }
.graph-tabs button.active { background: var(--td-bg-color-container); color: var(--td-brand-color); font-weight: 600; }
.graph-tabs button:focus-visible { outline: 2px solid var(--app-focus-border); outline-offset: 1px; }
.graph-build { display: flex; flex-direction: column; gap: 16px; }
.graph-stat-cards { display: grid; gap: 10px; grid-template-columns: repeat(4, minmax(0, 1fr)); }
.graph-stat-cards article { background: var(--td-bg-color-container-hover); border-radius: var(--td-radius-medium); display: flex; flex-direction: column; gap: 6px; padding: 12px; }
.graph-stat-cards span, .build-meta dt { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.graph-stat-cards strong { font-size: 24px; font-variant-numeric: tabular-nums; }
.build-current, .build-history { border: 1px solid var(--td-component-stroke); border-radius: var(--td-radius-medium); padding: 14px; }
.build-current-head, .build-history > header { align-items: flex-start; display: flex; gap: 12px; justify-content: space-between; }
.build-current-head h3 { font-size: var(--app-text-lg); margin: 0; }
.build-current-head p, .build-history > header span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); margin: 4px 0 0; }
.build-meta, .detail-list { display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 12px 0; }
.build-meta div, .detail-list div { display: flex; flex-direction: column; gap: 2px; }
.build-meta dd, .detail-list dd { margin: 0; overflow-wrap: anywhere; }
.task-error { color: var(--td-error-color); }
.detail-description { color: var(--td-text-color-secondary); line-height: 1.7; white-space: pre-wrap; }
.segment-content { background: var(--td-bg-color-secondarycontainer); border-radius: var(--td-radius-medium); font: inherit; line-height: 1.7; margin: 12px 0 0; max-height: 60vh; overflow: auto; padding: 12px; white-space: pre-wrap; }
@media (max-width: 760px) {
  .graph-stat-cards, .build-meta, .detail-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
