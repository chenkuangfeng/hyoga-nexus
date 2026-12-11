<script setup lang="ts">
/** 企业文件存储目录；卡片、抽屉与动态配置严格对齐 WeKnora `StorageBackendSettings.vue`。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { providerLogo } from '@nexus-web/core/utils/providerLogos'
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useEnterpriseContext } from '../../stores/context'
import {
  createEnterpriseStorageBackend,
  deleteEnterpriseStorageBackend,
  listEnterpriseStorageBackends,
  listEnterpriseStorageProviders,
  testEnterpriseStorageBackend,
  testEnterpriseStorageDraft,
  updateEnterpriseStorageBackend,
  type EnterpriseStorageBackend,
  type EnterpriseStorageField,
  type EnterpriseStorageProvider,
  type StorageFieldCondition,
} from '@nexus-web/core/api/enterprise-storage'

type StorageAction = { content: string; value: 'test' | 'edit' | 'delete'; theme?: 'error' }

const { t } = useI18n(), auth = useAuthStore(), context = useEnterpriseContext()
/** 沿用原版的官方 SVG / 单色 mask 与未知提供方字母回退。 */
const resolveLogo = (id: string) => providerLogo('storage', id)
const providerInitial = (id: string) => (id || '?').trim().charAt(0).toUpperCase() || '?'
const badgeClass = (id: string) => ({
  'backend-card__badge--logo': !!resolveLogo(id),
  'backend-card__badge--color': resolveLogo(id)?.mode === 'color',
  'backend-card__badge--mono': resolveLogo(id)?.mode === 'mono',
})
const badgeStyle = (id: string) => resolveLogo(id)?.mode === 'mono' ? { '--logo-url': `url("${resolveLogo(id)!.url}")` } : {}
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.can('enterprise_kbs:manage'))

const rows = ref<EnterpriseStorageBackend[]>([]), catalog = ref<EnterpriseStorageProvider[]>([])
const ready = ref(false), loading = ref(false), busy = ref(false), testing = ref(false), error = ref('')
const editor = ref(false), editing = ref<EnterpriseStorageBackend | null>(null)
const name = ref(''), provider = ref('local'), config = ref<Record<string, any>>({})
const lastTestOk = ref<boolean | null>(null)

const providers = computed(() => catalog.value.map(item => item.type))
const builtinRows = computed(() => rows.value.filter(row => row.builtin))
const userRows = computed(() => rows.value.filter(row => !row.builtin))
const orderedRows = computed(() => [...builtinRows.value, ...userRows.value])
const activeProvider = computed(() => catalog.value.find(item => item.type === provider.value))
const currentLogo = computed(() => provider.value ? resolveLogo(provider.value) : undefined)
const currentLogoStyle = computed((): Record<string, string> => {
  const logo = currentLogo.value
  if (!logo || logo.mode !== 'mono') return {}
  return { '--logo-url': `url("${logo.url}")` }
})
const drawerClass = computed(() => provider.value ? `storage-backend-drawer storage-backend-drawer--${provider.value}` : 'storage-backend-drawer')
const configDisabled = computed(() => Boolean(editing.value) || busy.value || testing.value)
const fields = computed(() => activeProvider.value?.fields || [])
const requiredConfigValid = computed(() => fields.value.every(field => !fieldVisible(field) || !fieldIsRequired(field) || hasValue(config.value[field.name])))
const validForm = computed(() => Boolean(name.value.trim()) && (Boolean(editing.value) || requiredConfigValid.value))
const canTestDraft = computed(() => requiredConfigValid.value)

let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

