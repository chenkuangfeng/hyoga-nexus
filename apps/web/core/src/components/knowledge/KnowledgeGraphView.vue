<script setup lang="ts">
/** Read-only GraphRAG canvas: the relationship view split from the entity management page. */
import { computed, onUnmounted, ref, watch } from 'vue'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import {
  fetchGraphOverview,
  fetchGraphStatus,
  type GraphOverview,
  type GraphStatus,
} from '@nexus-web/core/api/nexus-knowledge'

const props = defineProps<{ tenantId: string; kbId: string }>()
const status = ref<GraphStatus | null>(null)
const overview = ref<GraphOverview | null>(null)
const loading = ref(false)
const overviewLoading = ref(false)
const error = ref('')
const overviewError = ref('')
const centeredOn = ref('')
let request = 0
let overviewRequest = 0

const ready = computed(() => status.value?.ready || null)
const building = computed(() => ['pending', 'running'].includes(status.value?.latest?.state || ''))
const catchingUp = computed(() => !building.value && !status.value?.latest
  && (status.value?.unindexed_documents || 0) > 0)
const summary = computed(() => {
  if (!ready.value) {
    if (building.value) return '图谱构建中，完成后自动刷新'
    return status.value?.latest?.state === 'failed' ? '图谱构建失败，可在“实体”页查看诊断。' : '尚无可用图谱'
  }
  return `${ready.value.entity_count} 个实体 · ${ready.value.relation_count} 条关系 · ${ready.value.community_count} 个社区`
})

async function loadStatus(reloadOverview = false) {
  const current = ++request
  const { tenantId, kbId } = props
  loading.value = true
  error.value = ''
  try {
    const next = await fetchGraphStatus(tenantId, kbId)
    if (current !== request || tenantId !== props.tenantId || kbId !== props.kbId) return
    const changed = next.ready?.id !== status.value?.ready?.id
    status.value = next
    if (changed || reloadOverview) await loadOverview(centeredOn.value ? [centeredOn.value] : [])
  } catch {
    if (current === request) error.value = '读取图谱失败，请重试。'
  } finally {
    if (current === request) loading.value = false
  }
}

async function loadOverview(names: string[]) {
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
    const result = await fetchGraphOverview(tenantId, kbId, names, 1)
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

function center(name: string) {
  centeredOn.value = name
  void loadOverview([name])
}

function showAll() {
  centeredOn.value = ''
  void loadOverview([])
}

watch(() => [props.tenantId, props.kbId] as const, (_, __, cleanup) => {
  request++
  status.value = null
  overview.value = null
  overviewLoading.value = false
  centeredOn.value = ''
  error.value = ''
  overviewError.value = ''
  void loadStatus(true)
  const timer = setInterval(() => {
    if ((building.value || catchingUp.value) && !loading.value) void loadStatus(false)
  }, 5000)
  cleanup(() => {
    request++
    overviewRequest++
    clearInterval(timer)
  })
}, { immediate: true })

onUnmounted(() => {
  request++
  overviewRequest++
})
</script>

<template>
  <section class="graph-visualization" aria-label="图谱">
    <header class="graph-visualization-header">
      <span role="status">{{ summary }}</span>
      <div>
        <t-button v-if="centeredOn" size="small" variant="outline" @click="showAll">返回全图</t-button>
        <t-button size="small" variant="outline" :loading="loading" @click="loadStatus(true)">刷新</t-button>
      </div>
    </header>

    <t-loading v-if="(loading || overviewLoading) && !overview" size="small" />
    <t-empty v-else-if="error || overviewError" :description="error || overviewError" />
    <KnowledgeGraphCanvas v-else-if="overview?.nodes.length" :nodes="overview.nodes" :edges="overview.edges"
      @focus="center" />
    <t-empty v-else description="尚无可用图谱，请先在实体页完成构建" />
  </section>
</template>

<style scoped>
.graph-visualization { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.graph-visualization-header { align-items: center; display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; }
.graph-visualization-header > span { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.graph-visualization-header > div { display: flex; gap: 6px; margin-inline-start: auto; }
</style>
