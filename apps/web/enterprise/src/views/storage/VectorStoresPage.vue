<script setup lang="ts">
/** 企业向量库注册与连接测试；卡片、抽屉与编辑限制严格对齐 WeKnora `VectorStoreSettings.vue`。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { providerLogo } from '@nexus-web/core/utils/providerLogos'
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useEnterpriseContext } from '../../stores/context'
import {
  createEnterpriseVectorStore,
  deleteEnterpriseVectorStore,
  listEnterpriseVectorStores,
  listEnterpriseVectorTypes,
  testEnterpriseVectorDraft,
  updateEnterpriseVectorStore,
  type EnterpriseVectorStore,
  type VectorField,
  type VectorType,
} from '@nexus-web/core/api/enterprise-vector-stores'

type StoreAction = { content: string; value: 'edit' | 'delete'; theme?: 'error' }
type ReadonlyRow = { label: string; value: string }

const { t } = useI18n(), auth = useAuthStore(), context = useEnterpriseContext()
/** 沿用原版的官方 SVG / 单色 mask 与未知提供方字母回退。 */
const resolveLogo = (id: string) => providerLogo('vectorstore', id)
const badgeClass = (id: string) => ({
  'store-card__badge--logo': !!resolveLogo(id),
  'store-card__badge--color': resolveLogo(id)?.mode === 'color',
  'store-card__badge--mono': resolveLogo(id)?.mode === 'mono',
})
const badgeStyle = (id: string) => resolveLogo(id)?.mode === 'mono' ? { '--logo-url': `url("${resolveLogo(id)!.url}")` } : {}
const engineInitial = (id: string) => (id || '?').charAt(0).toUpperCase()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.can('enterprise_kbs:manage'))

const rows = ref<EnterpriseVectorStore[]>([]), types = ref<VectorType[]>([]), ready = ref(false), loading = ref(false), busy = ref(false), error = ref('')
const editor = ref(false), editing = ref<EnterpriseVectorStore | null>(null), name = ref(''), engine = ref(''), connection = ref<Record<string, unknown>>({}), index = ref<Record<string, unknown>>({})
const showAdvanced = ref(false), testing = ref(false), lastTestOk = ref<boolean | null>(null)
const selectedType = computed(() => types.value.find(row => row.type === engine.value))
const availableTypes = computed(() => types.value.filter(row => row.status === 'available'))
const plannedTypes = computed(() => types.value.filter(row => row.status === 'planned'))
const envRows = computed(() => rows.value.filter(row => row.builtin))
const userRows = computed(() => rows.value.filter(row => !row.builtin))
const orderedRows = computed(() => [...envRows.value, ...userRows.value])
const drawerLogo = computed(() => engine.value ? resolveLogo(engine.value) : undefined)
const drawerLogoStyle = computed<Record<string, string>>(() => {
  const logo = drawerLogo.value
  const style: Record<string, string> = {}
  if (logo?.mode === 'mono') style['--logo-url'] = `url("${logo.url}")`
  return style
})
const drawerClass = computed(() => engine.value ? `vectorstore-drawer vectorstore-drawer--${engine.value}` : 'vectorstore-drawer')

let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

function invalid() {
  epoch++; confirmation?.hide(); confirmation = undefined
  rows.value = []; types.value = []; ready.value = false; loading.value = false; busy.value = false
  editor.value = false; editing.value = null; showAdvanced.value = false; testing.value = false; lastTestOk.value = null
  error.value = ''
}

async function load() {
  const current = ++epoch, scope = tenant.value
  rows.value = []; types.value = []; ready.value = false; error.value = ''
  if (!scope || !canManage.value) return
  loading.value = true
  try {
    const [storeRows, typeRows] = await Promise.all([listEnterpriseVectorStores(scope), listEnterpriseVectorTypes(scope)])
    if (current === epoch) { rows.value = storeRows; types.value = typeRows; ready.value = true }
  } catch { if (current === epoch) error.value = t('adminVector.loadFailed') }
  finally { if (current === epoch) loading.value = false }
}

