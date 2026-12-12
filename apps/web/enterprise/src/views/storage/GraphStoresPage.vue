<script setup lang="ts">
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
/** 企业图存储目录；当前已实现的外部提供方为未验证的 Neo4j。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useEnterpriseContext } from '../../stores/context'
import { createEnterpriseGraphStore, deleteEnterpriseGraphStore, listEnterpriseGraphStores, testEnterpriseGraphDraft, testEnterpriseGraphStore, type EnterpriseGraphStore, type GraphStoreEngine } from '@nexus-web/core/api/enterprise-graph-stores'

const { t } = useI18n(), auth = useAuthStore(), context = useEnterpriseContext()
const tenant = computed(() => String(auth.effectiveTenantId || '')), canManage = computed(() => context.can('enterprise_kbs:manage'))
const rows = ref<EnterpriseGraphStore[]>([]), engines = ref<GraphStoreEngine[]>([]), ready = ref(false), loading = ref(false), busy = ref(false), testing = ref(false), error = ref('')
const editor = ref(false), name = ref(''), url = ref(''), username = ref('neo4j'), password = ref(''), database = ref('neo4j')
const engine = ref('neo4j')
const available = computed(() => engines.value.filter(row => row.engine === 'neo4j' && row.status === 'available' && !row.builtin))
const engineOptions = computed(() => available.value.map(row => ({ label: row.name, value: row.engine })))
let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined
function clearDraft() { editor.value = false; name.value = ''; url.value = ''; username.value = 'neo4j'; password.value = ''; database.value = 'neo4j' }
function invalidate() { epoch++; confirmation?.hide(); confirmation = undefined; rows.value = []; engines.value = []; ready.value = false; loading.value = false; busy.value = false; testing.value = false; clearDraft(); error.value = '' }
async function load() {
  const current = ++epoch, scope = tenant.value; rows.value = []; engines.value = []; ready.value = false; error.value = ''
  if (!scope || !canManage.value) return
  loading.value = true
  try { const response = await listEnterpriseGraphStores(scope); if (current === epoch) { rows.value = response.items; engines.value = response.engines; ready.value = true } }
  catch { if (current === epoch) error.value = t('adminGraph.loadFailed') }
  finally { if (current === epoch) loading.value = false }
}
watch(() => `${tenant.value}:${auth.user?.id || ''}:${context.revision}:${canManage.value}`, () => { invalidate(); void load() }, { immediate: true })
onBeforeUnmount(invalidate)
function openCreate() { if (!ready.value || busy.value || !canManage.value || !available.value.length) return
  name.value = ''; engine.value = available.value[0].engine; url.value = ''; username.value = 'neo4j'; password.value = ''; database.value = 'neo4j'; error.value = ''; editor.value = true }
function payload() { return { name: name.value.trim(), engine: engine.value, connection_config: { url: url.value.trim(), username: username.value.trim(), password: password.value, database: database.value.trim() || 'neo4j' } } }
function valid() { return available.value.some(row => row.engine === engine.value) && !!name.value.trim() && !!url.value.trim() && !!username.value.trim() && !!password.value }
async function save() {
  if (!canManage.value || !ready.value || busy.value || testing.value || !valid()) return
  const current = epoch, scope = tenant.value; busy.value = true; error.value = ''
  try { const result = await createEnterpriseGraphStore(scope, payload()); if (current !== epoch || !canManage.value) return
    rows.value = [...rows.value, result]; clearDraft(); MessagePlugin.success(t('adminGraph.created'))
  } catch { if (current === epoch) error.value = t('adminGraph.saveFailed') }
  finally { if (current === epoch) busy.value = false }
}
async function testDraft() {
  if (!canManage.value || !ready.value || busy.value || testing.value || !valid()) return
  const current = epoch, scope = tenant.value; testing.value = true; error.value = ''
  try { const result = await testEnterpriseGraphDraft(scope, payload()); if (current !== epoch) return
    if (result.ok) MessagePlugin.success(t('adminGraph.testOk')); else error.value = result.message || t('adminGraph.testFailed')
  } catch { if (current === epoch) error.value = t('adminGraph.testFailed') }
  finally { if (current === epoch) testing.value = false }
}
async function testSaved(row: EnterpriseGraphStore) {
  if (!canManage.value || !ready.value || busy.value) return
  const current = epoch, scope = tenant.value; busy.value = true; error.value = ''
  try { const result = await testEnterpriseGraphStore(scope, row.id); if (current !== epoch) return
    if (result.ok) MessagePlugin.success(t('adminGraph.testOk')); else error.value = result.message || t('adminGraph.testFailed')
  } catch { if (current === epoch) error.value = t('adminGraph.testFailed') }
  finally { if (current === epoch) busy.value = false }
}
function remove(row: EnterpriseGraphStore) {
  if (!canManage.value || !ready.value || busy.value || row.builtin || confirmation) return
  const current = epoch, scope = tenant.value; let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({ header: t('adminGraph.deleteTitle'), body: t('adminGraph.deleteConfirm', { name: row.name }), theme: 'danger', onConfirm: async () => {
    if (confirmation !== dialog) return; dialog.hide(); confirmation = undefined
    if (current !== epoch || !canManage.value || busy.value) return
    busy.value = true; error.value = ''
    try { await deleteEnterpriseGraphStore(scope, row.id); if (current !== epoch) return
      rows.value = rows.value.filter(item => item.id !== row.id); MessagePlugin.success(t('adminGraph.deleted'))
    } catch { if (current === epoch) error.value = t('adminGraph.deleteFailed') }
    finally { if (current === epoch) busy.value = false }
  }, onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined } })
  confirmation = dialog
}
</script>

<template>
  <section class="graph-page">
    <header class="section-header"><div><h2>{{ t('adminGraph.title') }}</h2><p>{{ t('adminGraph.description') }}</p></div><div class="actions"><t-button theme="primary" :disabled="!ready || busy || !available.length" @click="openCreate"><t-icon name="add" />{{ t('adminGraph.add') }}</t-button><t-button variant="outline" :loading="loading" :disabled="busy" @click="load">{{ t('connectionUi.refresh') }}</t-button></div></header>
    <t-alert v-if="!canManage" theme="info" :message="t('adminConsole.denied')" />
    <template v-else>
      <t-alert theme="info" :message="t('adminGraph.scopeHint')" />
      <t-alert v-if="error" theme="error" :message="error" />
      <t-loading :loading="loading"><div v-if="ready" class="graph-grid"><article v-for="row in rows" :key="row.id" class="graph-provider-card"><header><span class="graph-icon"><t-icon name="chart-bubble" /></span><h3>{{ row.name }}</h3><t-tag>{{ row.engine }}</t-tag></header><p>{{ t(row.builtin ? 'adminGraph.builtin' : 'adminGraph.custom') }}</p><footer><t-button variant="text" :disabled="busy" @click="testSaved(row)">{{ t('adminGraph.test') }}</t-button><t-button v-if="!row.builtin" variant="text" theme="danger" :disabled="busy" @click="remove(row)">{{ t('adminGraph.delete') }}</t-button></footer></article>
        <button v-if="available.length" type="button" class="graph-provider-card graph-provider-card--add" :disabled="busy" @click="openCreate">
          <span class="graph-add-icon" aria-hidden="true"><t-icon name="add" /></span>{{ t('adminGraph.add') }}
        </button>
      </div><t-empty v-if="ready && !rows.length && !available.length" :description="t('adminGraph.empty')" /></t-loading>
      <SettingDrawer
        :visible="editor"
        :title="t('adminGraph.register')"
        :confirm-loading="busy"
        :confirm-disabled="busy || testing || !valid()"
        :cancel-disabled="busy || testing"
        @update:visible="(value: boolean) => { if (!value && !busy && !testing) clearDraft() }"
        @confirm="save"
        @cancel="clearDraft"
      >
        <template #footer-left>
          <t-button variant="outline" :loading="testing" :disabled="busy || testing || !valid()" @click="testDraft">
            {{ t('adminGraph.testDraft') }}
          </t-button>
        </template>
        <t-alert v-if="error" theme="error" :message="error" />
        <section class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('adminVector.basicSection') }}</h4>
          <div class="fields">
            <label>{{ t('adminGraph.name') }}<t-input v-model="name" :maxlength="160" :disabled="busy || testing" /></label>
            <label>{{ t('adminGraph.engine') }}<t-select v-model="engine" :options="engineOptions" :disabled="busy || testing" /></label>
          </div>
        </section>
        <section class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('adminVector.connection') }}</h4>
          <div class="fields">
            <label>{{ t('adminGraph.url') }}<t-input v-model="url" placeholder="http://host:7474" :disabled="busy || testing" /></label>
            <label>{{ t('adminGraph.username') }}<t-input v-model="username" :disabled="busy || testing" /></label>
            <label>{{ t('adminGraph.password') }}<t-input v-model="password" type="password" :disabled="busy || testing" /></label>
            <label>{{ t('adminGraph.database') }}<t-input v-model="database" :disabled="busy || testing" /></label>
          </div>
          <p class="connection-hint">{{ t('adminGraph.formHint') }}</p>
        </section>
      </SettingDrawer>
    </template>
  </section>
</template>

<style scoped lang="less">
@import (reference) '@nexus-web/core/styles/provider-card.less';
.graph-grid { display: grid; grid-template-columns: repeat(auto-fill,minmax(min(100%,320px),1fr)); gap: 12px; }
.graph-provider-card { .provider-card(); display: block; }
.graph-provider-card--add { .provider-card-add(); width: 100%; display: flex; }
.graph-add-icon { .provider-card-badge(32px, var(--app-radius-md)); background: var(--td-brand-color-light); color: var(--td-brand-color); }
.graph-provider-card header, .graph-provider-card footer { display: flex; align-items: center; gap: 8px; padding: 16px; flex-wrap: wrap; }
.graph-provider-card h3 { margin: 0; flex: 1; }
.graph-provider-card p { padding: 0 16px; color: var(--td-text-color-secondary); }
.graph-page { min-width: 0; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); gap: 16px; }
.fields label { display: grid; gap: 8px; min-width: 0; }
.connection-hint { color: var(--td-text-color-secondary); }
</style>
