<script setup lang="ts">
import { useScopedApi } from '../scopedApi'
import { computed, onMounted, ref } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import CapabilityBadge from '../../knowledge/CapabilityBadge.vue'
import type { ModelConfig } from '@nexus-web/core/api/model/index'
import * as scopedApi1 from '@nexus-web/core/api/nexus-knowledge'
import type { GraphStoreItem } from '@nexus-web/core/api/nexus-knowledge'
const { createGraphStore, listGraphStores, testGraphStore } = useScopedApi(scopedApi1)
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useKnowledgeCapabilitiesStore } from '../../../stores/knowledgeCapabilities'

export interface GraphForm {
  mode: string
  store: string
  model_id: string
  entity_types: string[]
  relation_types: string[]
  instructions: string
  cache_type?: string
  language?: string
  concurrent_requests?: number
  batch_size?: number
  max_tokens?: number
}

const props = defineProps<{ modelValue: GraphForm, allModels: ModelConfig[], readonly?: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: GraphForm): void }>()

const auth = useAuthStore()
const capabilities = useKnowledgeCapabilitiesStore()
const models = computed(() => props.allModels.filter(model => model.type === 'KnowledgeQA' && model.id)
  .map(model => ({ id: model.id, name: model.display_name || model.name })))
const stores = ref<GraphStoreItem[]>([])
const plannedEngines = ref<Array<{ engine: string, name: string, status: string }>>([])
const registering = ref(false)
const draft = ref({ name: '', url: '', username: 'neo4j', password: '', database: 'neo4j' })
const draftBusy = ref(false)

const MODES = [
  { key: 'entity', label: '实体关系图谱', desc: '只抽取实体与关系，成本最低；适合按名称查询关联。' },
  { key: 'graphrag_light', label: 'LightRAG', desc: '实体关系抽取 + 邻近实体扩展，成本与效果平衡，默认推荐。' },
  { key: 'graphrag_general', label: 'GraphRAG', desc: '在 LightRAG 基础上做社区发现与社区报告，适合跨文档全局总结，成本最高。' },
]

const tenant = () => auth.effectiveTenantId || ''
const patch = (changes: Partial<GraphForm>) => emit('update:modelValue', { ...props.modelValue, ...changes })
const disabled = computed(() => !!props.readonly)
const microsoftMode = computed(() => props.modelValue.mode === 'microsoft_graphrag')
const selectedMode = computed(() => MODES.find(item => item.key === props.modelValue.mode) || MODES[1])

async function loadStores() {
  const listed = await listGraphStores(tenant())
  stores.value = listed.items
  plannedEngines.value = listed.engines.filter(item => item.status === 'planned')
}

function draftBody() {
  return { name: draft.value.name.trim(), engine: 'neo4j', connection_config: {
    url: draft.value.url.trim(), username: draft.value.username.trim(), password: draft.value.password,
    database: draft.value.database.trim() || 'neo4j' } }
}

async function testDraft() {
  draftBusy.value = true
  try {
    const result = await testGraphStore(tenant(), draftBody())
    if (result.ok) MessagePlugin.success('连接成功')
    else MessagePlugin.error(result.message || '连接失败')
  } catch (error) { MessagePlugin.error((error as Error)?.message || '连接失败') } finally { draftBusy.value = false }
}

async function saveDraft() {
  if (!draft.value.name.trim() || !draft.value.url.trim()) { MessagePlugin.warning('请填写名称和地址'); return }
  draftBusy.value = true
  try {
    const created: any = await createGraphStore(tenant(), draftBody())
    await loadStores()
    patch({ store: created.id })
    registering.value = false
    draft.value = { name: '', url: '', username: 'neo4j', password: '', database: 'neo4j' }
    MessagePlugin.success('已登记')
  } catch (error) { MessagePlugin.error((error as Error)?.message || '登记失败') } finally { draftBusy.value = false }
}

onMounted(async () => {
  if (!microsoftMode.value) {
    try { await loadStores() } catch { stores.value = [] }
  }
})

const typesText = (value: string[]) => value.join('、')
const parseTypes = (text: string) => text.split(/[、,，\n]/).map(item => item.trim()).filter(Boolean)
</script>

