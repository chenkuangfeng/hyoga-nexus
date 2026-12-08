<script setup lang="ts">
/**
 * 企业技能管理目录：按「系统技能 / 我的技能 / 待审核技能」分组，卡片与分组开关样式对齐企业工具目录。
 * 保留内置技能批量/单项启停、安装技能、版本与导出、私有技能管理及纯文本投稿审核流程。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import {
  archiveMySkill, deleteMySkillDraft, disableBuiltinResource, downloadSkillBundle, listMySkills, listMySkillVersions,
  listSkillVersions, listTenantSkills, rescanSkillVersion, restoreBuiltinResource, restoreMySkill, rollbackMySkill,
  shareMySkill, type MySkill, type MySkillDraft, type MySkillVersion, type SkillVersionInfo, type TenantSkill,
} from '@nexus-web/core/api/nexus-agents'
import {
  approveEnterpriseSkillSubmission, getEnterpriseSkillSubmission, listEnterpriseSkillSubmissions,
  rejectEnterpriseSkillSubmission, type SkillSubmissionDetail, type SkillSubmissionRow,
} from '@nexus-web/core/api/enterprise-skill-submissions'
import { isOffered, usageText } from '@nexus-web/core/components/agent-editor/mySkills'
import NexusSkillInstallPanel from '@nexus-web/core/components/agent-editor/NexusSkillInstallPanel.vue'
import SettingDrawer from '@nexus-web/core/components/settings/SettingDrawer.vue'
import { useEnterpriseContext } from '../../stores/context'

const props = defineProps<{ embedded?: boolean }>()
const emit = defineEmits<{ count: [value: number] }>()
const auth = useAuthStore(), context = useEnterpriseContext(), { t } = useI18n()
const tenant = computed(() => String(auth.effectiveTenantId || ''))
const canManage = computed(() => context.can('tools:manage'))

const rows = ref<TenantSkill[]>([])
const mySkills = ref<MySkill[]>([])
const myDrafts = ref<MySkillDraft[]>([])
const submissions = ref<SkillSubmissionRow[]>([])
const query = ref('')
const loading = ref(false)
const ready = ref(false)
const submissionsLoading = ref(false)
const busy = ref('')
const error = ref('')
const submissionsError = ref('')
const installing = ref(false)

const selected = ref<TenantSkill | null>(null)
const versions = ref<SkillVersionInfo[]>([])
const selectedPersonal = ref<MySkill | null>(null)
const personalVersions = ref<MySkillVersion[]>([])
const selectedSubmission = ref<SkillSubmissionDetail | null>(null)
const selectedSubmissionId = ref('')
const detailLoading = ref(false)
const reviewError = ref('')
const rejecting = ref(false)
const reason = ref('')

let epoch = 0, detailEpoch = 0, confirmation: ReturnType<typeof DialogPlugin.confirm> | undefined

function current(request: number, scope: string, user: string, revision: number): boolean {
  return request === epoch && scope === tenant.value && user === String(auth.user?.id || '')
    && revision === context.revision && canManage.value
}

function matchesQuery(name: string, description = ''): boolean {
  const keyword = query.value.trim().toLowerCase()
  return !keyword || `${name} ${description}`.toLowerCase().includes(keyword)
}

const systemSkills = computed(() => rows.value.filter(row => row.scope === 'builtin' && matchesQuery(row.name, row.description)))
const systemSelected = computed(() => systemSkills.value.filter(row => !row.disabled).length)
const systemPartial = computed(() => systemSelected.value > 0 && systemSelected.value < systemSkills.value.length)
const systemEnabled = computed(() => systemSelected.value > 0)

const spaceSkills = computed(() => rows.value.filter(row => row.scope !== 'builtin' && matchesQuery(row.name, row.description)))
const filteredMySkills = computed(() => mySkills.value.filter(item => matchesQuery(item.name, item.description)))
const filteredMyDrafts = computed(() => myDrafts.value.filter(item => matchesQuery(item.name, item.agent_name || '')))
const mineCount = computed(() => spaceSkills.value.length + filteredMySkills.value.length + filteredMyDrafts.value.length)
const filteredSubmissions = computed(() => submissions.value.filter(row => matchesQuery(row.name, row.description)))

function clearDetail() {
  detailEpoch++
  selected.value = null
  versions.value = []
  selectedPersonal.value = null
  personalVersions.value = []
  selectedSubmission.value = null
  selectedSubmissionId.value = ''
  detailLoading.value = false
  reviewError.value = ''
  rejecting.value = false
  reason.value = ''
}

function invalidate() {
  epoch++
  confirmation?.hide()
  confirmation = undefined
  rows.value = []
  mySkills.value = []
  myDrafts.value = []
  submissions.value = []
  loading.value = false
  ready.value = false
  submissionsLoading.value = false
  busy.value = ''
  error.value = ''
  submissionsError.value = ''
  installing.value = false
  clearDetail()
}

async function loadSubmissions(request: number, scope: string, user: string, revision: number) {
  submissionsLoading.value = true
  submissionsError.value = ''
  try {
    const listed = await listEnterpriseSkillSubmissions(scope)
    if (current(request, scope, user, revision)) submissions.value = listed
  } catch {
    if (current(request, scope, user, revision)) submissionsError.value = t('adminSkillReview.loadFailed')
  } finally {
    if (current(request, scope, user, revision)) submissionsLoading.value = false
  }
}

async function load() {
  invalidate()
  if (!canManage.value || !tenant.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  loading.value = true
  const submissionTask = loadSubmissions(request, scope, user, revision)
  const personalTask = listMySkills(scope).catch(() => ({ skills: [], drafts: [] }))
  try {
    const [listed, personal] = await Promise.all([listTenantSkills(scope, ''), personalTask])
    if (current(request, scope, user, revision)) {
      rows.value = listed
      mySkills.value = personal.skills
      myDrafts.value = personal.drafts
      ready.value = true
    }
  } catch {
    if (current(request, scope, user, revision)) error.value = t('nexusAgent.mySkills.failed')
  } finally {
    if (current(request, scope, user, revision)) loading.value = false
  }
  await submissionTask
}

function refreshSubmissions() {
  if (!canManage.value || !tenant.value || submissionsLoading.value || busy.value) return
  void loadSubmissions(epoch, tenant.value, String(auth.user?.id || ''), context.revision)
}

watch(() => `${tenant.value}:${auth.user?.id || ''}:${context.revision}:${canManage.value}`, () => { void load() }, { immediate: true })
onBeforeUnmount(invalidate)

watch([rows, mySkills, myDrafts, submissions, loading, error], () => {
  if (!loading.value && !error.value) {
    emit('count', rows.value.length + mySkills.value.length + myDrafts.value.length + submissions.value.length)
  }
})

/** 批量或单项切换系统技能；遇到失败或作用域变化立即停止并刷新服务端真实状态。 */
async function changeSystemSkills(skills: TenantSkill[], disable: boolean, marker: string, request: number,
  scope: string, user: string, revision: number) {
  if (!current(request, scope, user, revision) || busy.value) return
  busy.value = marker
  error.value = ''
  let failed = false
  try {
    for (const skill of skills) {
      if (!current(request, scope, user, revision)) return
      if (disable) await disableBuiltinResource(scope, 'skill', skill.name, true)
      else await restoreBuiltinResource(scope, 'skill', skill.name, true)
    }
    if (current(request, scope, user, revision)) MessagePlugin.success(t('skillCatalog.groupUpdated'))
  } catch {
    failed = true
  } finally {
    if (current(request, scope, user, revision)) {
      const next = epoch + 1
      await load()
      if (failed && ready.value && current(next, scope, user, revision)) error.value = t('skillCatalog.batchFailed')
    }
  }
}

