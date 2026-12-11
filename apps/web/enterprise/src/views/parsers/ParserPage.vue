<script setup lang="ts">
/** 企业解析引擎管理；卡片、抽屉与分引擎表单对齐 WeKnora `ParserEngineSettings.vue`。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin } from 'tdesign-vue-next'
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { useEnterpriseContext } from '../../stores/context'
import {
  checkEnterpriseParserDraft,
  getEnterpriseParserCatalog,
  getEnterpriseParserConfig,
  parserConfigPayload,
  parserErrorMessage,
  saveEnterpriseParserConfig,
  PARSER_DEFAULTS,
  PARSER_SECRET_KEYS,
  PARSER_SECRET_MASK,
  type ParserCatalog,
  type ParserConfig,
  type ParserEngine,
} from '@nexus-web/core/api/enterprise-parsers'

const auth = useAuthStore(), context = useEnterpriseContext(), { t } = useI18n()
const allowed = computed(() => context.ready && ['owner', 'admin'].includes(auth.currentTenantRole || ''))

const CONFIGURABLE_ENGINES = new Set(['mineru', 'mineru_cloud', 'paddleocr_vl', 'paddleocr_vl_cloud'])
const ENGINE_ORDER: Record<string, number> = {
  builtin: 0, weknoracloud: 1, simple: 2, anydoc: 3, markitdown: 4,
  mineru: 5, mineru_cloud: 6, paddleocr_vl: 7, paddleocr_vl_cloud: 8,
}
const ENGINE_DOC_LINKS: Record<string, string> = {
  markitdown: 'https://github.com/microsoft/markitdown',
  mineru: 'https://github.com/opendatalab/MinerU',
  mineru_cloud: 'https://mineru.net/apiManage/docs',
  paddleocr_vl: 'https://github.com/PaddlePaddle/PaddleOCR',
  paddleocr_vl_cloud: 'https://aistudio.baidu.com/paddleocr',
}

const engines = ref<ParserEngine[]>([])
const connected = ref(false), docreaderAddr = ref(''), docreaderTransport = ref('process')
const snapshot = ref<ParserConfig | null>(null), draft = ref<ParserConfig>({}), baseline = ref<ParserConfig>({})
const cleared = ref<string[]>([])
const loading = ref(false), busy = ref(false), error = ref(''), success = ref('')
const drawerVisible = ref(false), activeEngine = ref('')
const checking = ref(false), checkMessage = ref(''), checkOk = ref<boolean | null>(null)
let checkTimer: ReturnType<typeof setTimeout> | undefined
let epoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

/** 缺少 builtin 条目时仍展示内置解析卡片，与参考页面一致。 */
const syntheticBuiltin = (): ParserEngine => ({
  name: 'builtin', description: '', file_types: [], available: connected.value, reason: '',
})
const sortedEngines = computed(() => {
  const rows = [...engines.value]
  if (!rows.some(engine => engine.name === 'builtin')) rows.push(syntheticBuiltin())
  return rows.sort((a, b) => {
    const oa = ENGINE_ORDER[a.name] ?? 100, ob = ENGINE_ORDER[b.name] ?? 100
    return oa !== ob ? oa - ob : a.name.localeCompare(b.name)
  })
})
const currentEngine = computed<ParserEngine | null>(() => {
  const found = engines.value.find(engine => engine.name === activeEngine.value)
  if (found) return found
  return activeEngine.value === 'builtin' ? syntheticBuiltin() : null
})
const drawerTitle = computed(() => currentEngine.value ? engineDisplayName(currentEngine.value.name) : '')
const needsTestButton = computed(() => !!currentEngine.value && (isConfigurable(currentEngine.value.name) || currentEngine.value.name === 'builtin'))
const payload = computed<ParserConfig>(() => snapshot.value ? parserConfigPayload(snapshot.value, draft.value, cleared.value) : {})
const dirty = computed(() => !!snapshot.value && JSON.stringify(payload.value) !== JSON.stringify(baseline.value))