<template>
  <div class="kb-graph-config">
    <div v-if="!microsoftMode" class="section-header">
      <h2>知识图谱 <CapabilityBadge group="indexing" capability="graph" /></h2>
      <p class="section-description">
        从文档抽取实体与关系，检索时补充关联信息。构建使用创建者的对话模型，文档变化后自动重建（只对新增文本调用模型）。
      </p>
    </div>

    <t-alert v-if="!microsoftMode" theme="info"
      message="构建方式决定抽取与检索算法；图存储决定图数据保存在哪里。Neo4j 是图数据库，不是构建算法，可与任意构建方式组合。" />

    <div v-if="!microsoftMode" class="setting-row">
      <label>图谱构建方式</label>
      <t-radio-group :value="modelValue.mode" :disabled="disabled" @change="(v: string) => patch({ mode: v })">
        <t-radio v-for="item in MODES" :key="item.key" :value="item.key"
          :disabled="!capabilities.available('graph_mode', item.key)">
          {{ item.label }}<CapabilityBadge group="graph_mode" :capability="item.key" />
        </t-radio>
      </t-radio-group>
      <p class="mode-desc">{{ selectedMode.desc }}</p>
    </div>

    <div v-if="!microsoftMode" class="setting-row">
      <label>图存储</label>
      <t-select :value="modelValue.store" :disabled="disabled" style="max-width: 320px" @change="(v: string) => patch({ store: v })">
        <t-option v-for="item in stores" :key="item.id" :value="item.id" :label="item.name">
          {{ item.name }}<CapabilityBadge group="graph_store" :capability="item.engine" />
        </t-option>
        <t-option v-for="item in plannedEngines" :key="item.engine" :value="item.engine" :label="item.name" disabled>
          {{ item.name }}<CapabilityBadge group="graph_store" :capability="item.engine" />
        </t-option>
      </t-select>
      <p class="muted">内置图存储无需额外服务；Neo4j 是外部图数据库，适合已有 Neo4j 或需要独立运维与可视化的环境。连接信息加密保存。
        <t-link theme="primary" @click="registering = true">登记 Neo4j</t-link></p>
      <t-dialog v-model:visible="registering" header="登记 Neo4j 图存储" :confirm-btn="{ content: '保存', loading: draftBusy }"
        @confirm="saveDraft">
        <t-form label-align="top">
          <t-form-item label="名称"><t-input v-model="draft.name" /></t-form-item>
          <t-form-item label="地址（HTTP）"><t-input v-model="draft.url" placeholder="http://host:7474" /></t-form-item>
          <t-form-item label="用户名"><t-input v-model="draft.username" /></t-form-item>
          <t-form-item label="密码"><t-input v-model="draft.password" type="password" /></t-form-item>
          <t-form-item label="数据库"><t-input v-model="draft.database" /></t-form-item>
          <t-button variant="outline" size="small" :loading="draftBusy" @click="testDraft">测试连接</t-button>
        </t-form>
      </t-dialog>
    </div>

    <div v-if="microsoftMode" class="setting-row">
      <p class="muted">索引产物 · Parquet</p>
      <p class="muted">向量存储 · LanceDB</p>
      <label>构建缓存</label>
      <t-select :value="modelValue.cache_type || 'json'" :disabled="disabled" style="max-width: 320px"
        @change="(value: string) => patch({ cache_type: value })">
        <t-option value="json" label="本地 JSON" />
        <t-option value="memory" label="内存" />
        <t-option value="none" label="关闭" />
      </t-select>
    </div>
    <div v-if="microsoftMode" class="setting-row">
      <label>产物语言</label>
      <t-select :value="modelValue.language || 'Chinese'" :disabled="disabled" style="max-width: 320px"
        @change="(value: string) => patch({ language: value })">
        <t-option value="Chinese" label="简体中文" />
        <t-option value="English" label="English" />
      </t-select>
      <p class="muted">实体描述、关系描述和社区报告使用该语言；修改后需重新构建。</p>
    </div>
    <div v-if="microsoftMode" class="setting-row">
      <label>构建内部并发</label>
      <t-input-number :value="modelValue.concurrent_requests || 0" :min="0" :max="32" :step="1" :decimal-places="0"
        :disabled="disabled" style="max-width: 320px"
        @change="(value: number | undefined) => patch({ concurrent_requests: value ?? 0 })">
        <template #suffix>请求</template>
      </t-input-number>
      <p class="muted">单个 GraphRAG 构建内部同时调用模型的上限；0 使用部署默认值 [knowledge].graph_concurrent_requests。</p>
    </div>
    <div v-if="microsoftMode" class="setting-row">
      <label>抽取批次大小</label>
      <t-input-number :value="modelValue.batch_size ?? 100" :min="1" :max="1000" :step="10" :decimal-places="0"
        :disabled="disabled" style="max-width: 320px"
        @change="(value: number | undefined) => patch({ batch_size: value ?? 100 })">
        <template #suffix>分段</template>
      </t-input-number>
      <p class="muted">每个批次包含的原始分段数。批次全部成功才写入缓存；失败后下次从该批重试，未变化的批次直接复用。</p>
    </div>
    <div v-if="microsoftMode" class="setting-row">
      <label>单次输出上限</label>
      <t-input-number :value="modelValue.max_tokens ?? 8192" :min="256" :max="65536" :step="1024" :decimal-places="0"
        :disabled="disabled" style="max-width: 320px"
        @change="(value: number | undefined) => patch({ max_tokens: value ?? 8192 })">
        <template #suffix>tokens</template>
      </t-input-number>
      <p class="muted">单次实体/关系抽取调用的最大输出 token，默认 8192。推理模型请先关闭或降低思考强度；仅在关闭推理后仍被截断时再提高。</p>
    </div>

    <div v-if="!microsoftMode" class="setting-row setting-row--section">
      <h3>抽取设置</h3>
      <p class="muted">构建方式与图存储已确定抽取结果如何生成、保存在哪里；以下参数控制抽取内容和模型。</p>
    </div>

    <div class="setting-row">
      <label>抽取模型</label>
      <t-select :value="modelValue.model_id" :disabled="disabled" placeholder="选择对话模型" style="max-width: 320px"
        @change="(v: string) => patch({ model_id: v })">
        <t-option v-for="m in models" :key="m.id" :value="m.id" :label="m.name" />
      </t-select>
    </div>

    <div class="setting-row">
      <label>实体类型</label>
      <t-textarea :value="typesText(modelValue.entity_types)" :disabled="disabled" :autosize="{ minRows: 1, maxRows: 3 }"
        placeholder="用顿号分隔，如：组织、人物、产品；留空则由模型决定"
        @change="(v: string) => patch({ entity_types: parseTypes(v) })" />
    </div>
    <div v-if="!microsoftMode" class="setting-row">
      <label>关系类型</label>
      <t-textarea :value="typesText(modelValue.relation_types)" :disabled="disabled" :autosize="{ minRows: 1, maxRows: 3 }"
        placeholder="用顿号分隔，如：任职、持股、供应；留空则由模型决定"
        @change="(v: string) => patch({ relation_types: parseTypes(v) })" />
    </div>
    <div v-if="!microsoftMode" class="setting-row">
      <label>补充说明</label>
      <t-textarea :value="modelValue.instructions" :disabled="disabled" :maxlength="4000" :autosize="{ minRows: 2, maxRows: 6 }"
        placeholder="对抽取的额外要求，例如只关注公司之间的股权关系"
        @change="(v: string) => patch({ instructions: v })" />
    </div>

  </div>
</template>

<style scoped>
.kb-graph-config { display: flex; flex-direction: column; gap: 16px; }
.setting-row { display: flex; flex-direction: column; gap: 6px; }
.setting-row > label { font-weight: 500; }
.mode-desc { margin: 0; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); line-height: 1.5; }
.setting-row--section { padding-top: 4px; border-top: 1px solid var(--td-component-stroke); }
.setting-row--section h3 { margin: 0; font-size: var(--app-text-base); }
.setting-row--section .muted { margin: 0; }
.muted { color: var(--td-text-color-secondary); }
</style>
