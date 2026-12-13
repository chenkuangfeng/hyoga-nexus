<script setup lang="ts">
/** 企业后台 Job 监控：列表、详情与取消；服务端逐请求鉴权，前端只做展示过滤。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { cancelEnterpriseJob, getEnterpriseJob, listEnterpriseJobs,
  type EnterpriseBackgroundJob, type EnterpriseBackgroundJobDetail } from '@nexus-web/core/api/enterprise-jobs'
import { useEnterpriseContext } from '../../stores/context'
import { BACKGROUND_JOB_KINDS, jobKindKey } from './jobKinds'

const { t } = useI18n()
const auth = useAuthStore(), context = useEnterpriseContext()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.ready && (auth.currentTenantRole === 'owner' || auth.currentTenantRole === 'admin'))
const rows = ref<EnterpriseBackgroundJob[]>([]), total = ref(0), offset = ref(0), limit = ref(50)
const state = ref(''), kind = ref(''), lane = ref('')
const loading = ref(false), ready = ref(false), error = ref(''), busy = ref('')
const selected = ref<EnterpriseBackgroundJobDetail | null>(null), detailLoading = ref(false)
let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

const states = computed(() => ['pending', 'running', 'succeeded', 'failed', 'cancelled'].map(value => ({ value, label: t(`adminJobs.states.${value}`) })))
const kindOptions = computed(() => BACKGROUND_JOB_KINDS.map(item => ({
  value: item.kind,
  label: t(`adminJobs.kindLabels.${item.key}`),
  description: t(`adminJobs.kindDescriptions.${item.key}`),
})))
const lanes = ['knowledge', 'wiki', 'graph', 'memory', 'maintenance', 'delivery', 'automation']

function jobKindLabel(kind: string) { return t(`adminJobs.kindLabels.${jobKindKey(kind)}`) }
function jobKindDescription(kind: string) { return t(`adminJobs.kindDescriptions.${jobKindKey(kind)}`, { kind }) }

function message(reason: unknown) {
  return reason && typeof reason === 'object' && 'message' in reason && typeof reason.message === 'string'
    ? reason.message : t('adminJobs.loadFailed')
}
function invalidate() {
  epoch++; confirmation?.hide(); confirmation = undefined
  rows.value = []; total.value = 0; offset.value = 0; loading.value = false; ready.value = false
  error.value = ''; busy.value = ''; selected.value = null; detailLoading.value = false
}
function scoped(request: number, scope: string, user: string, revision: number) {
  return request === epoch && scope === tenant.value && user === String(auth.user?.id || '') && revision === context.revision
}
async function load() {
  if (!canManage.value || !tenant.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  loading.value = true; error.value = ''; ready.value = false
  try {
    const page = await listEnterpriseJobs(scope, {
      state: state.value, kind: kind.value, lane: lane.value, offset: offset.value, limit: limit.value,
    })
    if (!scoped(request, scope, user, revision)) return
    rows.value = page.items; total.value = page.total; ready.value = true
  } catch (reason) {
    if (scoped(request, scope, user, revision)) error.value = message(reason)
  } finally {
    if (scoped(request, scope, user, revision)) loading.value = false
  }
}
function applyFilters() { offset.value = 0; void load() }
function page(delta: number) {
  const next = offset.value + delta * limit.value
  if (next < 0 || next >= total.value) return
  offset.value = next; void load()
}
async function inspect(row: EnterpriseBackgroundJob) {
  if (detailLoading.value || !tenant.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  detailLoading.value = true; error.value = ''
  try {
    const detail = await getEnterpriseJob(scope, row.id)
    if (scoped(request, scope, user, revision)) selected.value = detail
  } catch (reason) {
    if (scoped(request, scope, user, revision)) error.value = message(reason)
  } finally {
    if (request === epoch) detailLoading.value = false
  }
}
function confirmCancel(row: EnterpriseBackgroundJob) {
  if (!row.can_cancel || busy.value || confirmation) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('adminJobs.cancelTitle'), body: t('adminJobs.cancelConfirm', { kind: jobKindLabel(row.kind) }), theme: 'warning',
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (!scoped(request, scope, user, revision)) return
      busy.value = row.id; error.value = ''
      try {
        const updated = await cancelEnterpriseJob(scope, row.id)
        if (!scoped(request, scope, user, revision)) return
        rows.value = rows.value.map(item => item.id === updated.id ? updated : item)
        if (selected.value?.id === updated.id) selected.value = updated
        MessagePlugin.success(t('adminJobs.cancelRequested'))
      } catch (reason) {
        if (scoped(request, scope, user, revision)) error.value = message(reason)
      } finally {
        if (request === epoch) busy.value = ''
      }
    },
    onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
function time(value: string | null) { return value ? new Date(value).toLocaleString() : '—' }
function stateTheme(value: string) {
  return ({ succeeded: 'success', running: 'primary', pending: 'warning', failed: 'danger', cancelled: 'default' } as Record<string, string>)[value] || 'default'
}
watch(() => `${tenant.value}:${auth.user?.id || ''}:${auth.currentTenantRole || ''}:${context.revision}:${canManage.value}`,
  () => { invalidate(); void load() }, { immediate: true })
onBeforeUnmount(invalidate)
</script>

<template>
  <section class="jobs-page">
    <header class="section-header">
      <div><h2>{{ t('adminJobs.title') }}</h2><p>{{ t('adminJobs.description') }}</p></div>
      <t-button variant="outline" :loading="loading" :disabled="!canManage" @click="load">{{ t('connectionUi.refresh') }}</t-button>
    </header>
    <t-alert v-if="!canManage" theme="info" :message="t('adminJobs.denied')" />
    <template v-else>
      <div class="job-filters">
        <t-select v-model="state" :placeholder="t('adminJobs.state')" clearable :options="states" @change="applyFilters" />
        <t-select v-model="kind" class="kind-filter" :placeholder="t('adminJobs.kindPlaceholder')" clearable filterable
          :options="kindOptions" @change="applyFilters">
          <template #option="{ option }">
            <div class="kind-option"><span>{{ option.label }}</span><small>{{ option.description }}</small></div>
          </template>
        </t-select>
        <t-select v-model="lane" :placeholder="t('adminJobs.lane')" clearable :options="lanes.map(value => ({ value, label: value }))" @change="applyFilters" />
        <t-button theme="primary" :loading="loading" @click="applyFilters">{{ t('adminJobs.filter') }}</t-button>
      </div>
      <t-alert v-if="error" theme="error" :message="error" />
      <t-loading :loading="loading || detailLoading">
        <div v-if="ready" class="job-table-shell">
          <table class="job-table">
            <thead><tr>
              <th>{{ t('adminJobs.kind') }}</th><th>{{ t('adminJobs.lane') }}</th><th>{{ t('adminJobs.state') }}</th>
              <th>{{ t('adminJobs.resource') }}</th><th>{{ t('adminJobs.attempts') }}</th><th>{{ t('adminJobs.created') }}</th>
              <th>{{ t('adminJobs.finished') }}</th><th>{{ t('adminJobs.error') }}</th><th>{{ t('adminJobs.actions') }}</th>
            </tr></thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td class="kind-cell"><strong>{{ jobKindLabel(row.kind) }}</strong><small>{{ jobKindDescription(row.kind) }}</small>
                  <small class="job-id"><code>{{ row.id }}</code></small></td>
                <td>{{ row.lane }}</td>
                <td><t-tag :theme="stateTheme(row.state)" variant="light">{{ t(`adminJobs.states.${row.state}`, row.state) }}</t-tag>
                  <small v-if="row.cancellation_requested_at">{{ t('adminJobs.cancelling') }}</small></td>
                <td><code v-if="row.resource_id">{{ row.resource_kind }}:{{ row.resource_id }}</code><span v-else>—</span></td>
                <td>{{ row.attempts }}/{{ row.max_attempts }}</td>
                <td>{{ time(row.created_at) }}</td><td>{{ time(row.finished_at) }}</td>
                <td class="error-cell" :title="row.last_error || ''">{{ row.last_error || '—' }}</td>
                <td class="actions"><t-button variant="text" :disabled="detailLoading" @click="inspect(row)">{{ t('adminJobs.details') }}</t-button>
                  <t-button v-if="row.can_cancel" theme="danger" variant="text" :loading="busy === row.id" @click="confirmCancel(row)">{{ t('adminJobs.cancel') }}</t-button></td>
              </tr>
              <tr v-if="!rows.length"><td colspan="9" class="empty">{{ t('adminJobs.empty') }}</td></tr>
            </tbody>
          </table>
        </div>
        <div v-if="ready && total" class="pager">
          <span>{{ t('adminJobs.range', { start: offset + 1, end: Math.min(offset + limit, total), total }) }}</span>
          <div><t-button variant="outline" size="small" :disabled="offset === 0 || loading" @click="page(-1)">{{ t('adminJobs.previous') }}</t-button>
            <t-button variant="outline" size="small" :disabled="offset + limit >= total || loading" @click="page(1)">{{ t('adminJobs.next') }}</t-button></div>
        </div>
      </t-loading>
    </template>
    <t-dialog :visible="!!selected" :header="t('adminJobs.detailTitle')" :footer="false" width="760px" @close="selected = null">
      <div v-if="selected" class="job-detail">
        <dl>
          <dt>{{ t('adminJobs.kind') }}</dt><dd><strong>{{ jobKindLabel(selected.kind) }}</strong><small><code>{{ selected.kind }}</code></small></dd>
          <dt>{{ t('adminJobs.kindDescription') }}</dt><dd>{{ jobKindDescription(selected.kind) }}</dd>
          <dt>{{ t('adminJobs.id') }}</dt><dd><code>{{ selected.id }}</code></dd>
          <dt>{{ t('adminJobs.state') }}</dt><dd>{{ selected.state }}</dd>
          <dt>{{ t('adminJobs.runAt') }}</dt><dd>{{ time(selected.run_at) }}</dd>
          <dt>{{ t('adminJobs.started') }}</dt><dd>{{ time(selected.started_at) }}</dd>
          <dt>{{ t('adminJobs.heartbeat') }}</dt><dd>{{ time(selected.heartbeat_at) }}</dd>
          <dt>{{ t('adminJobs.dedupe') }}</dt><dd><code>{{ selected.dedupe_key || '—' }}</code></dd>
          <dt>{{ t('adminJobs.error') }}</dt><dd class="error-cell">{{ selected.last_error || '—' }}</dd>
        </dl>
        <h4>{{ t('adminJobs.payload') }}</h4>
        <pre>{{ JSON.stringify(selected.payload, null, 2) }}</pre>
      </div>
    </t-dialog>
  </section>
</template>

<style scoped>
.jobs-page { width: 100%; min-width: 0; }
.job-filters { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 16px 0; }
.job-filters :deep(.t-select__wrap), .job-filters :deep(.t-input__wrap) { width: 180px; }
.job-filters .kind-filter { width: 280px; }
.job-filters .kind-filter :deep(.t-select__wrap) { width: 100%; }
.kind-option { display: flex; flex-direction: column; gap: 2px; padding: 3px 0; }
.kind-option small { color: var(--td-text-color-secondary); font-size: 12px; line-height: 1.35; white-space: normal; }
.job-table-shell { overflow-x: auto; max-width: 100%; }
.job-table { width: 100%; min-width: 1040px; border-collapse: collapse; text-align: left; }
.job-table th, .job-table td { padding: 11px 12px; border-bottom: 1px solid var(--td-component-stroke); vertical-align: top; }
.job-table th { background: var(--td-bg-color-secondarycontainer); font-weight: 500; white-space: nowrap; }
.job-table td small { display: block; margin-top: 4px; color: var(--td-text-color-secondary); overflow-wrap: anywhere; }
.job-table .kind-cell { min-width: 240px; max-width: 320px; }
.job-table code { overflow-wrap: anywhere; }
.error-cell { max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.actions { white-space: nowrap; }
.empty { text-align: center; color: var(--td-text-color-secondary); padding: 32px 12px !important; }
.pager { display: flex; justify-content: space-between; gap: 12px; align-items: center; margin-top: 16px; color: var(--td-text-color-secondary); }
.pager > div { display: flex; gap: 8px; }
.job-detail dl { display: grid; grid-template-columns: 130px minmax(0, 1fr); gap: 10px 16px; margin: 0 0 20px; }
.job-detail dt { color: var(--td-text-color-secondary); }
.job-detail dd { margin: 0; overflow-wrap: anywhere; }
.job-detail pre { max-height: 45vh; overflow: auto; padding: 14px; background: var(--td-bg-color-secondarycontainer); white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 720px) { .job-filters :deep(.t-select__wrap), .job-filters :deep(.t-input__wrap) { width: 100%; } .pager { flex-direction: column; align-items: flex-start; } }
</style>