function isConfigurable(name: string) { return CONFIGURABLE_ENGINES.has(name) }
function engineDisplayName(name: string) {
  const key = `kbSettings.parser.engines.${name}.name`
  const translated = t(key)
  return translated === key ? name : translated
}
function engineDisplayDesc(engine: ParserEngine) {
  if (engine.name === 'builtin') return t('adminParsers.builtinDesc')
  const key = `kbSettings.parser.engines.${engine.name}.desc`
  const translated = t(key)
  return translated === key ? (engine.description || engine.name) : translated
}
function engineInitial(name: string) {
  const display = engineDisplayName(name).trim()
  return (display.charAt(0) || name.charAt(0) || '?').toUpperCase()
}
function plannedEngine(engine: ParserEngine) {
  return !engine.available && /^待实现/.test(engine.reason)
}
function unavailableLabel(engine: ParserEngine) {
  return plannedEngine(engine) ? t('settings.parser.planned') : t('settings.parser.unavailable')
}
function engineDocLink(name: string) { return ENGINE_DOC_LINKS[name] }
function transportText() { return docreaderTransport.value === 'process' ? t('adminParsers.inProcess') : docreaderTransport.value.toUpperCase() }
function textValue(key: string) { return String(draft.value[key] ?? '') }
function secretSaved(key: string) { return snapshot.value?.[key] === PARSER_SECRET_MASK }

function clearCheckTimer() {
  if (checkTimer) clearTimeout(checkTimer)
  checkTimer = undefined
}
function resetCheck() {
  clearCheckTimer()
  checking.value = false
  checkMessage.value = ''
  checkOk.value = null
}
function scheduleCheckClear() {
  clearCheckTimer()
  checkTimer = setTimeout(() => { checkMessage.value = ''; checkOk.value = null }, 3000)
}
function applyCatalog(catalog: ParserCatalog) {
  engines.value = catalog.engines
  connected.value = catalog.connected
  docreaderAddr.value = catalog.docreader_addr
  docreaderTransport.value = catalog.docreader_transport
}
function accept(config: ParserConfig) {
  snapshot.value = config
  draft.value = { ...PARSER_DEFAULTS, ...config }
  for (const key of PARSER_SECRET_KEYS) draft.value[key] = ''
  cleared.value = []
  baseline.value = parserConfigPayload(config, draft.value, [])
}
function invalidate() {
  epoch++; confirmation?.hide(); confirmation = undefined
  drawerVisible.value = false; activeEngine.value = ''
  snapshot.value = null; draft.value = {}; baseline.value = {}; cleared.value = []
  engines.value = []; connected.value = false; docreaderAddr.value = ''; docreaderTransport.value = 'process'
  loading.value = false; busy.value = false; error.value = ''; success.value = ''
  resetCheck()
}

async function load() {
  invalidate()
  if (!allowed.value || !auth.effectiveTenantId) return
  const current = epoch, tenant = String(auth.effectiveTenantId)
  loading.value = true
  try {
    const [config, catalog] = await Promise.all([
      getEnterpriseParserConfig(tenant), getEnterpriseParserCatalog(tenant, true),
    ])
    if (current !== epoch) return
    accept(config); applyCatalog(catalog)
  } catch {
    if (current === epoch) error.value = t('adminParsers.loadFailed')
  } finally {
    if (current === epoch) loading.value = false
  }
}
async function refreshCatalog() {
  if (!auth.effectiveTenantId) return
  const current = epoch, tenant = String(auth.effectiveTenantId)
  try {
    const catalog = await getEnterpriseParserCatalog(tenant, true)
    if (current === epoch) applyCatalog(catalog)
  } catch {
    if (current === epoch) error.value = t('adminParsers.refreshFailed')
  }
}

function openEngine(engine: ParserEngine) {
  if (busy.value || !snapshot.value) return
  activeEngine.value = engine.name
  drawerVisible.value = true
  resetCheck()
}
function closeDrawer() {
  if (busy.value) return
  drawerVisible.value = false
  resetCheck()
}
function reset() {
  if (busy.value || !snapshot.value) return
  accept(snapshot.value)
  error.value = ''; success.value = ''
  resetCheck()
}
function flag(key: string, value: unknown) {
  if (busy.value) return
  draft.value[key] = value === 'true' ? true : value === 'false' ? false : undefined
}
function setText(key: string, value: unknown) {
  if (!busy.value) draft.value[key] = String(value ?? '')
}
function setBool(key: string, value: unknown) {
  if (!busy.value) draft.value[key] = value === true
}
function setParseMethod(value: unknown) {
  if (busy.value) return
  const method = typeof value === 'string' ? value : 'auto'
  draft.value.mineru_parse_method = method
  draft.value.mineru_enable_ocr = method !== 'txt'
}
function secret(key: string, value: unknown) {
  if (busy.value || typeof value !== 'string') return
  draft.value[key] = value
  if (value) cleared.value = cleared.value.filter(item => item !== key)
}
function clearSecret(key: string, value: unknown) {
  if (busy.value) return
  cleared.value = cleared.value.filter(item => item !== key)
  if (value === true) { cleared.value.push(key); draft.value[key] = '' }
}

