<script setup lang="ts">
/** 企业 IM 管理：共享原版四步配置与 Nexus 个人连接审核。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import IMConnectionManager from '@nexus-web/core/components/IMConnectionManager.vue'
import { listEnterpriseChannels, reviewEnterpriseChannel, type AgentChannel } from '@nexus-web/core/api/enterprise-connections'
import { useEnterpriseContext } from '../../stores/context'
const auth = useAuthStore(), context = useEnterpriseContext(), route = useRoute(), { t } = useI18n()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.can('enterprise_agents:manage'))
const agent = computed(() => typeof route.query.agent === 'string' ? route.query.agent : '')
const reviews = ref<AgentChannel[]>([]), error = ref(''), busy = ref(false), rejecting = ref<AgentChannel | null>(null), note = ref('')
let epoch = 0
async function loadReviews() {
  const current = ++epoch; reviews.value = []; error.value = ''
  if (!tenant.value || !canManage.value) return
  try { const rows = await listEnterpriseChannels(tenant.value, 'pending_review'); if (current === epoch) reviews.value = rows }
  catch (reason) { if (current === epoch) error.value = reason instanceof Error ? reason.message : t('connectionUi.failed') }
}
async function review(row: AgentChannel, approve: boolean) {
  if (busy.value || !canManage.value || !approve && !note.value.trim()) return
  const current = epoch; busy.value = true
  try { await reviewEnterpriseChannel(tenant.value, row.id, {approve, note: approve ? '' : note.value}); if (current === epoch) { rejecting.value = null; note.value = ''; await loadReviews() } }
  catch (reason) { if (current === epoch) error.value = reason instanceof Error ? reason.message : t('connectionUi.failed') }
  finally { busy.value = false }
}
watch([tenant, canManage, () => auth.user?.id], loadReviews, {immediate: true})
onBeforeUnmount(() => { epoch++ })
</script>
<template>
  <t-alert v-if="!canManage" theme="warning" :message="t('enterpriseNav.noPermission')" />
  <section v-else class="enterprise-im">
    <header class="section-header"><div><h2>{{ t('integrations.tabs.im') }}</h2><p>{{ t('integrations.enterpriseIMDescription') }}</p></div></header>
    <IMConnectionManager v-if="tenant" :tenant-id="tenant" :agent-id="agent" scope="enterprise" />
    <t-alert v-if="error" theme="error" :message="error" />
    <section v-if="reviews.length" class="channel-reviews"><h3>{{ t('adminChannels.status.pending_review') }}</h3>
      <article v-for="row in reviews" :key="row.id"><span>{{ row.name }} · {{ row.kind }}</span><t-button :disabled="busy" @click="review(row, true)">{{ t('adminChannels.approve') }}</t-button><t-button :disabled="busy" variant="outline" @click="rejecting = row">{{ t('adminChannels.reject') }}</t-button></article>
    </section>
    <t-dialog :visible="!!rejecting" :header="t('adminChannels.rejectTitle')" :confirm-loading="busy" :confirm-btn="{content: t('adminChannels.reject'), disabled: !note.trim()}" @confirm="rejecting && review(rejecting, false)" @close="rejecting = null; note = ''"><t-textarea v-model="note" :maxlength="500" :aria-label="t('adminChannels.reason')" /></t-dialog>
  </section>
</template>
<style scoped>
.enterprise-im { display: grid; gap: 24px; }
.channel-reviews article { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; padding: 12px 0; }
</style>
