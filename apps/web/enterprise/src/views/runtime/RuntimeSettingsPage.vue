<script setup lang="ts">
/** Platform settings use the existing settings-row layout; all writes are atomic and versioned. */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { getRuntimeSettings, saveRuntimeSettings, type RuntimeSettings } from '@nexus-web/core/api/runtime-settings'
import { vNumberInputLabel } from '@nexus-web/core/directives/numberInputLabel'
import { runtimeDisplayValue, runtimeStoredValue } from '@nexus-web/core/utils/runtimeBudgetUnits'
import { invalidRuntimeFields } from './runtimeSettingsValidation'
const { t } = useI18n(), auth = useAuthStore()
const settings = ref<RuntimeSettings | null>(null), loading = ref(false), saving = ref(false), failure = ref('')
let sequence = 0
const errors = computed(() => settings.value ? invalidRuntimeFields(settings.value) : new Set<string>())
async function load() {
  const current = ++sequence
  loading.value = true; failure.value = ''; settings.value = null
  try { const result = await getRuntimeSettings(); if (current === sequence) settings.value = result }
  catch { if (current === sequence) failure.value = t('runtimeSettings.failed') }
  finally { if (current === sequence) loading.value = false }
}
function setCap(name: string, value: unknown) {
  if (!settings.value) return
  const stored = runtimeStoredValue(name, value)
  if (stored !== undefined) settings.value.hard_limits[name] = stored
  else delete settings.value.hard_limits[name]
}
function setDefault(group: 'budgets' | 'behavior', name: string, value: unknown) {
  if (settings.value) settings.value.defaults[group][name] = runtimeStoredValue(name, value) ?? Number.NaN
}
async function save() {
  if (!settings.value || errors.value.size || saving.value) return
  saving.value = true; failure.value = ''
  const current = sequence
  try {
    const result = await saveRuntimeSettings(settings.value)
    if (current === sequence) { settings.value = result; MessagePlugin.success(t('runtimeSettings.saved')) }
  } catch (error: unknown) {
    if (current !== sequence) return
    const details = typeof error === 'object' && error !== null
      ? error as { $httpStatus?: number; status?: number; response?: { status?: number } } : undefined
    const status = details?.$httpStatus ?? details?.status ?? details?.response?.status
    failure.value = t(status === 409 ? 'runtimeSettings.conflict' : status === 422 || status === 400 ? 'runtimeSettings.invalid' : 'runtimeSettings.saveFailed')
  } finally { if (current === sequence) saving.value = false }
}
onMounted(() => { if (auth.user?.is_platform_admin) void load() })
onBeforeUnmount(() => { sequence++ })
</script>
<template>
  <section class="runtime-settings">
    <header class="section-header"><div><h2>{{ t('runtimeSettings.title') }}</h2><p class="section-description">{{ t('runtimeSettings.description') }}</p></div></header>
    <t-alert v-if="!auth.user?.is_platform_admin" theme="warning" :message="t('runtimeSettings.denied')" />
    <template v-else>
      <p class="policy-hint">{{ t('runtimeSettings.priority') }}</p>
      <t-alert v-if="failure" theme="error" role="alert" :message="failure" />
      <t-loading v-if="loading" :text="t('runtimeSettings.loading')" />
      <form v-if="settings" @submit.prevent="save">
        <fieldset :disabled="saving">
          <section v-for="group in (['budgets', 'behavior'] as const)" :key="group" class="settings-group">
            <h3>{{ t(`runtimeSettings.${group}`) }}</h3>
            <p v-if="group === 'budgets'" class="policy-hint">{{ t('runtimeSettings.hardLimitHint') }}</p>
            <div v-for="field in settings.fields[group]" :key="field.name" class="setting-row">
              <div class="setting-info"><label :for="`default-${field.name}`">{{ t(`runtimeSettings.fields.${field.name}`) }}</label>
                <p :id="`hint-${field.name}`" class="desc">{{ t(`runtimeSettings.help.${field.name}`) }}</p>
                <p class="desc">{{ t('runtimeSettings.range', { min: runtimeDisplayValue(field.name, field.min), max: runtimeDisplayValue(field.name, field.max) }) }}</p>
              </div>
              <div class="setting-control">
                <div class="number-control"><span>{{ t('runtimeSettings.defaultValue') }}</span>
                  <t-input-number :value="runtimeDisplayValue(field.name, settings.defaults[group][field.name])" @change="setDefault(group, field.name, $event)" :min="runtimeDisplayValue(field.name, field.min)" :max="runtimeDisplayValue(field.name, field.max)"
                    :step="field.name === 'max_seconds' || field.integer ? 1 : 0.1" :decimal-places="field.integer ? 0 : 2" :disabled="saving"
                    :status="errors.has(`${group}.${field.name}`) ? 'error' : 'default'"
                    :key="`default-${field.name}`" v-number-input-label="{ id: `default-${field.name}`, describedBy: `hint-${field.name}`, label: t(`runtimeSettings.fields.${field.name}`), invalid: errors.has(`${group}.${field.name}`) }" />
                </div>
                <div v-if="group === 'budgets'" class="number-control">
                  <label :for="`cap-${field.name}`">{{ t('runtimeSettings.hardLimit') }}</label>
                  <t-input-number :value="runtimeDisplayValue(field.name, settings.hard_limits[field.name])" :min="runtimeDisplayValue(field.name, Math.max(1, field.min))" :max="runtimeDisplayValue(field.name, field.max)"
                    :step="field.name === 'max_seconds' || field.integer ? 1 : 0.1" :disabled="saving" clearable :placeholder="t('runtimeSettings.noLimit')"
                    :status="errors.has(`cap.${field.name}`) ? 'error' : 'default'"
                    v-number-input-label="{ id: `cap-${field.name}`, label: `${t('runtimeSettings.hardLimit')} · ${t(`runtimeSettings.fields.${field.name}`)}`, invalid: errors.has(`cap.${field.name}`) }"
                    @change="setCap(field.name, $event)" />
                </div>
                <p v-if="errors.has(`${group}.${field.name}`) || errors.has(`cap.${field.name}`)" class="field-error" role="alert">{{ t('runtimeSettings.invalid') }}</p>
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
.actions { display: flex; gap: 12px; padding: 16px 0; }
@media(max-width: 800px) { .setting-row { flex-direction: column; align-items: stretch; } .setting-control { width: 100%; } }
</style>
