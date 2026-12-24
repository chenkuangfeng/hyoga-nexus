<script setup lang="ts">
/** 对话页产物范围：本会话复用父级数据，全部按服务端授权分页读取。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { listArtifactLibrary, type ArtifactLibraryItem } from '@nexus-web/core/api/artifacts'
import RunArtifactCards from './RunArtifactCards.vue'

const props = defineProps<{ items: ArtifactLibraryItem[]; loading: boolean; error: boolean; initial?: "session" | "all"; focusId?: string; noSession?: boolean }>()
const emit = defineEmits<{ retry: [] }>()
const { t } = useI18n()
const scope = ref<'session' | 'all'>(props.initial || 'session')
const page = ref(1)
const allItems = ref<ArtifactLibraryItem[]>([])
const total = ref(0)
const allLoading = ref(false)
const allError = ref(false)
let request = 0
const visibleItems = computed(() => scope.value === 'session' ? props.items : allItems.value)
const busy = computed(() => scope.value === 'session' ? props.loading : allLoading.value)
const failed = computed(() => scope.value === 'session' ? props.error : allError.value)

/** 每次查询使之前的响应失效；翻页失败时不展示上一页文件。 */
async function loadAll() {
  const id = ++request
  allLoading.value = true
  allError.value = false
  allItems.value = []
  try {
    const result = await listArtifactLibrary({ page: page.value, pageSize: 30 })
    if (id !== request) return
    allItems.value = result.data
    total.value = result.total
  } catch {
    if (id === request) allError.value = true
  } finally {
    if (id === request) allLoading.value = false
  }
}
function retry() {
  if (scope.value === 'session') emit('retry')
  else void loadAll()
}
watch([scope, page], () => {
  if (scope.value === 'all') void loadAll()
  else { request++; allLoading.value = false }
}, { immediate: true })
onBeforeUnmount(() => { request++ })
</script>

<template>
  <div class="nexus-artifact-panel">
    <div v-if="!noSession" class="artifact-filters">
      <div class="artifact-scope" role="group" :aria-label="t('chat.sandbox.artifactScope')">
        <button type="button" :aria-pressed="scope === 'session'" @click="scope = 'session'">{{ t('chat.sandbox.artifactsSession') }}</button>
        <button type="button" :aria-pressed="scope === 'all'" @click="scope = 'all'">{{ t('chat.sandbox.artifactsAll') }}</button>
      </div>
    </div>
    <slot v-if="scope === 'session'" />
    <t-loading :loading="busy">
      <t-alert v-if="failed" theme="error" :message="t('consoleLayout.artifactFailed')">
        <template #operation><t-button variant="text" @click="retry">{{ t('common.retry') }}</t-button></template>
      </t-alert>
      <RunArtifactCards v-else-if="visibleItems.length" :key="`${scope}:${page}`" :items="visibleItems" sidebar :focus-id="focusId">
        <template #actions="{item}"><slot name="actions" :item="item" /></template>
      </RunArtifactCards>
      <t-empty v-else-if="!busy" :description="t('consoleLayout.artifactEmpty')" />
    </t-loading>
    <t-pagination v-if="scope === 'all' && total > 30" v-model="page" :total="total" :page-size="30" :show-page-size="false" size="small" simple />
  </div>
</template>

<style scoped lang="less">
@import '@/components/css/artifact-filter-tabs.less';
.nexus-artifact-panel { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.artifact-filters { display: flex; padding: 16px 12px 12px; }
.artifact-scope { .artifact-filter-tabs(); }
</style>