function hasValue(value: unknown): boolean {
  return value !== undefined && value !== null && (typeof value !== 'string' || Boolean(value.trim()))
}
function matches(conditions: StorageFieldCondition[]): boolean {
  return conditions.every(condition => 'equals' in condition
    ? config.value[condition.field] === condition.equals
    : config.value[condition.field] !== condition.not_equals)
}
function fieldVisible(field: EnterpriseStorageField): boolean {
  return matches(field.visible_when)
}
function fieldIsRequired(field: EnterpriseStorageField): boolean {
  return field.required && matches(field.required_when)
}
function groupFields(group: EnterpriseStorageField['group']): EnterpriseStorageField[] {
  return fields.value.filter(field => field.group === group && fieldVisible(field))
}
function setField(key: string, value: unknown) {
  config.value = { ...config.value, [key]: value }
}
function defaultConfig(type: string): Record<string, any> {
  const out: Record<string, any> = {}
  for (const field of catalog.value.find(item => item.type === type)?.fields || []) {
    if (field.default !== undefined) out[field.name] = field.default
  }
  if (type === 'minio' && out.mode === undefined) out.mode = 'remote'
  return out
}
function booleanHint(key: string): string {
  if (key === 'use_ssl') return t('settings.storageBackend.useSslDesc')
  if (key === 'force_path_style') return t('settings.storageBackend.forcePathStyleDesc')
  if (key === 'use_temp_bucket') return t('settings.storageBackend.useTempBucketDesc')
  return ''
}
function fieldPlaceholder(field: EnterpriseStorageField): string {
  if (field.name === 'endpoint') return provider.value === 'minio' ? 'storage.example.com:9000' : 'https://storage.example.com'
  if (field.name === 'path_prefix') return 'weknora/'
  if (field.name === 'access_key_id' || field.name === 'secret_access_key') return '***'
  if (field.name === 'temp_bucket_name') return t('settings.storageBackend.tempBucketPlaceholder')
  if (field.name === 'temp_region') return t('settings.storageBackend.tempRegionPlaceholder')
  return field.required ? '' : t('settings.storageBackend.optionalPlaceholder')
}
function optionLabel(field: EnterpriseStorageField, option: string): string {
  if (field.name === 'mode') return option === 'docker' ? t('settings.storageBackend.modeEnv') : t('settings.storageBackend.modeRemote')
  return option
}

function invalid() {
  epoch++; confirmation?.hide(); confirmation = undefined
  rows.value = []; catalog.value = []; ready.value = false; loading.value = false; busy.value = false
  editor.value = false; editing.value = null; testing.value = false; lastTestOk.value = null; error.value = ''
  name.value = ''; provider.value = 'local'; config.value = {}
}

async function load() {
  const current = ++epoch, scope = tenant.value
  rows.value = []; catalog.value = []; ready.value = false; error.value = ''
  if (!scope || !canManage.value) return
  loading.value = true
  try {
    const [backendRows, providerRows] = await Promise.all([
      listEnterpriseStorageBackends(scope),
      listEnterpriseStorageProviders(scope),
    ])
    if (current === epoch) { rows.value = backendRows; catalog.value = providerRows; ready.value = true }
  } catch { if (current === epoch) error.value = t('adminStorage.loadFailed') }
  finally { if (current === epoch) loading.value = false }
}

watch(() => `${tenant.value}:${auth.user?.id || ''}:${context.revision}:${canManage.value}`, () => { invalid(); void load() }, { immediate: true })
watch([name, provider, config], () => { lastTestOk.value = null }, { deep: true })
onBeforeUnmount(invalid)

function isCardClickable(row: EnterpriseStorageBackend) { return canManage.value && !row.builtin }
function actionsFor(row: EnterpriseStorageBackend): StorageAction[] {
  if (!canManage.value) return []
  const actions: StorageAction[] = [{ content: t('settings.storageBackend.testConnection'), value: 'test' }]
  if (!row.builtin) {
    actions.push({ content: t('settings.storageBackend.edit'), value: 'edit' })
    actions.push({ content: t('settings.storageBackend.delete'), value: 'delete', theme: 'error' })
  }
  return actions
}
function onCardClick(event: Event, row: EnterpriseStorageBackend) {
  if (!isCardClickable(row)) return
  if (event.type === 'keydown') {
    const key = (event as KeyboardEvent).key
    if (key !== 'Enter' && key !== ' ') return
    event.preventDefault()
  }
  if ((event.target as HTMLElement | null)?.closest('.backend-card__actions')) return
  openEdit(row)
}
function handleAction(action: StorageAction, row: EnterpriseStorageBackend) {
  if (action.value === 'test') void testSaved(row)
  else if (action.value === 'edit') openEdit(row)
  else if (action.value === 'delete') remove(row)
}