async function testConnection() {
  const engine = currentEngine.value
  if (!allowed.value || !snapshot.value || !engine || !needsTestButton.value || busy.value || loading.value || checking.value) return
  const current = epoch, tenant = String(auth.effectiveTenantId)
  checking.value = true; checkMessage.value = ''; checkOk.value = null
  try {
    const result = await checkEnterpriseParserDraft(tenant, parserConfigPayload(snapshot.value, draft.value, cleared.value))
    if (current !== epoch) return
    applyCatalog(result)
    if (engine.name === 'builtin') {
      checkOk.value = result.connected
      checkMessage.value = result.connected ? t('settings.parser.checkSuccess') : t('settings.parser.checkFailed')
    } else {
      const updated = result.engines.find(row => row.name === engine.name)
      checkOk.value = !!updated?.available
      checkMessage.value = updated?.available ? t('settings.parser.checkSuccess') : (updated?.reason || t('settings.parser.checkFailed'))
    }
    scheduleCheckClear()
  } catch (cause) {
    if (current === epoch) {
      checkOk.value = false
      checkMessage.value = parserErrorMessage(cause) || t('settings.parser.checkFailed')
      scheduleCheckClear()
    }
  } finally {
    if (current === epoch) checking.value = false
  }
}

function save() {
  if (!allowed.value || !snapshot.value || busy.value || loading.value || !dirty.value || confirmation) return
  const current = epoch, tenant = String(auth.effectiveTenantId)
  const dialog = DialogPlugin.confirm({
    header: t('common.confirm'), body: t('adminParsers.confirm'),
    onConfirm: async () => {
      if (confirmation !== dialog) return
      confirmation = undefined; dialog.hide()
      if (current !== epoch || !allowed.value || busy.value) return
      const body = parserConfigPayload(snapshot.value!, draft.value, cleared.value)
      for (const key of PARSER_SECRET_KEYS) draft.value[key] = ''
      busy.value = true; error.value = ''; success.value = ''
      try {
        const result = await saveEnterpriseParserConfig(tenant, body)
        if (current !== epoch) return
        accept(result); success.value = t('adminParsers.saved')
        drawerVisible.value = false; resetCheck()
        await refreshCatalog()
      } catch {
        if (current === epoch) error.value = t('adminParsers.saveFailed')
      } finally {
        for (const key of PARSER_SECRET_KEYS) delete body[key]
        if (current === epoch) busy.value = false
      }
    },
    onClose: () => { dialog.hide(); if (confirmation === dialog) confirmation = undefined },
  })
  confirmation = dialog
}

watch(() => JSON.stringify([auth.effectiveTenantId, auth.user?.id, auth.currentTenantRole, context.revision, allowed.value]), () => { void load() }, { immediate: true, flush: 'sync' })
watch([draft, cleared], () => { clearCheckTimer(); checkMessage.value = ''; checkOk.value = null }, { deep: true })
onBeforeUnmount(invalidate)
</script>