watch(() => `${tenant.value}:${auth.user?.id || ''}:${context.revision}:${canManage.value}`, () => { invalid(); void load() }, { immediate: true })
watch([engine, connection], () => { lastTestOk.value = null }, { deep: true })
onBeforeUnmount(invalid)

function isStoreCardClickable(row: EnterpriseVectorStore) { return canManage.value && !row.builtin }
function storeActionsFor(row: EnterpriseVectorStore): StoreAction[] {
  if (!canManage.value || row.builtin) return []
  return [
    { content: t('adminVector.edit'), value: 'edit' },
    { content: t('adminVector.delete'), value: 'delete', theme: 'error' },
  ]
}
function onStoreCardClick(event: Event, row: EnterpriseVectorStore) {
  if (!isStoreCardClickable(row)) return
  if (event.type === 'keydown') {
    const key = (event as KeyboardEvent).key
    if (key !== 'Enter' && key !== ' ') return
    event.preventDefault()
  }
  if ((event.target as HTMLElement | null)?.closest('.store-card__actions')) return
  openEdit(row)
}
function handleAction(action: StoreAction, row: EnterpriseVectorStore) {
  if (action.value === 'edit') openEdit(row)
  else if (action.value === 'delete') remove(row)
}

/** 卡片副标题只显示主机与端口，不回显 DSN、查询串或密钥。 */
function storeEndpoint(row: EnterpriseVectorStore): string {
  const config = row.connection_config || {}
  const raw = [config.addr, config.url, config.dsn, config.host, config.endpoint].find(value => typeof value === 'string' && value.trim())
  if (typeof raw !== 'string') return ''
  try {
    const parsed = new URL(raw.includes('://') ? raw : `http://${raw}`)
    if (!parsed.hostname) return ''
    return parsed.port ? `${parsed.hostname}:${parsed.port}` : parsed.hostname
  } catch { return '' }
}