function toggleSystemSkills(skills: TenantSkill[], enabled: boolean, marker: string, label: string) {
  if (!canManage.value || !ready.value || busy.value) return
  const candidates = skills.filter(skill => skill.scope === 'builtin' && Boolean(skill.disabled) === enabled)
  if (!candidates.length) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  if (enabled) {
    void changeSystemSkills(candidates, false, marker, request, scope, user, revision)
    return
  }
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('skillCatalog.disableTitle'),
    body: t(skills.length > 1 ? 'skillCatalog.groupDisableConfirm' : 'skillCatalog.disableConfirm', { name: label }),
    theme: 'warning',
    onConfirm: () => {
      if (confirmation !== dialog) return
      dialog.hide()
      confirmation = undefined
      void changeSystemSkills(candidates, true, marker, request, scope, user, revision)
    },
    onClose: () => {
      dialog.hide()
      if (confirmation === dialog) confirmation = undefined
    },
  })
  confirmation = dialog
}

function usageLine(count?: number | null, last?: string | null): string {
  const usage = usageText(count, last)
  if (!usage) return ''
  return usage.kind === 'never' ? t('nexusAgent.usage.never') : t('nexusAgent.usage.line', { count: usage.count, when: usage.when })
}

async function inspect(row: TenantSkill) {
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  clearDetail()
  const detail = ++detailEpoch
  selected.value = row
  detailLoading.value = true
  try {
    const result = await listSkillVersions(scope, row.name)
    if (current(request, scope, user, revision) && detail === detailEpoch) versions.value = result
  } catch {
    if (current(request, scope, user, revision) && detail === detailEpoch) error.value = t('nexusAgent.mySkills.failed')
  } finally {
    if (current(request, scope, user, revision) && detail === detailEpoch) detailLoading.value = false
  }
}

