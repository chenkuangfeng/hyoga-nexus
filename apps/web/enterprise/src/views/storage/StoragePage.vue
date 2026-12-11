<script setup lang="ts">
/** 企业文件存储目录；卡片、抽屉与编辑限制严格对齐 WeKnora `StorageBackendSettings.vue`。 */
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

const rows = ref<EnterpriseStorageBackend[]>([]), providers = ref<string[]>([])
const ready = ref(false), loading = ref(false), busy = ref(false), testing = ref(false), error = ref('')
const editor = ref(false), editing = ref<EnterpriseStorageBackend | null>(null)
const name = ref(''), provider = ref('local'), root = ref('')
const lastTestOk = ref<boolean | null>(null)

const builtinRows = computed(() => rows.value.filter(row => row.builtin))
const userRows = computed(() => rows.value.filter(row => !row.builtin))
const orderedRows = computed(() => [...builtinRows.value, ...userRows.value])
const currentLogo = computed(() => provider.value ? resolveLogo(provider.value) : undefined)
const currentLogoStyle = computed<Record<string, string>>(() => {
  const logo = currentLogo.value
  return logo?.mode === 'mono' ? { '--logo-url': `url("${logo.url}")` } : {}
})
const drawerClass = computed(() => provider.value ? `storage-backend-drawer storage-backend-drawer--${provider.value}` : 'storage-backend-drawer')
const validForm = computed(() => {
  if (!name.value.trim()) return false
  if (editing.value) return true
  return providers.value.includes(provider.value) && Boolean(root.value.trim())
})
const canTestDraft = computed(() => providers.value.includes(provider.value) && Boolean(root.value.trim()))

let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

function invalid() {
  epoch++; confirmation?.hide(); confirmation = undefined
  rows.value = []; providers.value = []; ready.value = false; loading.value = false; busy.value = false
  editor.value = false; editing.value = null; testing.value = false; lastTestOk.value = null; error.value = ''
  name.value = ''; provider.value = 'local'; root.value = ''
}

async function load() {
  const current = ++epoch, scope = tenant.value
  rows.value = []; providers.value = []; ready.value = false; error.value = ''
  if (!scope || !canManage.value) return
  loading.value = true
  try {
    const [backendRows, providerRows] = await Promise.all([
      listEnterpriseStorageBackends(scope),
      listEnterpriseStorageProviders(scope),
    ])
    if (current === epoch) { rows.value = backendRows; providers.value = providerRows; ready.value = true }
  } catch { if (current === epoch) error.value = t('adminStorage.loadFailed') }
  finally { if (current === epoch) loading.value = false }
}

watch(() => `${tenant.value}:${auth.user?.id || ''}:${context.revision}:${canManage.value}`, () => { invalid(); void load() }, { immediate: true })
watch([name, provider, root], () => { lastTestOk.value = null })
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
function storageRoot(row: EnterpriseStorageBackend): string {
  const value = row.config?.root
  return typeof value === 'string' ? value : ''
}
function messageOf(value: unknown) {
  if (value && typeof value === 'object' && 'message' in value && typeof (value as { message?: unknown }).message === 'string') {
    return (value as { message: string }).message
  }
  return ''
}

function openCreate() {
  if (!ready.value || busy.value || !canManage.value) return
  editing.value = null; name.value = ''; provider.value = providers.value[0] || 'local'; root.value = ''
  lastTestOk.value = null; error.value = ''; editor.value = true
}
function openEdit(row: EnterpriseStorageBackend) {
  if (!ready.value || busy.value || !canManage.value || row.builtin || !rows.value.includes(row)) return
  editing.value = row; name.value = row.name; provider.value = row.provider; root.value = storageRoot(row)
  lastTestOk.value = null; error.value = ''; editor.value = true
}
function changeProvider(value: unknown) {
  if (editing.value || typeof value !== 'string' || !providers.value.includes(value)) return
  provider.value = value; root.value = ''; lastTestOk.value = null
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
    const result = await testEnterpriseStorageDraft(scope, { provider: provider.value, config: { root: root.value.trim() } })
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
        config: { root: root.value.trim() },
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
      </section>

      <section class="setting-drawer__section">
        <h4 class="setting-drawer__section-title">{{ t('settings.storageBackend.connectionSection') }}</h4>
        <div class="form-item">
          <label class="form-label required">{{ t('adminStorage.root') }}</label>
          <t-input v-model="root" :placeholder="t('adminStorage.rootPlaceholder')" :disabled="Boolean(editing) || busy || testing" clearable />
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