function hasValue(value: unknown) {
  return value !== undefined && value !== null && value !== '' && !(typeof value === 'string' && !value.trim())
}
function asText(value: unknown) { return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' ? String(value) : '' }
function asNumber(value: unknown) { return typeof value === 'number' && Number.isFinite(value) ? value : undefined }
function fieldLabel(field: VectorField) { return field.description || field.name }
function isReplicaField(field: VectorField) { return ['number_of_replicas', 'replication_factor', 'replica_number'].includes(field.name) }
function numberMax(field: VectorField) { return isReplicaField(field) ? 10 : 64 }
function setNumber(target: Record<string, unknown>, field: VectorField, value: unknown) {
  if (typeof value === 'number' && Number.isFinite(value)) target[field.name] = value
  else delete target[field.name]
}
function setText(target: Record<string, unknown>, field: VectorField, value: unknown) { target[field.name] = asText(value) }
function setBoolean(target: Record<string, unknown>, field: VectorField, value: unknown) { target[field.name] = value === true }

/** 新建只预填必填默认值与布尔默认值；其余字段用 placeholder 展示默认值。 */
function defaultConnection(fields: VectorField[]) {
  const out: Record<string, unknown> = {}
  for (const field of fields) {
    if (field.required && field.default !== undefined) out[field.name] = field.default
    else if (field.type === 'boolean') out[field.name] = field.default === true
  }
  return out
}
function openCreate() {
  if (!ready.value || busy.value || !canManage.value || !availableTypes.value.length) return
  editing.value = null; name.value = ''; engine.value = availableTypes.value[0].type
  connection.value = defaultConnection(selectedType.value?.connection_fields || [])
  index.value = {}; showAdvanced.value = false; lastTestOk.value = null; error.value = ''; editor.value = true
}
function openEdit(row: EnterpriseVectorStore) {
  if (!ready.value || busy.value || !canManage.value || row.builtin || !rows.value.includes(row)) return
  editing.value = row; name.value = row.name; engine.value = row.engine
  connection.value = { ...row.connection_config }; index.value = { ...row.index_config }
  showAdvanced.value = false; lastTestOk.value = null; error.value = ''; editor.value = true
}
function changeEngine(value: unknown) {
  if (editing.value || typeof value !== 'string' || !availableTypes.value.some(row => row.type === value)) return
  engine.value = value; connection.value = defaultConnection(selectedType.value?.connection_fields || [])
  index.value = {}; showAdvanced.value = false; lastTestOk.value = null
}
function closeEditor() { if (!busy.value && !testing.value) editor.value = false }

function connectionReady() {
  const type = selectedType.value
  if (!type) return false
  return type.connection_fields.filter(field => field.required).every(field => hasValue(connection.value[field.name]))
}
function canTestConnection() { return !editing.value && connectionReady() }
function validForm() {
  if (!name.value.trim()) return false
  if (editing.value) return true
  if (!selectedType.value || selectedType.value.status !== 'available') return false
  return connectionReady()
}

const readonlyConnectionRows = computed<ReadonlyRow[]>(() => {
  if (!editing.value) return []
  const type = selectedType.value
  if (!type) {
    return Object.entries(connection.value).filter(([, value]) => hasValue(value)).map(([key, value]) => ({ label: key, value: asText(value) }))
  }
  return type.connection_fields
    .filter(field => field.sensitive || Boolean(connection.value[field.name]))
    .map(field => ({ label: fieldLabel(field), value: field.sensitive ? '********' : asText(connection.value[field.name]) }))
})
const readonlyIndexRows = computed<ReadonlyRow[]>(() => {
  if (!editing.value) return []
  const type = selectedType.value
  if (!type) {
    return Object.entries(index.value).filter(([, value]) => hasValue(value)).map(([key, value]) => ({ label: key, value: asText(value) }))
  }
  return type.index_fields
    .filter(field => Boolean(index.value[field.name]))
    .map(field => ({ label: fieldLabel(field), value: asText(index.value[field.name]) }))
})
const readonlyEngineName = computed(() => selectedType.value?.display_name || editing.value?.engine || '')

function messageOf(value: unknown) {
  if (value && typeof value === 'object' && 'message' in value && typeof (value as { message?: unknown }).message === 'string') {
    return (value as { message: string }).message
  }
  return ''
}

async function save() {
  if (!canManage.value || !ready.value || busy.value || !editor.value || !validForm()) return
  const current = epoch, scope = tenant.value, target = editing.value?.id
  busy.value = true; error.value = ''
  try {
    if (target) {
      const result = await updateEnterpriseVectorStore(scope, target, { name: name.value.trim() })
      if (current !== epoch || !canManage.value) return
      rows.value = rows.value.map(row => row.id === target ? result : row)
    } else {
      const result = await createEnterpriseVectorStore(scope, {
        name: name.value.trim(),
        engine: engine.value,
        connection_config: { ...connection.value },
        index_config: showAdvanced.value ? { ...index.value } : {},
      })
      if (current !== epoch || !canManage.value) return
      rows.value = [...rows.value, result]
    }
    editor.value = false; editing.value = null
    MessagePlugin.success(t(target ? 'adminVector.updated' : 'adminVector.created'))
  } catch (reason) {
    if (current === epoch) error.value = messageOf(reason) || t('adminVector.saveFailed')
  } finally { if (current === epoch) busy.value = false }
}

async function testDraft() {
  if (!canManage.value || !ready.value || busy.value || testing.value || editing.value || !canTestConnection()) return
  const current = epoch, scope = tenant.value
  testing.value = true; error.value = ''; lastTestOk.value = null
  try {
    const result = await testEnterpriseVectorDraft(scope, {
      engine: engine.value,
      connection_config: { ...connection.value },
      ...(showAdvanced.value ? { index_config: { ...index.value } } : {}),
    })
    if (current !== epoch) return
    lastTestOk.value = result.ok
    if (result.ok) MessagePlugin.success(t('adminVector.testOk'))
    else { MessagePlugin.error(result.message || t('adminVector.testFailed')); error.value = result.message || t('adminVector.testFailed') }
  } catch (reason) {
    if (current !== epoch) return
    lastTestOk.value = false
    MessagePlugin.error(messageOf(reason) || t('adminVector.testFailed'))
  } finally { if (current === epoch) testing.value = false }
}

function remove(row: EnterpriseVectorStore) {
  if (!canManage.value || !ready.value || busy.value || row.builtin || confirmation) return
  const current = epoch, scope = tenant.value
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('adminVector.deleteTitle'),
    body: t('adminVector.deleteConfirm', { name: row.name }),
    theme: 'danger',
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (current !== epoch || !canManage.value || busy.value) return
      busy.value = true; error.value = ''
      try {
        await deleteEnterpriseVectorStore(scope, row.id)
        if (current !== epoch) return
        rows.value = rows.value.filter(item => item.id !== row.id)
        MessagePlugin.success(t('adminVector.deleted'))
      } catch { if (current === epoch) error.value = t('adminVector.deleteFailed') }
      finally { if (current === epoch) busy.value = false }
    },
    onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
</script>

<template>
  <section class="vector-page vectorstore-settings">
    <header class="section-header">
      <div><h2>{{ t('adminVector.title') }}</h2><p>{{ t('adminVector.description') }}</p></div>
      <div class="actions"><t-button variant="outline" :loading="loading" :disabled="busy" @click="load">{{ t('connectionUi.refresh') }}</t-button></div>
    </header>
    <t-alert v-if="!canManage" theme="info" :message="t('adminConsole.denied')" />
    <template v-else>
      <t-alert theme="info" :message="t('adminVector.scopeHint')" />
      <t-alert v-if="error" theme="error" :message="error" />
      <div v-if="loading && !ready" class="loading-container"><t-loading size="small" /></div>
      <div v-else-if="ready" class="settings-group">
        <h3 class="list-section-title">{{ t('adminVector.storesTitle') }}</h3>
        <div class="store-grid">
          <div
            v-for="row in orderedRows"
            :key="row.id"
            class="store-card"
            :class="[`store-card--${row.engine}`, { 'store-card--env': row.builtin, 'store-card--clickable': isStoreCardClickable(row) }]"
            :role="isStoreCardClickable(row) ? 'button' : undefined"
            :tabindex="isStoreCardClickable(row) ? 0 : undefined"
            @click="onStoreCardClick($event, row)"
            @keydown.enter="onStoreCardClick($event, row)"
            @keydown.space.prevent="onStoreCardClick($event, row)"
          >
            <div class="store-card__main">
              <div class="store-card__badge" :class="badgeClass(row.engine)" :style="badgeStyle(row.engine)" :aria-label="row.engine">
                <img v-if="resolveLogo(row.engine)?.mode === 'color'" :src="resolveLogo(row.engine)!.url" :alt="row.engine" class="store-card__badge-img" />
                <template v-else-if="!resolveLogo(row.engine)">{{ engineInitial(row.engine) }}</template>
              </div>
              <div class="store-card__body">
                <div class="store-card__header">
                  <h3 class="store-card__title" :title="row.name">{{ row.name }}</h3>
                  <span v-if="row.builtin" class="store-card__pill">{{ t('adminVector.builtin') }}</span>
                  <div v-if="storeActionsFor(row).length" class="store-card__actions" @click.stop @keydown.stop>
                    <t-dropdown :options="storeActionsFor(row)" placement="bottom-right" attach="body" trigger="click" @click="(action: StoreAction) => handleAction(action, row)">
                      <t-button variant="text" shape="square" size="small" class="store-card__more" :disabled="busy" :aria-label="`${row.name} · ${t('adminVector.actions')}`"><t-icon name="ellipsis" /></t-button>
                    </t-dropdown>
                  </div>
                </div>
                <div class="store-card__subtitle">
                  <span class="store-card__type">{{ row.engine }}</span>
                  <template v-if="storeEndpoint(row)">
                    <span class="store-card__sep">·</span>
                    <span class="store-card__endpoint" :title="storeEndpoint(row)">{{ storeEndpoint(row) }}</span>
                  </template>
                </div>
              </div>
            </div>
          </div>
          <button type="button" class="store-card store-card--add" :disabled="busy || !availableTypes.length" @click="openCreate">
            <span class="store-card--add__icon" aria-hidden="true"><t-icon name="add" /></span>
            <span class="store-card--add__label">{{ t('adminVector.add') }}</span>
          </button>
        </div>
      </div>
      <section v-if="ready && plannedTypes.length" class="planned">
        <h3>{{ t('adminVector.planned') }}</h3>
        <p>{{ plannedTypes.map(row => row.display_name).join('、') }}</p>
      </section>

      <SettingDrawer
        v-model:visible="editor"
        :title="editing ? t('adminVector.edit') : t('adminVector.add')"
        :class="drawerClass"
        :confirm-loading="busy"
        :confirm-disabled="busy || testing || !validForm()"
        :cancel-disabled="busy || testing"
        @confirm="save"
        @cancel="closeEditor"
      >
        <template v-if="engine" #headerIcon>
          <img v-if="drawerLogo?.mode === 'color'" :src="drawerLogo.url" :alt="engine" class="header-icon__img" />
          <span v-else-if="drawerLogo?.mode === 'mono'" class="header-icon__mono" :style="drawerLogoStyle" />
          <span v-else class="header-icon__text">{{ engineInitial(engine) }}</span>
        </template>
        <template v-if="selectedType" #subtitle><span>{{ selectedType.display_name || engine }}</span></template>
        <template #footer-left>
          <t-button variant="outline" :loading="testing" :disabled="busy || !canTestConnection()" @click="testDraft">
            <template #icon>
              <t-icon v-if="!testing && lastTestOk === true" name="check-circle-filled" class="status-icon available" />
              <t-icon v-else-if="!testing && lastTestOk === false" name="close-circle-filled" class="status-icon unavailable" />
            </template>
            {{ testing ? t('adminVector.testing') : t('adminVector.test') }}
          </t-button>
        </template>

        <t-alert v-if="error" theme="error" :message="error" />
        <p v-if="selectedType && !selectedType.verified" class="form-desc form-desc--warn">{{ t('adminVector.unverified') }}</p>

        <section v-if="editing" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('adminVector.basicSection') }}</h4>
          <div class="inline-alert inline-alert--info">
            <t-icon name="info-circle-filled" class="inline-alert__icon" />
            <span class="inline-alert__text">{{ t('adminVector.immutableNotice') }}</span>
          </div>
          <div class="form-item">
            <label class="form-label required">{{ t('adminVector.name') }}</label>
            <t-input v-model="name" :maxlength="160" :disabled="busy" />
          </div>
          <div class="readonly-fields">
            <div class="readonly-row">
              <span class="readonly-label">{{ t('adminVector.engine') }}</span>
              <span class="readonly-value">{{ readonlyEngineName }}</span>
            </div>
            <div v-for="row in readonlyConnectionRows" :key="`rc-${row.label}`" class="readonly-row">
              <span class="readonly-label">{{ row.label }}</span>
              <span class="readonly-value">{{ row.value }}</span>
            </div>
            <div v-for="row in readonlyIndexRows" :key="`ri-${row.label}`" class="readonly-row">
              <span class="readonly-label">{{ row.label }}</span>
              <span class="readonly-value">{{ row.value }}</span>
            </div>
          </div>
        </section>

        <template v-else>
          <section class="setting-drawer__section">
            <h4 class="setting-drawer__section-title">{{ t('adminVector.basicSection') }}</h4>
            <div class="form-item">
              <label class="form-label required">{{ t('adminVector.engine') }}</label>
              <t-select :value="engine" :options="availableTypes.map(row => ({ label: row.display_name, value: row.type }))" :disabled="busy" @change="changeEngine" />
            </div>
            <div class="form-item">
              <label class="form-label required">{{ t('adminVector.name') }}</label>
              <t-input v-model="name" :maxlength="160" :disabled="busy" :placeholder="t('adminVector.namePlaceholder')" />
            </div>
          </section>

          <section v-if="selectedType" class="setting-drawer__section">
            <h4 class="setting-drawer__section-title">{{ t('adminVector.connection') }}</h4>
            <div v-for="field in selectedType.connection_fields" :key="`c-${field.name}`" class="form-item">
              <label class="form-label" :class="{ required: field.required }">{{ fieldLabel(field) }}</label>
              <template v-if="field.type === 'boolean'">
                <div class="vision-toggle">
                  <t-switch :value="connection[field.name] === true" :disabled="busy" @change="setBoolean(connection, field, $event)" />
                </div>
                <p v-if="field.name === 'insecure_skip_verify' && connection[field.name] === true" class="form-desc form-desc--warn">{{ t('adminVector.insecureSkipVerifyWarning') }}</p>
              </template>
              <t-input v-else-if="field.type === 'string' && field.sensitive" :value="asText(connection[field.name])" type="password" placeholder="********" :disabled="busy" @update:model-value="setText(connection, field, $event)">
                <template #prefix-icon><t-icon name="lock-on" /></template>
              </t-input>
              <t-input-number v-else-if="field.type === 'number'" :value="asNumber(connection[field.name])" :min="field.min" :disabled="busy" @change="setNumber(connection, field, $event)" />
              <t-input v-else :value="asText(connection[field.name])" :placeholder="field.default !== undefined ? String(field.default) : ''" :disabled="busy" @update:model-value="setText(connection, field, $event)" />
            </div>
            <p v-if="!selectedType.connection_fields.length" class="form-desc">{{ t('adminVector.noFields') }}</p>
          </section>

          <section v-if="selectedType?.index_fields?.length" class="setting-drawer__section">
            <h4 class="setting-drawer__section-title">{{ t('adminVector.advancedIndexConfig') }}</h4>
            <button type="button" class="advanced-toggle" @click="showAdvanced = !showAdvanced">
              <t-icon :name="showAdvanced ? 'chevron-down' : 'chevron-right'" />
              <span>{{ showAdvanced ? t('adminVector.collapse') : t('adminVector.expand') }}</span>
            </button>
            <template v-if="showAdvanced">
              <div v-for="field in selectedType.index_fields" :key="`i-${field.name}`" class="form-item">
                <label class="form-label">{{ fieldLabel(field) }}</label>
                <t-select v-if="field.enum?.length" :value="asText(index[field.name])" :disabled="busy" @change="index[field.name] = $event">
                  <t-option v-for="option in field.enum" :key="option" :value="option" :label="option" />
                </t-select>
                <t-input-number v-else-if="field.type === 'number'" :value="asNumber(index[field.name])" :min="field.min ?? 1" :max="numberMax(field)" :disabled="busy" @change="setNumber(index, field, $event)" />
                <t-input v-else :value="asText(index[field.name])" :placeholder="field.default !== undefined ? String(field.default) : ''" :maxlength="128" :disabled="busy" @update:model-value="setText(index, field, $event)" />
              </div>
            </template>
          </section>
        </template>
      </SettingDrawer>
    </template>
  </section>
</template>

<style scoped lang="less">
@import './VectorStoresPage.reference.less';
.vector-page { min-width: 0; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.planned { margin-top: 24px; }
.planned p { color: var(--td-text-color-secondary); }
</style>

<style lang="less">
.vectorstore-drawer .setting-drawer__header-icon:has(.header-icon__img) {
  background: var(--td-bg-color-container);
  box-shadow: inset 0 0 0 1px var(--td-component-stroke);
}
.vectorstore-drawer--qdrant .setting-drawer__header-icon { background: rgba(225, 38, 38, 0.12); color: #e12626; }
.vectorstore-drawer--milvus .setting-drawer__header-icon { background: rgba(0, 137, 255, 0.12); color: #0089ff; }
.vectorstore-drawer--elasticsearch .setting-drawer__header-icon { background: rgba(255, 153, 0, 0.12); color: #d97706; }
.vectorstore-drawer--postgres .setting-drawer__header-icon { background: rgba(0, 82, 217, 0.1); color: #0052d9; }
.vectorstore-drawer--sqlite .setting-drawer__header-icon { background: rgba(70, 70, 70, 0.1); color: #464646; }
</style>