/** 卡片副标题沿用 WeKnora 元信息；本地存储显示文案而不是服务器目录。 */
function backendMeta(row: EnterpriseStorageBackend): string {
  const config = row.config || {}
  for (const key of ['endpoint', 'bucket_name', 'path_prefix']) {
    const value = config[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return t('settings.storageBackend.localStorage')
}
function messageOf(value: unknown) {
  if (value && typeof value === 'object' && 'message' in value && typeof (value as { message?: unknown }).message === 'string') {
    return (value as { message: string }).message
  }
  return ''
}

function openCreate() {
  if (!ready.value || busy.value || !canManage.value || !providers.value.length) return
  editing.value = null; name.value = ''; provider.value = providers.value[0] || 'local'; config.value = defaultConfig(provider.value)
  lastTestOk.value = null; error.value = ''; editor.value = true
}
function openEdit(row: EnterpriseStorageBackend) {
  if (!ready.value || busy.value || !canManage.value || row.builtin || !rows.value.includes(row)) return
  editing.value = row; name.value = row.name; provider.value = row.provider
  config.value = { ...defaultConfig(row.provider), ...(row.config || {}) }
  lastTestOk.value = null; error.value = ''; editor.value = true
}
function changeProvider(value: unknown) {
  if (editing.value || typeof value !== 'string' || !providers.value.includes(value)) return
  provider.value = value; config.value = defaultConfig(value); lastTestOk.value = null
}
function closeEditor() { if (!busy.value && !testing.value) editor.value = false }

async function testSaved(row: EnterpriseStorageBackend): Promise<boolean> {
  if (!canManage.value || busy.value || testing.value || !ready.value) return false
  const current = epoch, scope = tenant.value
  testing.value = true; error.value = ''
  try {
    const result = await testEnterpriseStorageBackend(scope, row.id)
    if (current !== epoch) return false
    if (result.ok) { MessagePlugin.success(t('settings.storageBackend.testSuccess')); return true }
    error.value = result.message || t('settings.storageBackend.testFailed'); MessagePlugin.error(error.value)
    return false
  } catch (reason) {
    if (current !== epoch) return false
    error.value = messageOf(reason) || t('settings.storageBackend.testFailed'); MessagePlugin.error(error.value)
    return false
  } finally { if (current === epoch) testing.value = false }
}

async function testDraft() {
  if (!canManage.value || busy.value || testing.value || !ready.value) return
  if (editing.value) { lastTestOk.value = await testSaved(editing.value); return }
  if (!canTestDraft.value) return
  const current = epoch, scope = tenant.value
  testing.value = true; error.value = ''; lastTestOk.value = null
  try {
    const result = await testEnterpriseStorageDraft(scope, { provider: provider.value, config: { ...config.value } })
    if (current !== epoch) return
    lastTestOk.value = result.ok
    if (result.ok) MessagePlugin.success(t('settings.storageBackend.testSuccess'))
    else { error.value = result.message || t('settings.storageBackend.testFailed'); MessagePlugin.error(error.value) }
  } catch (reason) {
    if (current !== epoch) return
    lastTestOk.value = false
    error.value = messageOf(reason) || t('settings.storageBackend.testFailed'); MessagePlugin.error(error.value)
  } finally { if (current === epoch) testing.value = false }
}

async function save() {
  if (!canManage.value || !ready.value || busy.value || testing.value || !editor.value || !validForm.value) {
    if (!name.value.trim()) MessagePlugin.warning(t('settings.storageBackend.nameRequired'))
    return
  }
  const current = epoch, scope = tenant.value, target = editing.value?.id
  busy.value = true; error.value = ''
  try {
    if (target) {
      const result = await updateEnterpriseStorageBackend(scope, target, { name: name.value.trim() })
      if (current !== epoch || !canManage.value) return
      rows.value = rows.value.map(row => row.id === target ? result : row)
    } else {
      const result = await createEnterpriseStorageBackend(scope, {
        name: name.value.trim(),
        provider: provider.value,
        config: { ...config.value },
      })
      if (current !== epoch || !canManage.value) return
      rows.value = [...rows.value, result]
    }
    editor.value = false; editing.value = null
    MessagePlugin.success(t('settings.storageBackend.saveSuccess'))
  } catch (reason) {
    if (current === epoch) error.value = messageOf(reason) || t('settings.storageBackend.saveFailed')
  } finally { if (current === epoch) busy.value = false }
}

function remove(row: EnterpriseStorageBackend) {
  if (!canManage.value || row.builtin || busy.value || testing.value || !ready.value || confirmation) return
  const current = epoch, scope = tenant.value
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('settings.storageBackend.deleteTitle'),
    body: t('settings.storageBackend.deleteConfirm', { name: row.name }),
    theme: 'danger',
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide(); confirmation = undefined
      if (current !== epoch || !canManage.value || busy.value) return
      busy.value = true; error.value = ''
      try {
        await deleteEnterpriseStorageBackend(scope, row.id)
        if (current !== epoch) return
        rows.value = rows.value.filter(item => item.id !== row.id)
        MessagePlugin.success(t('settings.storageBackend.deleted'))
      } catch { if (current === epoch) error.value = t('settings.storageBackend.deleteFailed') }
      finally { if (current === epoch) busy.value = false }
    },
    onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}
</script>

<template>
  <section class="storage-backend-settings">
    <header class="section-header"><div><h2>{{ t('settings.storage.title') }}</h2><p class="section-description">{{ t('adminStorage.description') }}</p></div></header>
    <t-alert v-if="!canManage" theme="info" :message="t('adminConsole.denied')" />
    <template v-else>
      <t-alert v-if="error" theme="error" :message="error" />
      <div v-if="loading && !ready" class="loading-container"><t-loading size="small" /></div>
      <t-loading v-else :loading="loading" size="small" class="backend-list-loading"><div v-if="ready" class="backend-grid">
        <article
          v-for="row in orderedRows"
          :key="row.id"
          class="backend-card"
          :class="[`backend-card--${row.provider}`, { 'backend-card--clickable': isCardClickable(row) }]"
          :role="isCardClickable(row) ? 'button' : undefined"
          :tabindex="isCardClickable(row) ? 0 : undefined"
          @click="onCardClick($event, row)"
          @keydown.enter="onCardClick($event, row)"
          @keydown.space.prevent="onCardClick($event, row)"
        >
          <span class="backend-card__badge" :class="badgeClass(row.provider)" :style="badgeStyle(row.provider)" :aria-label="row.provider">
            <img v-if="resolveLogo(row.provider)?.mode === 'color'" :src="resolveLogo(row.provider)!.url" :alt="row.provider" class="backend-card__badge-img" />
            <template v-else-if="!resolveLogo(row.provider)">{{ providerInitial(row.provider) }}</template>
          </span>
          <div class="backend-card__body">
            <div class="backend-card__header">
              <h3 class="backend-card__title">{{ row.name }}</h3>
              <t-tag v-if="row.builtin" theme="primary" variant="light" size="small">{{ t('adminStorage.builtin') }}</t-tag>
              <div v-if="actionsFor(row).length" class="backend-card__actions" @click.stop @keydown.stop>
                <t-dropdown :options="actionsFor(row)" placement="bottom-right" attach="body" trigger="click" @click="(action: StorageAction) => handleAction(action, row)">
                  <t-button class="backend-card__action-btn" variant="text" shape="square" size="small" :disabled="busy || testing" :aria-label="`${row.name} · ${t('adminStorage.actions')}`"><t-icon name="ellipsis" /></t-button>
                </t-dropdown>
              </div>
            </div>
            <p class="backend-card__subtitle"><span>{{ row.provider.toUpperCase() }}</span><span class="backend-card__sep">·</span><span class="backend-card__meta">{{ backendMeta(row) }}</span></p>
          </div>
        </article>
        <button type="button" class="backend-card backend-card--add" :disabled="busy || testing || !providers.length" @click="openCreate">
          <span class="backend-card--add__icon" aria-hidden="true"><t-icon name="add" /></span>
          <span class="backend-card--add__label">{{ t('settings.storageBackend.add') }}</span>
        </button>
      </div></t-loading>
    </template>

    <SettingDrawer
      v-model:visible="editor"
      :title="editing ? t('settings.storageBackend.editTitle') : t('settings.storageBackend.createTitle')"
      :class="drawerClass"
      :confirm-loading="busy"
      :confirm-disabled="busy || testing || !validForm"
      :cancel-disabled="busy || testing"
      @confirm="save"
      @cancel="closeEditor"
    >
      <template v-if="provider" #headerIcon>
        <img v-if="currentLogo?.mode === 'color'" :src="currentLogo.url" :alt="provider" class="header-icon__img" />
        <span v-else-if="currentLogo?.mode === 'mono'" class="header-icon__mono" :style="currentLogoStyle" />
        <span v-else class="header-icon__text">{{ providerInitial(provider) }}</span>
      </template>
      <template #footer-left>
        <t-button variant="outline" :loading="testing" :disabled="busy || (!editing && !canTestDraft)" @click="testDraft">
          <template #icon>
            <t-icon v-if="!testing && lastTestOk === true" name="check-circle-filled" class="status-icon available" />
            <t-icon v-else-if="!testing && lastTestOk === false" name="close-circle-filled" class="status-icon unavailable" />
          </template>
          {{ t('settings.storageBackend.testConnection') }}
        </t-button>
      </template>

      <t-alert v-if="error" theme="error" :message="error" />

      <section class="setting-drawer__section">
        <h4 class="setting-drawer__section-title">{{ t('settings.storageBackend.basicSection') }}</h4>
        <div class="form-item">
          <label class="form-label required">{{ t('settings.storageBackend.nameLabel') }}</label>
          <t-input v-model="name" :maxlength="160" :placeholder="t('settings.storageBackend.namePlaceholder')" :disabled="busy || testing" clearable />
        </div>
        <div class="form-item">
          <label class="form-label required">{{ t('settings.storageBackend.providerLabel') }}</label>
          <t-select :value="provider" :options="providers.map(item => ({ label: item.toUpperCase(), value: item }))" :disabled="Boolean(editing) || busy || testing" @change="changeProvider" />
        </div>
        <div v-for="field in groupFields('basic')" :key="field.name" class="form-item">
          <label class="form-label" :class="{ required: fieldIsRequired(field) }">{{ field.description }}</label>
          <div v-if="field.name === 'mode' && field.type === 'select'" class="source-options" role="radiogroup">
            <button
              v-for="option in field.options || []"
              :key="option"
              type="button"
              class="source-option"
              :class="{ 'is-active': config[field.name] === option }"
              :disabled="configDisabled"
              @click="setField(field.name, option)"
            >
              <t-icon :name="option === 'docker' ? 'server' : 'cloud'" class="source-option__icon" />
              <span class="source-option__label">{{ optionLabel(field, option) }}</span>
            </button>
          </div>
          <t-select
            v-else-if="field.type === 'select'"
            :value="config[field.name]"
            :options="(field.options || []).map(option => ({ label: option, value: option }))"
            :disabled="configDisabled"
            @change="(value: any) => setField(field.name, value)"
          />
        </div>
      </section>

      <section class="setting-drawer__section">
        <h4 class="setting-drawer__section-title">{{ t('settings.storageBackend.connectionSection') }}</h4>
        <div v-for="field in groupFields('connection')" :key="field.name" class="form-item">
          <label class="form-label" :class="{ required: fieldIsRequired(field) }">{{ field.description }}</label>
          <t-input
            :value="config[field.name]"
            :type="field.sensitive ? 'password' : 'text'"
            :placeholder="fieldPlaceholder(field)"
            :disabled="configDisabled"
            clearable
            @change="(value: any) => setField(field.name, value)"
          >
            <template v-if="field.sensitive" #prefix-icon><t-icon name="lock-on" /></template>
          </t-input>
        </div>
      </section>

      <section class="setting-drawer__section">
        <h4 class="setting-drawer__section-title">{{ t('settings.storageBackend.advancedSection') }}</h4>
        <div v-for="field in groupFields('advanced')" :key="field.name" class="form-item">
          <label v-if="field.type !== 'boolean'" class="form-label" :class="{ required: fieldIsRequired(field) }">{{ field.description }}</label>
          <div v-if="field.type === 'boolean'" class="vision-toggle">
            <t-switch :value="Boolean(config[field.name])" :disabled="configDisabled" @change="(value: any) => setField(field.name, Boolean(value))" />
            <span class="form-desc form-desc--inline">{{ booleanHint(field.name) || field.description }}</span>
          </div>
          <t-input
            v-else
            :value="config[field.name]"
            :placeholder="fieldPlaceholder(field)"
            :disabled="configDisabled"
            clearable
            @change="(value: any) => setField(field.name, value)"
          />
        </div>
      </section>
    </SettingDrawer>
  </section>
</template>

<style scoped lang="less">
@import './StoragePage.reference.less';
.loading-container { display: flex; justify-content: center; padding: 32px 0; }
</style>

<style lang="less">
.storage-backend-drawer .setting-drawer__header-icon:has(.header-icon__img) {
  background: var(--td-bg-color-container);
  box-shadow: inset 0 0 0 1px var(--td-component-stroke);
}
.storage-backend-drawer--local .setting-drawer__header-icon { background: rgba(70, 70, 70, 0.1); color: #464646; }
</style>
