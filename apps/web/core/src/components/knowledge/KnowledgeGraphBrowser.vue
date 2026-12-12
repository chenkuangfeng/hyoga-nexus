<script setup lang="ts">
/**
 * Read-only browser of a knowledge base's visible graph (openspec 2026-11-06-knowledge-base K2.6).
 *
 * Lists the best-connected entities, or the entities named in the search box with their neighbours, and the
 * relations between the shown entities, plus community reports. A banner says when the server cut the result.
 */
import { computed, ref, watch } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import { fetchGraphOverview, fetchGraphStatus, rebuildGraph, type GraphOverview, type GraphStatus } from '@nexus-web/core/api/nexus-knowledge'

const props = defineProps<{ tenantId: string; kbId: string; canRebuild?: boolean }>()
const visible = ref(false)
const query = ref('')
const loading = ref(false)
const rebuilding = ref(false)
const error = ref('')
const status = ref<GraphStatus | null>(null)
const data = ref<GraphOverview | null>(null)
let request = 0

const names = computed(() => new Map((data.value?.nodes || []).map(node => [node.id, node.name])))
const building = computed(() => ['pending', 'running'].includes(status.value?.latest?.state || ''))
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
    if (!visible.value || tenantId !== props.tenantId || kbId !== props.kbId) return
    MessagePlugin.success('已加入构建队列')
    await load(false)
  } catch {
    if (visible.value && tenantId === props.tenantId && kbId === props.kbId) error.value = '重新构建失败，请重试。'
  } finally {
    rebuilding.value = false
  }
}

watch(() => [visible.value, props.tenantId, props.kbId] as const, ([open], _, cleanup) => {
  data.value = null
  status.value = null
  error.value = ''
  query.value = ''
  if (!open) return
  void load()
  const timer = setInterval(() => {
    if (building.value && !loading.value && !rebuilding.value) void load(false)
  }, 5000)
  cleanup(() => {
    request++
    clearInterval(timer)
  })
}, { flush: 'sync' })
</script>

<template>
  <t-button variant="outline" @click="visible = true">知识图谱</t-button>
  <t-drawer v-model:visible="visible" size="min(640px, 100vw)" header="知识图谱" :footer="false">
    <div class="graph-browser">
      <div class="graph-browser__actions">
        <t-button size="small" variant="outline" :loading="loading" @click="load()">刷新</t-button>
        <t-button v-if="canRebuild && status?.enabled" size="small" variant="outline" :loading="rebuilding"
          :disabled="building || loading" @click="rebuild">重新构建</t-button>
      </div>
      <t-alert v-if="error" theme="error" :message="error" />
      <p v-if="status?.ready">
        已就绪 · {{ status.ready.entity_count }} 个实体 · {{ status.ready.relation_count }} 条关系
      </p>
      <p v-else-if="status && !status.latest">尚无可用图谱</p>
      <div v-if="status?.latest" role="status">
        {{ states[status.latest.state] || status.latest.state }}
        <span v-if="status.latest.stage && building"> · {{ status.latest.stage }}</span>
        <t-alert v-if="status.latest.error" theme="error" :message="status.latest.error" />
      </div>
      <t-input v-if="status?.ready" v-model="query" clearable
        placeholder="输入实体名称（逗号分隔），留空显示关联最多的实体" @enter="load()" @clear="load()" />
      <t-loading v-if="loading" size="small" />
      <template v-else-if="data">
        <p v-if="data.truncated" class="graph-browser__note">结果因数量上限被截断；没有出现的关系不代表不存在。</p>
        <p v-if="!data.nodes.length" class="graph-browser__note">没有匹配的实体。</p>
        <section v-if="data.communities.length">
          <h4>社区报告</h4>
          <div v-for="item in data.communities" :key="item.id" class="graph-browser__card">
            <strong>{{ item.title }}</strong><span class="muted"> · {{ item.size }} 个实体</span>
            <p>{{ item.summary }}</p>
          </div>
        </section>
        <section v-if="data.nodes.length">
          <h4>实体（{{ data.nodes.length }}）</h4>
          <div v-for="node in data.nodes" :key="node.id" class="graph-browser__card">
            <strong>{{ node.name }}</strong><span class="muted"> · {{ node.type || '未分类' }} · 关联 {{ node.degree }}</span>
            <p>{{ node.description }}</p>
          </div>
        </section>
        <section v-if="data.edges.length">
          <h4>关系（{{ data.edges.length }}）</h4>
          <div v-for="edge in data.edges" :key="edge.id" class="graph-browser__card">
            <strong>{{ names.get(edge.source) || '?' }}</strong> — <strong>{{ names.get(edge.target) || '?' }}</strong>
            <p>{{ edge.description }}</p>
          </div>
        </section>
      </template>
    </div>
  </t-drawer>
</template>

<style scoped>
.graph-browser { display: flex; flex-direction: column; gap: 12px; }
.graph-browser__actions { display: flex; flex-wrap: wrap; gap: 8px; }
.graph-browser__note { color: var(--td-warning-color); }
.graph-browser__card { padding: 8px 10px; margin-bottom: 6px; border: 1px solid var(--td-component-border);
  border-radius: var(--app-radius-md); }
.graph-browser__card p { margin: 4px 0 0; color: var(--td-text-color-secondary); }
.muted { color: var(--td-text-color-secondary); }
</style>
