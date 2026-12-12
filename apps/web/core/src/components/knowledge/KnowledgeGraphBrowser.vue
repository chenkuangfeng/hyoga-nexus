<script setup lang="ts">
/** In-page entity graph, build status and maintenance for the selected knowledge base. */
import { computed, ref, watch } from 'vue'
import KnowledgeGraphCanvas from './KnowledgeGraphCanvas.vue'
import { MessagePlugin } from 'tdesign-vue-next'
import { fetchGraphOverview, fetchGraphStatus, rebuildGraph, type GraphOverview, type GraphStatus } from '@nexus-web/core/api/nexus-knowledge'

const props = defineProps<{ tenantId: string; kbId: string; canRebuild?: boolean }>()
const query = ref('')
const loading = ref(false)
const rebuilding = ref(false)
const error = ref('')
const status = ref<GraphStatus | null>(null)
const data = ref<GraphOverview | null>(null)
let request = 0

const building = computed(() => ['pending', 'running'].includes(status.value?.latest?.state || ''))
const catchingUp = computed(() => !building.value && !status.value?.latest
  && (status.value?.unindexed_documents || 0) > 0)
const lagMessage = computed(() => {
  const count = status.value?.unindexed_documents || 0
  if (!status.value?.ready || count === 0) return ''
  if (building.value) return `新上传的 ${count} 个文件尚未进入图谱；当前仍使用上一份快照检索，构建完成后自动切换。`
  if (status.value.latest?.state === 'failed') {
    return `新上传的 ${count} 个文件尚未进入图谱；当前仍使用上一份快照检索，请重新构建。`
  }
  return `新上传的 ${count} 个文件尚未进入图谱；当前仍使用上一份快照检索。`
})
const states: Record<string, string> = { pending: '排队中', running: '构建中', failed: '失败', cancelled: '已取消' }

async function load(overview = true) {
  const current = ++request
  const { tenantId, kbId } = props
  loading.value = overview
  error.value = ''
  try {
    const next = await fetchGraphStatus(tenantId, kbId)
    if (current !== request) return
    const changed = next.ready?.id !== status.value?.ready?.id
    status.value = next
    if (!next.ready) data.value = null
    else if (overview || changed) {
      const wanted = query.value.split(/[,，、]+/).map(name => name.trim()).filter(Boolean)
      const result = await fetchGraphOverview(tenantId, kbId, wanted, 1)
      if (current === request) data.value = result
    }
  } catch {
    if (current === request) error.value = '读取图谱失败，请重试。'
  } finally {
    if (current === request) loading.value = false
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
    await load(false)
  } catch {
    if (tenantId === props.tenantId && kbId === props.kbId) error.value = '重新构建失败，请重试。'
  } finally {
    rebuilding.value = false
  }
}

watch(() => [props.tenantId, props.kbId] as const, (_, __, cleanup) => {
  data.value = null
  status.value = null
  error.value = ''
  query.value = ''
  void load()
  const timer = setInterval(() => {
    if ((building.value || catchingUp.value) && !loading.value && !rebuilding.value) void load(false)
  }, 5000)
  cleanup(() => {
    request++
    clearInterval(timer)
  })
}, { immediate: true, flush: 'sync' })

function focus(name: string) {
  query.value = name
  void load()
}
</script>

<template>
  <section class="graph-browser" aria-label="知识图谱">
    <div class="graph-toolbar">
      <form v-if="status?.ready" class="graph-search" role="search" @submit.prevent="load()">
        <t-input v-model="query" clearable aria-label="实体名称" placeholder="搜索实体名称" @clear="load()">
          <template #prefix-icon><t-icon name="search" /></template>
        </t-input>
        <t-button type="submit" variant="outline" :disabled="loading">查找</t-button>
      </form>
      <div class="graph-actions">
        <t-button size="small" variant="outline" :loading="loading" @click="load()">刷新</t-button>
        <t-button v-if="canRebuild && status?.enabled" size="small" variant="outline" :loading="rebuilding"
          :disabled="building || loading" @click="rebuild">重新构建</t-button>
      </div>
    </div>
    <div v-if="status" class="graph-summary" role="status">
      <span v-if="status.ready">{{ status.ready.entity_count }} 个实体 · {{ status.ready.relation_count }} 条关系</span>
      <span v-else-if="!status.latest && !status.artifact_error">尚无可用图谱</span>
      <span v-if="status.latest">
        {{ states[status.latest.state] || status.latest.state }}
        <template v-if="status.latest.stage && building"> · {{ status.latest.stage }}</template>
      </span>
    </div>
    <t-alert v-if="status?.artifact_error" theme="warning" :message="status.artifact_error" />
    <t-alert v-if="lagMessage" theme="warning" :message="lagMessage" />
    <t-alert v-if="error || status?.latest?.error" theme="error" :message="error || status?.latest?.error || ''" />
    <t-loading v-if="loading && !data" size="small" />
    <template v-if="data">
      <p v-if="data.truncated" class="graph-note">当前仅显示部分实体和关系。</p>
      <t-empty v-if="!data.nodes.length" description="没有匹配的实体" />
      <KnowledgeGraphCanvas v-else :nodes="data.nodes" :edges="data.edges" @focus="focus" />
      <t-collapse v-if="data.communities.length">
        <t-collapse-panel header="社区报告">
          <article v-for="item in data.communities" :key="item.id" class="graph-report">
            <strong>{{ item.title }}</strong>
            <p>{{ item.summary }}</p>
          </article>
        </t-collapse-panel>
      </t-collapse>
    </template>
  </section>
</template>

<style scoped>
.graph-browser { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.graph-toolbar, .graph-actions, .graph-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.graph-actions { margin-inline-start: auto; }
.graph-search { display: flex; align-items: center; gap: 8px; width: min(100%, 345px); }
.graph-search :deep(.t-input__wrap) { min-width: 0; }
.graph-summary { color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.graph-note { color: var(--td-warning-color); margin: 0; }
.graph-report + .graph-report { border-top: 1px solid var(--td-component-stroke); padding-top: 12px; }
.graph-report p { color: var(--td-text-color-secondary); margin: 4px 0 12px; }
</style>