<template>
  <section class="parser-engine-settings">
    <div class="section-header">
      <div class="section-header__top">
        <div>
          <h2>{{ t('settings.parser.title') }}</h2>
          <p class="section-description">{{ t('adminParsers.description') }}</p>
          <p class="parser-status-help">{{ t('settings.parser.statusHelp') }}</p>
        </div>
      </div>
    </div>

    <t-alert v-if="!allowed" theme="warning" :message="t('adminConsole.denied')" />
    <template v-else>
      <div v-if="loading" class="loading-state">
        <t-loading size="small" />
        <span>{{ t('settings.parser.loading') }}</span>
      </div>
      <div v-else-if="error" class="error-inline">
        <t-alert theme="error" :message="error">
          <template #operation><t-button size="small" @click="load">{{ t('settings.parser.retry') }}</t-button></template>
        </t-alert>
      </div>
      <template v-else>
        <t-alert v-if="success" theme="success" :message="success" class="page-alert" />
        <div v-if="!sortedEngines.length" class="empty-state">
          <p class="empty-text">{{ t('settings.parser.noEngineDetected') }}</p>
        </div>
        <div v-else class="engine-cards">
          <button v-for="engine in sortedEngines" :key="engine.name" type="button" class="engine-card"
            :class="[`engine-card--${engine.name}`, { 'engine-card--active': drawerVisible && activeEngine === engine.name, 'engine-card--planned': plannedEngine(engine) }]"
            :disabled="busy" @click="openEngine(engine)">
            <div class="engine-card__badge">{{ engineInitial(engine.name) }}</div>
            <div class="engine-card__body">
              <div class="engine-card__header">
                <h3 class="engine-card__title">{{ engineDisplayName(engine.name) }}</h3>
                <span v-if="engine.name === 'builtin'" class="engine-card__status"
                  :class="connected ? 'engine-card__status--on' : 'engine-card__status--err'">
                  <span class="engine-card__status-dot" />
                  {{ connected ? t('settings.parser.connected') : t('settings.parser.disconnected') }}
                </span>
                <span v-else-if="engine.available" class="engine-card__status engine-card__status--on">
                  <span class="engine-card__status-dot" />{{ t('settings.parser.available') }}
                </span>
                <t-tooltip v-else-if="engine.reason" :content="engine.reason" placement="top">
                  <span class="engine-card__status engine-card__status--help"
                    :class="plannedEngine(engine) ? 'engine-card__status--planned' : 'engine-card__status--err'">
                    <span class="engine-card__status-dot" />{{ unavailableLabel(engine) }}
                  </span>
                </t-tooltip>
                <span v-else class="engine-card__status engine-card__status--err">
                  <span class="engine-card__status-dot" />{{ t('settings.parser.unavailable') }}
                </span>
              </div>
              <p class="engine-card__desc">{{ engineDisplayDesc(engine) }}</p>
            </div>
          </button>
        </div>
      </template>
    </template>

    <SettingDrawer v-model:visible="drawerVisible" :title="drawerTitle"
      :class="activeEngine ? `parser-engine-drawer parser-engine-drawer--${activeEngine}` : 'parser-engine-drawer'"
      :hide-footer="!allowed" :confirm-loading="busy"
      :confirm-disabled="!allowed || busy || loading || !dirty" :cancel-disabled="busy"
      @confirm="save" @cancel="closeDrawer">
      <template v-if="currentEngine" #headerIcon>
        <span class="header-icon__text">{{ engineInitial(currentEngine.name) }}</span>
      </template>
      <template v-if="currentEngine" #subtitle>
        <span>{{ engineDisplayDesc(currentEngine) }}</span>
        <a v-if="engineDocLink(currentEngine.name)" :href="engineDocLink(currentEngine.name)" target="_blank"
          rel="noopener noreferrer" class="doc-link doc-link--inline">
          {{ t('settings.parser.docs') }}<t-icon name="link" class="link-icon" />
        </a>
      </template>
      <template v-if="needsTestButton" #footer-left>
        <t-button variant="outline" :loading="checking" :disabled="busy || loading" @click="testConnection">
          <template #icon>
            <t-icon v-if="!checking && checkMessage && checkOk === true" name="check-circle-filled" class="status-icon available" />
            <t-icon v-else-if="!checking && checkMessage && checkOk === false" name="close-circle-filled" class="status-icon unavailable" />
          </template>
          {{ checking ? t('adminParsers.checking') : t('settings.parser.testConnection') }}
        </t-button>
        <span v-if="checkMessage" :class="['footer-test-message', checkOk ? 'success' : 'error']" :title="checkMessage">
          {{ checkMessage }}
        </span>
        <t-button variant="text" :disabled="busy || !dirty" @click="reset">{{ t('adminConsole.reset') }}</t-button>
      </template>

      <div v-if="currentEngine">
        <section v-if="currentEngine.file_types.length" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.supportedFileTypes') }}</h4>
          <div class="file-types">
            <span v-for="type in currentEngine.file_types" :key="type" class="file-type-chip">{{ type }}</span>
          </div>
        </section>

        <section v-if="currentEngine.name === 'builtin'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.statusSection') }}</h4>
          <div class="docreader-block">
            <div class="status-line">
              <t-tag :theme="connected ? 'success' : 'danger'" variant="light" size="small">
                {{ connected ? t('settings.parser.connected') : t('settings.parser.disconnected') }}
              </t-tag>
              <t-tag theme="default" variant="light" size="small">{{ transportText() }}</t-tag>
              <span class="env-hint">{{ t('settings.parser.currentAddr') }}: {{ docreaderAddr || 'in-process' }}</span>
            </div>
            <p class="form-desc">{{ t('adminParsers.builtinHint') }}</p>
          </div>
        </section>

        <section v-if="currentEngine.name === 'mineru'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.configSection') }}</h4>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.selfHostedEndpoint') }}</label>
            <t-input :value="textValue('mineru_endpoint')" :disabled="busy" clearable
              :placeholder="t('settings.parser.mineruEndpointPlaceholder')"
              @change="(value: unknown) => setText('mineru_endpoint', value)" />
            <p class="form-desc">{{ t('settings.parser.mineruEndpointHint') }}</p>
          </div>
          <div class="form-item">
            <label class="form-label">API Key</label>
            <t-input :value="textValue('mineru_server_api_key')" type="password" autocomplete="new-password"
              :disabled="busy" clearable
              :placeholder="secretSaved('mineru_server_api_key') ? t('adminParsers.keepSecret') : t('settings.parser.mineruServerApiKeyPlaceholder')"
              @change="(value: unknown) => secret('mineru_server_api_key', value)">
              <template #prefix-icon><t-icon name="lock-on" /></template>
            </t-input>
            <p class="form-desc">{{ t('settings.parser.mineruServerApiKeyHint') }}</p>
            <t-checkbox v-if="secretSaved('mineru_server_api_key')" :checked="cleared.includes('mineru_server_api_key')"
              :disabled="busy" @change="(value: unknown) => clearSecret('mineru_server_api_key', value)">
              {{ t('adminParsers.clearSecret') }}
            </t-checkbox>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.mineruTierLabel') }}</label>
            <t-select :value="textValue('mineru_tier')" :disabled="busy" clearable
              :placeholder="t('settings.parser.mineruTierDefault')"
              @change="(value: unknown) => setText('mineru_tier', value)">
              <t-option value="flash" :label="t('settings.parser.mineruTierFlash')" />
              <t-option value="basic" :label="t('settings.parser.mineruTierBasic')" />
              <t-option value="standard" :label="t('settings.parser.mineruTierStandard')" />
              <t-option value="advanced" :label="t('settings.parser.mineruTierAdvanced')" />
            </t-select>
            <p class="form-desc">{{ t('settings.parser.mineruTierHint') }}</p>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.parseMethodLabel') }}</label>
            <t-select :value="textValue('mineru_parse_method')" :disabled="busy"
              @change="(value: unknown) => setParseMethod(value)">
              <t-option value="auto" :label="t('settings.parser.parseMethodAuto')" />
              <t-option value="ocr" :label="t('settings.parser.parseMethodOCR')" />
              <t-option value="txt" :label="t('settings.parser.parseMethodText')" />
            </t-select>
            <p class="form-desc">{{ t('settings.parser.parseMethodHint') }}</p>
          </div>
        </section>

        <section v-if="currentEngine.name === 'mineru'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.mineruLegacySection') }}</h4>
          <p class="form-desc">{{ t('settings.parser.mineruLegacySectionHint') }}</p>
          <div class="form-item">
            <label class="form-label">Backend</label>
            <t-select :value="textValue('mineru_model')" :disabled="busy" clearable
              :placeholder="t('settings.parser.defaultPipeline')"
              @change="(value: unknown) => setText('mineru_model', value)">
              <t-option value="pipeline" label="pipeline" />
              <t-option value="vlm-auto-engine" label="vlm-auto-engine" />
              <t-option value="vlm-http-client" label="vlm-http-client" />
              <t-option value="hybrid-auto-engine" label="hybrid-auto-engine" />
              <t-option value="hybrid-http-client" label="hybrid-http-client" />
            </t-select>
          </div>
          <div class="form-item">
            <label class="form-label">vLLM {{ t('settings.parser.serverUrl') }}</label>
            <t-input :value="textValue('mineru_vlm_server_url')" :disabled="busy" clearable
              :placeholder="t('settings.parser.vlmServerUrlPlaceholder')"
              @change="(value: unknown) => setText('mineru_vlm_server_url', value)" />
            <p class="form-desc">{{ t('settings.parser.vlmServerUrlHint') }}</p>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.featuresLabel') }}</label>
            <div class="form-toggles">
              <t-checkbox :checked="draft.mineru_enable_formula === true" :disabled="busy"
                @change="(value: unknown) => setBool('mineru_enable_formula', value)">{{ t('settings.parser.formulaRecognition') }}</t-checkbox>
              <t-checkbox :checked="draft.mineru_enable_table === true" :disabled="busy"
                @change="(value: unknown) => setBool('mineru_enable_table', value)">{{ t('settings.parser.tableRecognition') }}</t-checkbox>
            </div>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.language') }}</label>
            <t-input :value="textValue('mineru_language')" :disabled="busy" clearable
              :placeholder="t('settings.parser.languagePlaceholder')"
              @change="(value: unknown) => setText('mineru_language', value)" />
          </div>
        </section>

        <section v-if="currentEngine.name === 'mineru_cloud'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.configSection') }}</h4>
          <div class="form-item">
            <label class="form-label required">API Key</label>
            <t-input :value="textValue('mineru_api_key')" type="password" autocomplete="new-password"
              :disabled="busy" clearable
              :placeholder="secretSaved('mineru_api_key') ? t('adminParsers.keepSecret') : t('settings.parser.mineruCloudApiKeyPlaceholder')"
              @change="(value: unknown) => secret('mineru_api_key', value)">
              <template #prefix-icon><t-icon name="lock-on" /></template>
            </t-input>
            <t-checkbox v-if="secretSaved('mineru_api_key')" :checked="cleared.includes('mineru_api_key')"
              :disabled="busy" @change="(value: unknown) => clearSecret('mineru_api_key', value)">
              {{ t('adminParsers.clearSecret') }}
            </t-checkbox>
          </div>
          <div class="form-item">
            <label class="form-label">Model Version</label>
            <t-select :value="textValue('mineru_cloud_model')" :disabled="busy" clearable
              :placeholder="t('settings.parser.defaultPipeline')"
              @change="(value: unknown) => setText('mineru_cloud_model', value)">
              <t-option value="pipeline" label="pipeline" />
              <t-option value="vlm" :label="t('settings.parser.vlmLabel')" />
              <t-option value="MinerU-HTML" :label="t('settings.parser.mineruHtmlLabel')" />
            </t-select>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.featuresLabel') }}</label>
            <div class="form-toggles">
              <t-checkbox :checked="draft.mineru_cloud_enable_formula === true" :disabled="busy"
                @change="(value: unknown) => setBool('mineru_cloud_enable_formula', value)">{{ t('settings.parser.formulaRecognition') }}</t-checkbox>
              <t-checkbox :checked="draft.mineru_cloud_enable_table === true" :disabled="busy"
                @change="(value: unknown) => setBool('mineru_cloud_enable_table', value)">{{ t('settings.parser.tableRecognition') }}</t-checkbox>
              <t-checkbox :checked="draft.mineru_cloud_enable_ocr === true" :disabled="busy"
                @change="(value: unknown) => setBool('mineru_cloud_enable_ocr', value)">OCR</t-checkbox>
            </div>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.language') }}</label>
            <t-input :value="textValue('mineru_cloud_language')" :disabled="busy" clearable
              :placeholder="t('settings.parser.languagePlaceholder')"
              @change="(value: unknown) => setText('mineru_cloud_language', value)" />
          </div>
        </section>

        <section v-if="currentEngine.name === 'paddleocr_vl'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.configSection') }}</h4>
          <div class="form-item">
            <label class="form-label required">{{ t('settings.parser.selfHostedEndpoint') }}</label>
            <t-input :value="textValue('paddleocr_vl_endpoint')" :disabled="busy" clearable
              :placeholder="t('settings.parser.paddleocrVlEndpointPlaceholder')"
              @change="(value: unknown) => setText('paddleocr_vl_endpoint', value)" />
            <p class="form-desc">{{ t('settings.parser.paddleocrVlEndpointHint') }}</p>
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.featuresLabel') }}</label>
            <div class="form-toggles">
              <t-checkbox :checked="draft.paddleocr_vl_use_seal_recognition === true" :disabled="busy"
                @change="(value: unknown) => setBool('paddleocr_vl_use_seal_recognition', value)">{{ t('settings.parser.sealRecognition') }}</t-checkbox>
              <t-checkbox :checked="draft.paddleocr_vl_use_chart_recognition === true" :disabled="busy"
                @change="(value: unknown) => setBool('paddleocr_vl_use_chart_recognition', value)">{{ t('settings.parser.chartRecognition') }}</t-checkbox>
            </div>
          </div>
        </section>

        <section v-if="currentEngine.name === 'paddleocr_vl_cloud'" class="setting-drawer__section">
          <h4 class="setting-drawer__section-title">{{ t('settings.parser.configSection') }}</h4>
          <div class="form-item">
            <label class="form-label required">Token</label>
            <t-input :value="textValue('paddleocr_vl_cloud_token')" type="password" autocomplete="new-password"
              :disabled="busy" clearable
              :placeholder="secretSaved('paddleocr_vl_cloud_token') ? t('adminParsers.keepSecret') : t('settings.parser.paddleocrVlCloudTokenPlaceholder')"
              @change="(value: unknown) => secret('paddleocr_vl_cloud_token', value)">
              <template #prefix-icon><t-icon name="lock-on" /></template>
            </t-input>
            <t-checkbox v-if="secretSaved('paddleocr_vl_cloud_token')" :checked="cleared.includes('paddleocr_vl_cloud_token')"
              :disabled="busy" @change="(value: unknown) => clearSecret('paddleocr_vl_cloud_token', value)">
              {{ t('adminParsers.clearSecret') }}
            </t-checkbox>
          </div>
          <div class="form-item">
            <label class="form-label">Model</label>
            <t-input :value="textValue('paddleocr_vl_cloud_model')" :disabled="busy" clearable
              placeholder="PaddleOCR-VL-1.6" @change="(value: unknown) => setText('paddleocr_vl_cloud_model', value)" />
          </div>
          <div class="form-item">
            <label class="form-label">{{ t('settings.parser.featuresLabel') }}</label>
            <div class="form-toggles">
              <t-checkbox :checked="draft.paddleocr_vl_cloud_use_seal_recognition === true" :disabled="busy"
                @change="(value: unknown) => setBool('paddleocr_vl_cloud_use_seal_recognition', value)">{{ t('settings.parser.sealRecognition') }}</t-checkbox>
              <t-checkbox :checked="draft.paddleocr_vl_cloud_use_chart_recognition === true" :disabled="busy"
                @change="(value: unknown) => setBool('paddleocr_vl_cloud_use_chart_recognition', value)">{{ t('settings.parser.chartRecognition') }}</t-checkbox>
            </div>
          </div>
        </section>

        <section v-if="!isConfigurable(currentEngine.name) && currentEngine.name !== 'builtin'" class="setting-drawer__section">
          <p class="form-desc">{{ currentEngine.reason || currentEngine.description }}</p>
        </section>
      </div>
    </SettingDrawer>
  </section>
