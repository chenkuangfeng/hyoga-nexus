<script setup lang="ts">
/** Six space defaults; async results are fenced when switching space or losing permission. */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { getSpaceRuntimeSettings, saveSpaceRuntimeSettings, type SpaceRuntimeSettings } from '@nexus-web/core/api/runtime-settings'
import { vNumberInputLabel } from '@nexus-web/core/directives/numberInputLabel'
import { runtimeDisplayValue, runtimeStoredValue } from '@nexus-web/core/utils/runtimeBudgetUnits'
import { invalidRuntimeFields } from './runtimeSettingsValidation'
const { t } = useI18n(), auth = useAuthStore()
const tenantId = computed(() => String(auth.effectiveTenantId || ''))
const allowed = computed(() => !!tenantId.value && ['owner', 'admin'].includes(auth.currentTenantRole || ''))
const settings = ref<SpaceRuntimeSettings | null>(null), loading = ref(false), saving = ref(false), failure = ref('')
let sequence = 0
const errors = computed(() => settings.value ? invalidRuntimeFields(settings.value) : new Set<string>())
async function load() {
  const current = ++sequence, tenant = tenantId.value
  loading.value = false; saving.value = false; failure.value = ''; settings.value = null
  if (!allowed.value) return
  loading.value = true
  try {
    const result = await getSpaceRuntimeSettings(tenant)
    if (current === sequence && tenant === tenantId.value && allowed.value) settings.value = result
  } catch { if (current === sequence) failure.value = t('runtimeSettings.spaceFailed') }
  finally { if (current === sequence) loading.value = false }
}
function setDefault(group: 'budgets' | 'behavior', name: string, value: unknown) {
  if (settings.value) settings.value.defaults[group][name] = runtimeStoredValue(name, value) ?? Number.NaN
}
async function save() {
  if (!allowed.value || !settings.value || errors.value.size || saving.value) return
  saving.value = true; failure.value = ''
  const current = sequence, tenant = tenantId.value
  try {
    const defaults = { budgets: { ...settings.value.defaults.budgets }, behavior: { ...settings.value.defaults.behavior } }
    const result = await saveSpaceRuntimeSettings(tenant, defaults, settings.value.version)
    if (current === sequence && tenant === tenantId.value && allowed.value) {
      settings.value = result; MessagePlugin.success(t('runtimeSettings.spaceSaved'))
    }
  } catch (error: unknown) {
    if (current !== sequence) return
    const details = error as { $httpStatus?: number; response?: { status?: number } } | null
    const status = details?.$httpStatus ?? details?.response?.status
    failure.value = t(status === 409 ? 'runtimeSettings.conflict' : 'runtimeSettings.saveFailed')
  } finally { if (current === sequence) saving.value = false }
}
onMounted(() => { void load() })
watch([tenantId, allowed], () => { void load() }, { flush: 'sync' })
onBeforeUnmount(() => { sequence++ })
</script>
<template>
  <section class="runtime-settings">
    <header class="section-header"><div><h2>{{ t('runtimeSettings.spaceTitle') }}</h2><p class="section-description">{{ t('runtimeSettings.spaceDescription') }}</p></div></header>
    <t-alert v-if="!allowed" theme="warning" :message="t('runtimeSettings.spaceDenied')" />
    <template v-else>
      <p class="policy-hint">{{ t('runtimeSettings.spacePriority') }}</p>
      <t-alert v-if="failure" theme="error" role="alert" :message="failure" />
      <t-loading v-if="loading" :text="t('runtimeSettings.loading')" />
      <form v-if="settings" @submit.prevent="save">
        <fieldset :disabled="saving">
          <section v-for="group in (['budgets', 'behavior'] as const)" :key="group" class="settings-group">
            <div v-for="field in settings.fields[group]" :key="field.name" class="setting-row">
              <div class="setting-info"><label :for="`default-${field.name}`">{{ t(`runtimeSettings.fields.${field.name}`) }}</label>
                <p :id="`hint-${field.name}`" class="desc">{{ t(`runtimeSettings.help.${field.name}`) }}</p>
              </div>
              <div class="setting-control">
                <t-input-number :value="runtimeDisplayValue(field.name, settings.defaults[group][field.name])" @change="setDefault(group, field.name, $event)" :min="runtimeDisplayValue(field.name, field.min)" :max="runtimeDisplayValue(field.name, field.max)"
                  :step="1" :decimal-places="field.integer ? 0 : 2" :disabled="saving"
                  :status="errors.has(`${group}.${field.name}`) ? 'error' : 'default'"
                  v-number-input-label="{ id: `default-${field.name}`, describedBy: `hint-${field.name}`, label: t(`runtimeSettings.fields.${field.name}`), invalid: errors.has(`${group}.${field.name}`) }" />
                <p v-if="errors.has(`${group}.${field.name}`)" class="field-error" role="alert">{{ t('runtimeSettings.invalid') }}</p>
              </div>
            </div>
          </section>
        </fieldset>
        <div class="actions"><t-button theme="primary" type="submit" :loading="saving" :disabled="errors.size > 0">{{ t('runtimeSettings.save') }}</t-button>
          <t-button variant="outline" :disabled="saving" @click="load">{{ t('runtimeSettings.reload') }}</t-button></div>
      </form>
      <t-button v-else-if="!loading" @click="load">{{ t('runtimeSettings.reload') }}</t-button>
    </template>
  </section>
</template>
<style scoped lang="less">
@import (reference) '@nexus-web/core/styles/settings-section.less';
.runtime-settings { width: 100%; min-width: 0; }
.section-header { .settings-section-header(); }
fieldset { border: 0; padding: 0; margin: 0; min-width: 0; }
.settings-group { margin: 24px 0; }
.setting-row { .setting-row(); gap: 24px; }
.setting-info { .setting-info(); }
.setting-control { .setting-control(); display: flex; flex-wrap: wrap; gap: 12px; }
.number-control { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.number-control :deep(.t-input-number) { width: 180px; max-width: 100%; }
.policy-hint, .number-control > span, .number-control > label { color: var(--td-text-color-secondary); font-size: 14px; line-height: 1.6; }
.field-error { color: var(--td-error-color); flex-basis: 100%; font-size: 13px; }
.actions { display: flex; flex-wrap: wrap; gap: 12px; padding: 16px 0; }
@media(max-width: 800px) { .setting-row { flex-direction: column; align-items: stretch; } .setting-control { width: 100%; } }
</style>
