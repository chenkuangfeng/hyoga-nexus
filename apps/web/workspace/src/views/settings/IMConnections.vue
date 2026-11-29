<script setup lang="ts">
/** 个人 IM 入口：从有使用权的已发布智能体中选择，复用渠道绑定面板。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { listNexusAgents, type NexusAgent } from '@nexus-web/core/api/nexus-agents'
import IMChannelPanel from '@nexus-web/core/components/IMChannelPanel.vue'
const auth = useAuthStore(), { locale } = useI18n()
const zh = computed(() => locale.value.startsWith('zh'))
const tenantId = computed(() => String(auth.effectiveTenantId || ''))
const agents = ref<NexusAgent[]>([]), selected = ref(''), loading = ref(false), error = ref('')
const agent = computed(() => agents.value.find(row => row.id === selected.value))
let epoch = 0
async function load() {
  const current = ++epoch
  agents.value = []; selected.value = ''; error.value = ''
  if (!tenantId.value) return
  loading.value = true
  try {
    const rows = await listNexusAgents(tenantId.value)
    if (current === epoch) {
      agents.value = rows.filter(row => row.tenant_id === tenantId.value && row.status === 'published' && row.published_version_id)
      selected.value = agents.value[0]?.id || ''
    }
  } catch (reason) { if (current === epoch) error.value = reason instanceof Error ? reason.message : 'Loading failed' }
  finally { if (current === epoch) loading.value = false }
}
watch([tenantId, () => auth.user?.id], load, { immediate: true })
onBeforeUnmount(() => { epoch++ })
</script>
<template>
  <section class="my-im">
    <h2>{{ zh ? '我的 IM 连接' : 'My IM connections' }}</h2>
    <p>{{ zh ? '选择智能体并绑定本人的聊天账号。聊天记录可在工作台查看和继续。' : 'Choose an agent and bind your account. View and continue the same conversations in the workspace.' }}</p>
    <t-alert v-if="error" theme="error" :message="error" /><t-button v-if="error" @click="load">{{ zh ? '重试' : 'Retry' }}</t-button>
    <t-loading :loading="loading">
      <t-form layout="vertical"><t-form-item :label="zh ? '智能体' : 'Agent'"><t-select v-model="selected" filterable :options="agents.map(row => ({label: row.name, value: row.id}))" /></t-form-item></t-form>
      <p v-if="!loading && !agents.length">{{ zh ? '暂无可使用的已发布智能体，请联系管理员。' : 'No published agent is available. Contact your administrator.' }}</p>
      <IMChannelPanel v-if="agent" :tenant-id="tenantId" :agent-id="agent.id" :ownership="agent.ownership || 'personal'" personal-only />
    </t-loading>
  </section>
</template>
<style scoped>
.my-im { display: grid; gap: 16px; min-width: 0; }
h2,p { margin: 0; }
</style>