async function inspectPersonal(skill: MySkill) {
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  clearDetail()
  const detail = ++detailEpoch
  selectedPersonal.value = skill
  detailLoading.value = true
  try {
    const result = await listMySkillVersions(scope, skill.name, skill.agent_id)
    if (current(request, scope, user, revision) && detail === detailEpoch) personalVersions.value = result
  } catch {
    if (current(request, scope, user, revision) && detail === detailEpoch) error.value = t('nexusAgent.mySkills.failed')
  } finally {
    if (current(request, scope, user, revision) && detail === detailEpoch) detailLoading.value = false
  }
}

async function inspectSubmission(row: SkillSubmissionRow) {
  if (!canManage.value || busy.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  clearDetail()
  const detail = ++detailEpoch
  selectedSubmissionId.value = row.id
  detailLoading.value = true
  try {
    const result = await getEnterpriseSkillSubmission(scope, row.id)
    if (current(request, scope, user, revision) && detail === detailEpoch && result.id === row.id) {
      selectedSubmission.value = result
    }
  } catch {
    if (current(request, scope, user, revision) && detail === detailEpoch) reviewError.value = t('adminSkillReview.detailFailed')
  } finally {
    if (current(request, scope, user, revision) && detail === detailEpoch) detailLoading.value = false
  }
}

async function rescan(version: number) {
  const row = selected.value, request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  if (!row || busy.value || row.scope !== 'space' || !canManage.value) return
  busy.value = `rescan:${row.name}:${version}`
  try {
    await rescanSkillVersion(scope, row.name, version)
    if (current(request, scope, user, revision)) await inspect(row)
  } catch {
    if (current(request, scope, user, revision)) error.value = t('nexusAgent.mySkills.failed')
  } finally {
    if (current(request, scope, user, revision)) busy.value = ''
  }
}

async function download(row: TenantSkill, version?: number) {
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  try {
    const blob = await downloadSkillBundle(scope, row.name, version)
    if (!current(request, scope, user, revision)) return
    const url = URL.createObjectURL(blob), a = document.createElement('a')
    a.href = url
    a.download = `${row.name}${version ? `-v${version}` : ''}.zip`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch {
    if (current(request, scope, user, revision)) error.value = t('nexusAgent.mySkills.failed')
  }
}

async function runPersonalAction(marker: string, action: () => Promise<void>, successKey?: string, reopen?: MySkill) {
  if (busy.value || !canManage.value) return
  const request = epoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision
  busy.value = marker
  error.value = ''
  try {
    await action()
    if (!current(request, scope, user, revision)) return
    if (successKey) MessagePlugin.success(t(successKey))
    await load()
    if (reopen) {
      const latest = mySkills.value.find(item => item.name === reopen.name && item.agent_id === reopen.agent_id)
      if (latest) await inspectPersonal(latest)
    }
  } catch {
    if (current(request, scope, user, revision)) error.value = t('nexusAgent.mySkills.failed')
  } finally {
    if (current(request, scope, user, revision)) busy.value = ''
  }
}

function confirmApproveSubmission() {
  const detail = selectedSubmission.value
  if (!detail || !canManage.value || busy.value || detail.state !== 'pending' || confirmation) return
  const request = epoch, target = detailEpoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision, id = detail.id
  let dialog: ReturnType<typeof DialogPlugin.confirm>
  dialog = DialogPlugin.confirm({
    header: t('adminSkillReview.approveTitle'),
    body: t('adminSkillReview.approveConfirm', { name: detail.name }),
    theme: 'warning',
    onConfirm: async () => {
      if (confirmation !== dialog) return
      dialog.hide()
      confirmation = undefined
      if (!current(request, scope, user, revision) || target !== detailEpoch || busy.value) return
      busy.value = `submission:${id}`
      reviewError.value = ''
      try {
        await approveEnterpriseSkillSubmission(scope, id)
        if (!current(request, scope, user, revision) || target !== detailEpoch) return
        MessagePlugin.success(t('adminSkillReview.approved'))
        await load()
      } catch {
        if (current(request, scope, user, revision) && target === detailEpoch) reviewError.value = t('adminSkillReview.approveFailed')
      } finally {
        if (current(request, scope, user, revision)) busy.value = ''
      }
    },
    onClose: () => {
      dialog.hide()
      if (confirmation === dialog) confirmation = undefined
    },
  })
  confirmation = dialog
}

async function rejectSubmission() {
  const detail = selectedSubmission.value
  if (!detail || !canManage.value || busy.value || !reason.value.trim() || reason.value.trim().length > 1000 || detail.state !== 'pending') return
  const request = epoch, target = detailEpoch, scope = tenant.value, user = String(auth.user?.id || ''), revision = context.revision, id = detail.id
  busy.value = `submission:${id}`
  reviewError.value = ''
  try {
    await rejectEnterpriseSkillSubmission(scope, id, reason.value.trim())
    if (!current(request, scope, user, revision) || target !== detailEpoch) return
    MessagePlugin.success(t('adminSkillReview.rejected'))
    await load()
  } catch {
    if (current(request, scope, user, revision) && target === detailEpoch) reviewError.value = t('adminSkillReview.rejectFailed')
  } finally {
    if (current(request, scope, user, revision)) busy.value = ''
  }
}

function personalKey(item: { name: string; agent_id?: string }): string {
  return `${item.agent_id || ''}:${item.name}`
}
</script>

<template>
  <section class="skill-catalog-page">
    <header v-if="!props.embedded" class="section-header">
      <div><h2>{{ t('consoleLayout.skills') }}</h2><p>{{ t('settings.skills.description') }}</p></div>
      <t-button v-if="canManage" @click="installing = true"><t-icon name="add" />{{ t('consoleLayout.install') }}</t-button>
    </header>
    <Teleport v-if="props.embedded && canManage" to="#enterprise-toolbox-action">
      <t-button variant="outline" size="small" @click="installing = true">
        <template #icon><t-icon name="add" /></template>{{ t('consoleLayout.install') }}
      </t-button>
    </Teleport>
    <t-alert v-if="!canManage" theme="info" :message="t('adminConsole.denied')" />
    <template v-else>
      <Teleport to="#enterprise-toolbox-search" :disabled="!props.embedded">
        <t-input v-model="query" clearable :placeholder="t('menu.search')" :aria-label="t('menu.search')">
          <template #prefix-icon><t-icon name="search" /></template>
        </t-input>
      </Teleport>
      <t-alert v-if="error" theme="error" :message="error">
        <template #operation><t-button variant="text" @click="load">{{ t('common.retry') }}</t-button></template>
      </t-alert>

      <t-loading :loading="loading">
        <!-- 分组一：系统技能（内置技能，支持组总开关与单项开关） -->
        <section class="tool-group" data-skill-group="system">
          <header class="tool-group-header">
            <h3>{{ t('skillCatalog.groups.system') }} <span>{{ t('toolUi.selected', { selected: systemSelected, count: systemSkills.length }) }}</span></h3>
            <t-tag v-if="systemPartial" size="small" theme="warning">{{ t('toolUi.partial') }}</t-tag>
            <t-switch :value="systemEnabled" :disabled="!ready || !!busy || !systemSkills.length"
              role="switch" :aria-checked="systemEnabled" :tabindex="!ready || !!busy || !systemSkills.length ? -1 : 0"
              :loading="busy === 'group:system'" :aria-label="`${t('skillCatalog.groups.system')} · ${t('toolUi.master')}`"
              @keydown.space.prevent="toggleSystemSkills(systemSkills, !systemEnabled, 'group:system', t('skillCatalog.groups.system'))"
              @keydown.enter.prevent="toggleSystemSkills(systemSkills, !systemEnabled, 'group:system', t('skillCatalog.groups.system'))"
              @change="(value: boolean) => toggleSystemSkills(systemSkills, value, 'group:system', t('skillCatalog.groups.system'))" />
          </header>
          <article v-for="row in systemSkills" :key="`builtin:${row.name}`" class="tool-row skill-card" :class="{ disabled: row.disabled }">
            <div class="tool-heading">
              <strong>{{ row.name }}</strong>
              <t-tag v-if="row.version" variant="light">{{ t('nexusAgent.skillBinding.version', { version: row.version }) }}</t-tag>
              <t-tag variant="light" theme="primary">{{ t('toolbox.skills.badge.builtin') }}</t-tag>
              <t-tag v-if="row.execution === 'local'" variant="light" theme="warning">{{ t('nexusAgent.skillBinding.runsOnHost') }}</t-tag>
              <t-tag v-if="!row.model_invocable" variant="light">{{ t('nexusAgent.skillBinding.hiddenFromModel') }}</t-tag>
              <t-tag v-if="row.disabled" variant="light" theme="danger">{{ t('adminToolCatalog.off') }}</t-tag>
              <span class="spacer" />
              <t-switch :value="!row.disabled" :loading="busy === `skill:${row.name}`"
                role="switch" :aria-checked="!row.disabled" :tabindex="!ready || !!busy ? -1 : 0"
                :disabled="!ready || !!busy" :aria-label="row.name"
                @keydown.space.prevent="toggleSystemSkills([row], !!row.disabled, `skill:${row.name}`, row.name)"
                @keydown.enter.prevent="toggleSystemSkills([row], !!row.disabled, `skill:${row.name}`, row.name)"
                @change="(value: boolean) => toggleSystemSkills([row], value, `skill:${row.name}`, row.name)" />
            </div>
            <p>{{ row.description || t('adminSkillReview.noDescription') }}</p>
            <div class="tool-footer">
              <small v-if="row.run && !row.run.ok" class="warn-text">{{ t('toolbox.skills.runBlocked', { reason: row.run.reason }) }}</small>
              <small v-else-if="row.run?.ok">{{ t('toolbox.skills.runOk') }}</small>
              <span class="spacer" />
              <t-link theme="primary" size="small" @click="inspect(row)">{{ t('nexusAgent.mySkills.versions') }}</t-link>
              <t-link v-if="row.version" theme="primary" size="small" @click="download(row)">{{ t('toolbox.skills.export') }}</t-link>
            </div>
          </article>
          <div v-if="ready && !systemSkills.length" class="group-empty">{{ t('skillCatalog.emptySystem') }}</div>
        </section>

        <!-- 分组二：我的技能（当前企业已安装技能与个人私有技能/草稿） -->
        <section class="tool-group" data-skill-group="mine">
          <header class="tool-group-header">
            <h3>{{ t('skillCatalog.groups.mine') }} <span>{{ t('skillCatalog.count', { count: mineCount }) }}</span></h3>
          </header>
          <article v-for="row in spaceSkills" :key="`space:${row.name}`" class="tool-row skill-card" :class="{ disabled: row.disabled }">
            <div class="tool-heading">
              <strong>{{ row.name }}</strong>
              <t-tag v-if="row.version" variant="light">{{ t('nexusAgent.skillBinding.version', { version: row.version }) }}</t-tag>
              <t-tag variant="light" theme="primary">{{ t('consoleLayout.enterprise') }}</t-tag>
              <t-tag v-if="row.verdict === 'caution'" variant="light" theme="warning">{{ t('toolbox.skills.badge.caution') }}</t-tag>
              <t-tag v-if="row.verdict === 'dangerous'" variant="light" theme="danger">{{ t('toolbox.skills.badge.dangerous') }}</t-tag>
              <t-tag v-if="row.rescan_needed" variant="light" theme="warning">{{ t('toolbox.skills.badge.rescan') }}</t-tag>
            </div>
            <p>{{ row.description || t('adminSkillReview.noDescription') }}</p>
            <div class="tool-footer">
              <small v-if="usageLine(row.use_count, row.last_used_at)">{{ usageLine(row.use_count, row.last_used_at) }}</small>
              <span class="spacer" />
              <t-link theme="primary" size="small" @click="inspect(row)">{{ t('nexusAgent.mySkills.versions') }}</t-link>
              <t-link v-if="row.version" theme="primary" size="small" @click="download(row)">{{ t('toolbox.skills.export') }}</t-link>
            </div>
          </article>

          <article v-for="skill in filteredMySkills" :key="`personal:${personalKey(skill)}`" class="tool-row skill-card" :class="{ disabled: !isOffered(skill) }">
            <div class="tool-heading">
              <strong>{{ skill.name }}</strong>
              <t-tag v-if="skill.version" variant="light">{{ t('nexusAgent.skillBinding.version', { version: skill.version }) }}</t-tag>
              <t-tag variant="light" theme="warning">{{ t('skillCatalog.badge.personal') }}</t-tag>
              <t-tag v-if="skill.agent_name" variant="light">{{ skill.agent_name }}</t-tag>
              <t-tag v-if="skill.archived" variant="light" theme="danger">{{ t('nexusAgent.mySkills.badge.archived') }}</t-tag>
              <t-tag v-if="skill.superseded" variant="light" theme="warning">{{ t('nexusAgent.mySkills.badge.superseded') }}</t-tag>
              <t-tag v-if="skill.latest_state === 'failed'" variant="light" theme="danger">{{ t('nexusAgent.mySkills.badge.buildFailed') }}</t-tag>
            </div>
            <p>{{ skill.description || t('adminSkillReview.noDescription') }}</p>
            <div class="tool-footer">
              <small v-if="skill.latest_state === 'failed' && skill.latest_error" class="warn-text">{{ t('nexusAgent.mySkills.buildFailed', { reason: skill.latest_error }) }}</small>
              <small v-else-if="skill.version">{{ usageLine(skill.use_count, skill.last_used_at) }}</small>
              <span class="spacer" />
              <t-link theme="primary" size="small" @click="inspectPersonal(skill)">{{ t('nexusAgent.mySkills.versions') }}</t-link>
              <t-popconfirm v-if="isOffered(skill)" :content="t('nexusAgent.share.shareConfirm')"
                @confirm="runPersonalAction(`share:${personalKey(skill)}`, () => shareMySkill(tenant, skill.name, undefined, skill.agent_id), 'nexusAgent.share.shared')">
                <t-link theme="primary" size="small" :disabled="!!busy">{{ t('nexusAgent.share.share') }}</t-link>
              </t-popconfirm>
              <t-link v-if="skill.archived" theme="primary" size="small" :disabled="!!busy"
                @click="runPersonalAction(`restore:${personalKey(skill)}`, () => restoreMySkill(tenant, skill.name, skill.agent_id))">{{ t('nexusAgent.restore') }}</t-link>
              <t-popconfirm v-else :content="t('nexusAgent.mySkills.deleteConfirm')"
                @confirm="runPersonalAction(`archive:${personalKey(skill)}`, () => archiveMySkill(tenant, skill.name, skill.agent_id))">
                <t-link theme="danger" size="small" :disabled="!!busy">{{ t('nexusAgent.mySkills.delete') }}</t-link>
              </t-popconfirm>
            </div>
          </article>

          <article v-for="draft in filteredMyDrafts" :key="`draft:${personalKey(draft)}`" class="tool-row skill-card">
            <div class="tool-heading">
              <strong>{{ draft.name }}</strong>
              <t-tag variant="light" theme="warning">{{ t('nexusAgent.mySkills.drafts') }}</t-tag>
              <t-tag v-if="draft.agent_name" variant="light">{{ draft.agent_name }}</t-tag>
              <t-tag variant="light">{{ t('nexusAgent.mySkills.fileCount', { count: draft.files.length }) }}</t-tag>
            </div>
            <p>{{ t('nexusAgent.mySkills.draftNote') }}</p>
            <div class="tool-footer">
              <span class="spacer" />
              <t-popconfirm :content="t('nexusAgent.mySkills.discardConfirm')"
                @confirm="runPersonalAction(`draft:${personalKey(draft)}`, () => deleteMySkillDraft(tenant, draft.name, draft.agent_id))">
                <t-link theme="danger" size="small" :disabled="!!busy">{{ t('nexusAgent.mySkills.discard') }}</t-link>
              </t-popconfirm>
            </div>
          </article>

          <div v-if="ready && !mineCount" class="group-empty">{{ t('skillCatalog.emptyMine') }}</div>
        </section>

        <!-- 分组三：待审核技能（企业投稿队列，详情以安全纯文本在抽屉内审核） -->
        <section class="tool-group" data-skill-group="pending">
          <header class="tool-group-header">
            <h3>{{ t('skillCatalog.groups.pending') }} <span>{{ t('skillCatalog.count', { count: filteredSubmissions.length }) }}</span></h3>
            <t-button class="group-header-action" variant="text" size="small" :loading="submissionsLoading" :disabled="!!busy" @click="refreshSubmissions">
              {{ t('connectionUi.refresh') }}
            </t-button>
          </header>
          <t-alert v-if="submissionsError" class="group-alert" theme="error" :message="submissionsError" />
          <article v-for="row in filteredSubmissions" :key="row.id" class="tool-row skill-card">
            <div class="tool-heading">
              <strong>{{ row.name }}</strong>
              <t-tag variant="light" :theme="row.verdict === 'safe' ? 'success' : 'warning'">{{ row.verdict }}</t-tag>
              <t-tag v-if="row.updates_existing" variant="light" theme="primary">{{ t('nexusAgent.review.updatesExisting') }}</t-tag>
              <t-tag v-if="row.findings > 0" variant="light" theme="danger">{{ t('adminSkillReview.findingCount', { count: row.findings }) }}</t-tag>
              <span class="spacer" />
              <t-button size="small" variant="outline" :disabled="!!busy" @click="inspectSubmission(row)">{{ t('nexusAgent.review.open') }}</t-button>
            </div>
            <p>{{ row.description || t('adminSkillReview.noDescription') }}</p>
            <div class="tool-footer">
              <small>{{ row.created_at }} · {{ t('adminSkillReview.findingCount', { count: row.findings }) }}</small>
            </div>
          </article>
          <div v-if="!submissionsLoading && !submissionsError && !filteredSubmissions.length" class="group-empty">{{ t('adminSkillReview.empty') }}</div>
        </section>
      </t-loading>

      <!-- 安装技能抽屉 -->
      <SettingDrawer v-model:visible="installing" :title="t('consoleLayout.install')" hide-footer>
        <NexusSkillInstallPanel v-if="installing" :key="`${tenant}:${context.revision}`" :tenant-id="tenant" @installed="load" />
      </SettingDrawer>

      <!-- 库技能版本抽屉 -->
      <SettingDrawer :visible="!!selected" :title="selected?.name || ''" hide-footer
        @update:visible="(value: boolean) => { if (!value) clearDetail() }">
        <t-loading :loading="detailLoading">
          <p v-if="selected" class="drawer-desc">{{ selected.description || t('adminSkillReview.noDescription') }}</p>
          <ul class="version-list">
            <li v-for="version in versions" :key="version.version" class="version-item">
              <span>{{ t('nexusAgent.skillBinding.version', { version: version.version }) }}</span>
              <t-tag variant="light" size="small">{{ version.verdict }}</t-tag>
              <t-tag variant="light" size="small">{{ version.build_state }}</t-tag>
              <small>{{ version.created_at }}</small>
              <span class="spacer" />
              <t-link v-if="version.has_bundle && selected" theme="primary" size="small" @click="download(selected, version.version)">{{ t('toolbox.skills.export') }}</t-link>
              <t-link v-if="selected?.scope === 'space'" theme="primary" size="small" :disabled="!!busy" @click="rescan(version.version)">{{ t('toolbox.skills.rescan') }}</t-link>
            </li>
          </ul>
        </t-loading>
      </SettingDrawer>

      <!-- 个人私有技能版本抽屉 -->
      <SettingDrawer :visible="!!selectedPersonal" :title="selectedPersonal?.name || ''" hide-footer
        @update:visible="(value: boolean) => { if (!value) clearDetail() }">
        <t-loading :loading="detailLoading">
          <p v-if="selectedPersonal" class="drawer-desc">{{ selectedPersonal.description || t('adminSkillReview.noDescription') }}</p>
          <ul class="version-list">
            <li v-for="item in personalVersions" :key="item.version" class="version-item">
              <span>{{ t('nexusAgent.skillBinding.version', { version: item.version }) }}</span>
              <t-tag variant="light" size="small">{{ item.verdict }}</t-tag>
              <t-tag v-if="item.build_state !== 'ready'" variant="light" size="small" theme="warning">{{ item.build_state }}</t-tag>
              <small>{{ item.created_at.slice(0, 16).replace('T', ' ') }}</small>
              <span class="spacer" />
              <t-tag v-if="item.current" variant="light" size="small" theme="success">{{ t('nexusAgent.mySkills.current') }}</t-tag>
              <t-link v-else-if="item.build_state === 'ready' && selectedPersonal" theme="primary" size="small" :disabled="!!busy"
                @click="runPersonalAction(`rollback:${personalKey(selectedPersonal)}:${item.version}`, () => rollbackMySkill(tenant, selectedPersonal!.name, item.version, selectedPersonal!.agent_id), undefined, selectedPersonal)">
                {{ t('nexusAgent.mySkills.useThis') }}
              </t-link>
            </li>
          </ul>
        </t-loading>
      </SettingDrawer>

      <!-- 待审核技能详情抽屉（全部纯文本展示） -->
      <SettingDrawer :visible="!!selectedSubmissionId" :title="selectedSubmission?.name || t('adminSkillReview.title')" hide-footer
        @update:visible="(value: boolean) => { if (!value) clearDetail() }">
        <t-loading :loading="detailLoading">
          <t-alert v-if="reviewError" theme="error" :message="reviewError" class="drawer-alert" />
          <template v-if="selectedSubmission">
            <div class="review-meta">
              <t-tag :theme="selectedSubmission.scan.verdict === 'safe' ? 'success' : 'warning'" variant="light">{{ selectedSubmission.scan.verdict }}</t-tag>
              <p class="drawer-desc">{{ selectedSubmission.description || t('adminSkillReview.noDescription') }}</p>
            </div>
            <p class="drawer-notice">{{ selectedSubmission.notice }}</p>
            <t-alert v-if="selectedSubmission.library_moved" theme="warning" :message="t('adminSkillReview.libraryMoved')" class="drawer-alert" />
            <h4 class="drawer-heading">{{ t('adminSkillReview.scanFindings') }} <span>{{ selectedSubmission.scan.findings.length }}</span></h4>
            <div v-for="(finding, index) in selectedSubmission.scan.findings" :key="`${finding.rule}-${index}`" class="finding">
              <strong>{{ finding.severity }} · {{ finding.rule }}</strong>
              <code>{{ finding.path }}<span v-if="finding.line !== null">:{{ finding.line }}</span></code>
              <pre>{{ finding.excerpt }}</pre>
            </div>
            <p v-if="!selectedSubmission.scan.findings.length" class="drawer-desc">{{ t('adminSkillReview.noFindings') }}</p>
            <details class="review-block"><summary>{{ t('adminSkillReview.skillText') }}</summary><pre class="plain-text">{{ selectedSubmission.skill_md }}</pre></details>
            <details v-for="(content, path) in selectedSubmission.files" :key="path" class="review-block"><summary>{{ path }}</summary><pre class="plain-text">{{ content }}</pre></details>
            <details open class="review-block"><summary>{{ t('adminSkillReview.diff') }}</summary><pre class="plain-text diff">{{ selectedSubmission.diff }}</pre></details>
            <section v-if="selectedSubmission.state === 'pending'" class="decision">
              <div class="decision-actions">
                <t-button theme="primary" :disabled="!!busy || selectedSubmission.library_moved" @click="confirmApproveSubmission">{{ t('adminSkillReview.approve') }}</t-button>
                <t-button theme="danger" variant="outline" :disabled="!!busy || rejecting" @click="rejecting = true">{{ t('adminSkillReview.reject') }}</t-button>
              </div>
              <p v-if="selectedSubmission.library_moved" class="warn-text">{{ t('adminSkillReview.libraryMovedHint') }}</p>
              <div v-if="rejecting" class="reject-box">
                <label>{{ t('adminSkillReview.rejectReason') }}
                  <t-textarea v-model="reason" :maxlength="1000" :autosize="{ minRows: 3, maxRows: 6 }" :disabled="!!busy" />
                </label>
                <div class="decision-actions">
                  <t-button variant="text" :disabled="!!busy" @click="rejecting = false; reason = ''">{{ t('common.cancel') }}</t-button>
                  <t-button theme="danger" :loading="!!busy" :disabled="!!busy || !reason.trim()" @click="rejectSubmission">{{ t('adminSkillReview.confirmReject') }}</t-button>
                </div>
              </div>
            </section>
          </template>
        </t-loading>
      </SettingDrawer>
    </template>
  </section>
</template>

<style scoped lang="less">
@import (reference) '@nexus-web/core/styles/provider-card.less';
.skill-catalog-page { min-width: 0; }
.section-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.section-header h2 { margin: 0 0 4px; }
.section-header p { margin: 0; color: var(--td-text-color-secondary); }
.tool-group { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 12px; margin-top: 20px; }
.tool-group-header { grid-column: 1 / -1; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.tool-group-header > .t-switch, .group-header-action { margin-left: auto; }
.tool-group h3 { display: flex; align-items: baseline; gap: 8px; margin: 0 0 8px; font-size: var(--app-text-md); }
.tool-group h3 span, .tool-row p, .tool-row small { color: var(--td-text-color-secondary); }
.tool-group h3 span, .tool-row small { font-size: var(--app-text-xs); font-weight: normal; }
.tool-row { .provider-card(); display: flex; flex-direction: column; padding: 14px 16px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-md); background: var(--td-bg-color-container); margin-bottom: 8px; }
.tool-row.disabled { opacity: .72; }
.tool-heading { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.tool-heading strong { overflow-wrap: anywhere; font-family: inherit; }
.spacer { flex: 1; }
.tool-row p { margin: 8px 0 4px; line-height: 1.5; overflow-wrap: anywhere; }
.tool-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; margin-top: auto; padding-top: 4px; min-height: 22px; }
.group-empty { grid-column: 1 / -1; padding: 14px 16px; border: 1px dashed var(--td-component-stroke); border-radius: var(--app-radius-md); color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.group-alert { grid-column: 1 / -1; }
.warn-text { color: var(--td-warning-color); }
.drawer-alert { margin-bottom: 12px; }
.drawer-desc, .drawer-notice { margin: 0 0 12px; color: var(--td-text-color-secondary); line-height: 1.5; overflow-wrap: anywhere; }
.drawer-heading { margin: 16px 0 8px; font-size: var(--app-text-md); }
.drawer-heading span { color: var(--td-text-color-secondary); font-weight: normal; font-size: var(--app-text-xs); }
.review-meta { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; margin-bottom: 8px; }
.version-list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 8px; }
.version-item { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px 12px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-sm); }
.version-item small { color: var(--td-text-color-secondary); font-size: var(--app-text-xs); }
.finding { margin: 8px 0; padding: 12px; border-left: 3px solid var(--td-warning-color); background: var(--td-bg-color-secondarycontainer); }
.finding strong, .finding code { display: block; overflow-wrap: anywhere; }
.finding pre, .plain-text { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; line-height: 1.55; margin: 6px 0 0; }
.plain-text { max-height: 360px; overflow: auto; padding: 12px; background: var(--td-bg-color-secondarycontainer); border-radius: var(--app-radius-sm); }
.diff { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: var(--app-text-sm); }
.review-block { margin: 12px 0; }
.review-block summary { cursor: pointer; font-weight: 600; }
.decision, .reject-box { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--td-component-stroke); }
.decision-actions { display: flex; gap: 10px; flex-wrap: wrap; }
.reject-box label { display: grid; gap: 8px; margin-bottom: 12px; }
</style>