</template>

<style scoped lang="less">
@import './ParserPage.reference.less';

.page-alert { margin-bottom: 16px; }
.parser-fields :deep(.t-form__label) { white-space: normal; }
.parser-fields :deep(.t-input__wrap), .parser-fields :deep(.t-select__wrap) { width: 100%; }
</style>

<style lang="less">
.parser-engine-drawer--builtin .setting-drawer__header-icon,
.parser-engine-drawer--weknoracloud .setting-drawer__header-icon {
  background: color-mix(in srgb, var(--td-brand-color) 12%, transparent);
  color: #07c05f;
}
.parser-engine-drawer--simple .setting-drawer__header-icon {
  background: rgba(70, 70, 70, 0.1);
  color: #464646;
}
.parser-engine-drawer--markitdown .setting-drawer__header-icon {
  background: rgba(0, 137, 255, 0.12);
  color: #0089ff;
}
.parser-engine-drawer--mineru .setting-drawer__header-icon,
.parser-engine-drawer--mineru_cloud .setting-drawer__header-icon,
.parser-engine-drawer--paddleocr_vl .setting-drawer__header-icon,
.parser-engine-drawer--paddleocr_vl_cloud .setting-drawer__header-icon {
  background: rgba(98, 53, 187, 0.12);
  color: #6235bb;
}
</style>
