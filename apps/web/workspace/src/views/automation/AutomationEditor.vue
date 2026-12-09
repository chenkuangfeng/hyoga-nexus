<template>
  <SettingsModalShell :visible="visible"
    :title="automation ? t('automation.editor.editTitle') : t('automation.editor.createTitle')"
    v-model="section" :nav-groups="navGroups" :z-index="1000" @close="modalShell.requestClose">
    <div class="content-wrapper">
      <!-- 任务内容（核心必填 + 运行频率） -->
      <div v-show="section === 'basic'" class="section">
        <div class="section-header">
          <h2>任务内容</h2>
          <p class="section-description">设置自动任务的目标、执行智能体与触发计划；如需使用技能，直接在指令中描述即可。</p>
        </div>
        <div class="settings-group">
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.name') }}<span class="required">*</span></label>
              <p class="desc">{{ t('automation.editor.nameDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-input v-model="form.name" :maxlength="120" :placeholder="t('automation.editor.namePlaceholder')" />
            </div>
          </div>
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.nexus.agent') }}<span v-if="!automation" class="required">*</span></label>
              <p class="desc">{{ t('automation.nexus.agentHelp') }}</p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.agent_id" :disabled="!!automation" :loading="agentsLoading"
                :placeholder="t('automation.nexus.agentPlaceholder')" :options="agentOptions" />
            </div>
          </div>
          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ t('automation.fields.instruction') }}<span class="required">*</span></label>
              <p class="desc">描述每次触发时智能体要做的事情，可直接写明需要使用的技能、知识库与期望输出（如生成报告或表格文件）。</p>
            </div>
            <div class="setting-control setting-control-full automation-editor__stack">
              <t-textarea v-model="form.instruction" :autosize="{ minRows: 5, maxRows: 14 }" :maxlength="4000"
                :placeholder="t('automation.editor.instructionPlaceholder')" />
              <p class="automation-editor__hint">
                {{ t('automation.editor.variablesHint') }}
                <code v-for="tag in VARIABLE_TAGS" :key="tag">{{ tag }}</code>
              </p>
            </div>
          </div>

          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ t('automation.editor.frequency') }}<span class="required">*</span></label>
            </div>
            <div class="setting-control setting-control-full">
              <div class="automation-editor__frequency" role="group" :aria-label="t('automation.editor.frequency')">
                <label v-for="kind in KINDS" :key="kind" class="automation-editor__frequency-option">
                  <input v-model="schedule.kind" type="radio" name="automation-frequency" :value="kind" />
                  <span>{{ t(`automation.schedule.kinds.${kind}`) }}</span>
                </label>
              </div>
            </div>
          </div>

          <div v-if="schedule.kind === 'weekly'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.editor.weekdays') }}</label>
            </div>
            <div class="setting-control">
              <t-checkbox-group v-model="schedule.days" class="automation-editor__days">
                <t-checkbox v-for="day in WEEK" :key="day" :value="day">{{ weekdayName(day, locale) }}</t-checkbox>
              </t-checkbox-group>
            </div>
          </div>

          <div v-if="schedule.kind === 'monthly'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.schedule.dayOfMonth') }}</label>
              <p class="desc">{{ t('automation.editor.dayOfMonthDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-input-number v-model="schedule.day" :min="1" :max="31" theme="column" />
            </div>
          </div>

          <div v-if="schedule.kind === 'interval'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.nexus.intervalLabel') }}</label>
              <p class="desc">{{ t('automation.nexus.intervalHint', { min: MIN_INTERVAL_MINUTES }) }}</p>
            </div>
            <div class="setting-control">
              <t-input-number v-model="schedule.every" :min="MIN_INTERVAL_MINUTES" :max="43200" :step="5" :decimal-places="0"
                theme="row" :allow-input-over-limit="false" :aria-label="t('automation.nexus.intervalLabel')" />
            </div>
          </div>

          <div v-else-if="schedule.kind === 'hourly'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.schedule.atMinute') }}</label>
            </div>
            <div class="setting-control">
              <t-input-number v-model="schedule.minute" :min="0" :max="59" theme="column" />
            </div>
          </div>

          <div v-else-if="schedule.kind === 'once'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.editor.runAt') }}</label>
            </div>
            <div class="setting-control">
              <t-date-picker v-model="schedule.at" enable-time-picker format="YYYY-MM-DD HH:mm"
                value-type="YYYY-MM-DD HH:mm" :placeholder="t('automation.schedule.pickTime')" />
            </div>
          </div>

          <div v-else-if="schedule.kind === 'custom'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.editor.cron') }}</label>
              <p class="desc">{{ t('automation.schedule.customHint') }}</p>
            </div>
            <div class="setting-control">
              <t-input v-model="schedule.expr" class="automation-editor__mono" placeholder="0 9 * * 1-5" />
            </div>
          </div>

          <div v-else class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.editor.timeOfDay') }}</label>
            </div>
            <div class="setting-control">
              <t-time-picker v-model="clock" format="HH:mm" :clearable="false" />
            </div>
          </div>

          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>{{ t('automation.schedule.nextRuns') }} <span class="automation-editor__tz-badge">{{ timezone }}</span></label>
            </div>
            <div class="setting-control setting-control-full">
              <div class="automation-editor__preview" :class="{ 'is-error': previewError }" aria-live="polite">
                <template v-if="previewError">
                  <t-icon name="error-circle" size="16px" /> {{ previewError }}
                </template>
                <ul v-else-if="previewRuns.length" class="automation-editor__runs">
                  <li v-for="run in previewRuns" :key="run">
                    <t-icon name="time" size="14px" /> {{ formatInZone(run, timezone, locale) }}
                  </li>
                </ul>
                <span v-else-if="previewLoading">{{ t('common.loading') }}</span>
                <span v-else class="automation-editor__muted">{{ t('automation.editor.previewEmpty') }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 通知与推送 -->
      <div v-show="section === 'notify'" class="section">
        <div class="section-header">
          <h2>通知与推送</h2>
          <p class="section-description">选择已配置的 IM 渠道接收结果与生成附件，或配置站内通知与免打扰时段。</p>
        </div>
        <div class="settings-group">
          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.notifyOnSuccess') }}</label>
              <p class="desc">{{ t('automation.editor.notifyHint') }}</p>
            </div>
            <div class="setting-control">
              <t-switch v-model="form.notify_on_success" />
            </div>
          </div>

          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>IM 渠道推送</label>
              <p class="desc">从当前空间已配置的 IM 渠道中选择接收目标；企业微信、微信、QQ、飞书与钉钉支持附带发送本次运行生成的附件。</p>
            </div>
            <div class="setting-control setting-control-full">
              <div v-if="channelsLoading" class="automation-editor__im-empty">
                <t-loading size="small" /> <span>正在加载已配置的 IM 渠道…</span>
              </div>
              <div v-else-if="channelsError" class="automation-editor__im-empty">
                <span>{{ channelsError }}</span>
                <t-button size="small" variant="text" theme="primary" @click="loadOptions">重试</t-button>
              </div>
              <div v-else-if="!imChannelRows.length" class="automation-editor__im-empty">
                <span>暂无已配置的 IM 渠道。可先在「设置 → IM 连接」中配置企业微信、微信、QQ、飞书或钉钉。</span>
              </div>
              <ul v-else class="automation-editor__im-list">
                <li v-for="item in imChannelRows" :key="item.id" class="automation-editor__im-item"
                  :class="{ 'is-selected': isImSelected(item.id), 'is-disabled': !item.selectable }">
                  <div class="automation-editor__im-main">
                    <t-checkbox
                      :checked="isImSelected(item.id)"
                      :disabled="!item.selectable && !isImSelected(item.id)"
                      @change="(checked: boolean) => toggleImChannel(item, checked)"
                    >
                      <span class="automation-editor__im-name">{{ item.name }}</span>
                    </t-checkbox>
                    <div class="automation-editor__im-tags">
                      <t-tag size="small" variant="light">{{ channelKindLabel(item.kind) }}</t-tag>
                      <t-tag size="small" variant="outline">{{ item.personal_binding ? '个人' : '企业' }}</t-tag>
                      <t-tag v-if="channelStatusTag(item)" size="small" :theme="channelStatusTag(item)!.theme" variant="light">
                        {{ channelStatusTag(item)!.label }}
                      </t-tag>
                    </div>
                  </div>
                  <div v-if="isImSelected(item.id)" class="automation-editor__im-options">
                    <t-checkbox
                      v-if="item.attachmentSupported"
                      :checked="getImSelection(item.id)?.send_attachments ?? false"
                      @change="(checked: boolean) => setImSendAttachments(item.id, checked)"
                    >
                      同步发送本次运行生成的附件
                    </t-checkbox>
                    <t-select
                      size="small"
                      class="automation-editor__im-events"
                      :model-value="getImEventPreset(item.id)"
                      :options="IM_EVENT_PRESET_OPTIONS"
                      @update:model-value="(val: unknown) => setImEventPreset(item.id, String(val ?? 'all'))"
                    />
                  </div>
                </li>
              </ul>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>启用活跃时段（免打扰）</label>
              <p class="desc">限制任务在指定时段运行或延后外部推送，避免夜间打扰。</p>
            </div>
            <div class="setting-control">
              <t-switch v-model="activeHoursEnabled" />
            </div>
          </div>
          <div v-show="activeHoursEnabled">
            <div class="setting-row">
              <div class="setting-info">
                <label>活跃时段窗口</label>
                <p class="desc">按任务时区计算，支持跨午夜窗口。</p>
              </div>
              <div class="setting-control automation-editor__range">
                <t-time-picker v-model="activeHoursStart" format="HH:mm" :clearable="false" />
                <span>至</span>
                <t-time-picker v-model="activeHoursEnd" format="HH:mm" :clearable="false" />
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <label>非活跃时段策略</label>
              </div>
              <div class="setting-control">
                <t-select v-model="activeHoursPolicy">
                  <t-option value="defer_notify" label="照常运行，外部通知延后至活跃时段发出" />
                  <t-option value="skip_run" label="跳过该次触发，不运行任务" />
                </t-select>
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>结果推送 Webhook URL</label>
              <p class="desc">可选。任务完成或失败时经安全出站通道 POST JSON 摘要至该地址。</p>
            </div>
            <div class="setting-control">
              <t-input v-model="webhookUrl" :placeholder="WEBHOOK_PLACEHOLDER" clearable />
            </div>
          </div>
        </div>
      </div>

      <!-- 高级设置（低频默认已优化） -->
      <div v-show="section === 'advanced'" class="section">
        <div class="section-header">
          <h2>高级设置</h2>
          <p class="section-description">以下配置均有安全默认值，按需调整即可。</p>
        </div>
        <div class="settings-group">
          <div class="setting-row">
            <div class="setting-info">
              <label>执行权限模式</label>
              <p class="desc">
                {{ form.access_level === 'auto_write'
                  ? '全自动放行常规写类工具（无需人工审批）；高危参数守卫与破坏性工具仍会被拦截。'
                  : '只读模式：仅允许检索、查询与分析类工具，拒绝所有写类与破坏性操作。' }}
              </p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.access_level">
                <t-option value="read_only" label="仅只读（默认安全）" />
                <t-option value="auto_write" label="自动执行写操作（免审批）" />
              </t-select>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.sessionMode') }}</label>
              <p class="desc">{{ t(`automation.editor.sessionModeDesc.${form.session_mode}`) }}</p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.session_mode">
                <t-option value="per_run" :label="t('automation.sessionMode.per_run')" />
                <t-option value="persistent" :label="t('automation.sessionMode.persistent')" />
              </t-select>
            </div>
          </div>
          <div v-if="form.session_mode === 'per_run'" class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.carryLastResult') }}</label>
              <p class="desc">{{ t('automation.editor.carryDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-switch v-model="form.carry_last_result" />
            </div>
          </div>

          <div class="setting-row setting-row-vertical">
            <div class="setting-info">
              <label>自然语言停止条件</label>
              <p class="desc">满足该条件时，智能体会自动汇报并停止后续定时调度（例如“当目标达成并完成汇报后停止”）。</p>
            </div>
            <div class="setting-control setting-control-full">
              <t-input v-model="stopCondition" :maxlength="500" placeholder="留空表示持续按计划运行" clearable />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.timezone') }}</label>
              <p class="desc">{{ t('automation.editor.timezoneDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-select v-model="timezone" filterable>
                <t-option v-for="zone in zones" :key="zone" :value="zone" :label="zone" />
              </t-select>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.overlapPolicy') }}</label>
            </div>
            <div class="setting-control">
              <t-select v-model="form.overlap_policy">
                <t-option value="skip" :label="t('automation.overlap.skip')" />
                <t-option value="queue" :label="t('automation.overlap.queue')" />
              </t-select>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.misfirePolicy') }}</label>
              <p class="desc">{{ t('automation.editor.misfireDesc') }}</p>
            </div>
            <div class="setting-control">
              <t-select v-model="form.misfire_policy">
                <t-option value="skip" :label="t('automation.misfire.skip')" />
                <t-option value="run_once" :label="t('automation.misfire.run_once')" />
              </t-select>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>{{ t('automation.fields.maxDuration') }}</label>
              <p class="desc">{{ t('automation.editor.maxDurationDesc') }}</p>
            </div>
            <div class="setting-control">
              <div class="automation-editor__number">
                <t-input-number v-model="maxMinutes" :min="1" :max="240" :step="1" :decimal-places="0"
                  theme="row" :allow-input-over-limit="false" :aria-label="t('automation.fields.maxDuration')" />
                <span>{{ t('automation.units.minutes') }}</span>
              </div>
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>连续失败熔断阈值</label>
              <p class="desc">连续失败达到该次数后自动暂停任务并通知（设为 0 则关闭自动暂停）。</p>
            </div>
            <div class="setting-control">
              <t-input-number v-model="form.max_consecutive_failures" :min="0" :max="20" :step="1" :decimal-places="0" theme="row" />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>最大运行总次数</label>
              <p class="desc">可选。达到该次数后任务自动完成并停止调度。</p>
            </div>
            <div class="setting-control">
              <t-input-number v-model="maxRuns" :min="1" :max="100000" :step="1" :decimal-places="0" theme="row" placeholder="不限" />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>串联上游任务</label>
              <p class="desc">可选。运行时自动注入所选任务最近一次成功结果作为参考上下文。</p>
            </div>
            <div class="setting-control">
              <t-select v-model="contextFromJobId" clearable placeholder="不串联上游任务" :options="upstreamOptions" />
            </div>
          </div>

          <div class="setting-row">
            <div class="setting-info">
              <label>任务说明</label>
              <p class="desc">可选，用于补充说明该自动任务的业务用途。</p>
            </div>
            <div class="setting-control">
              <t-input v-model="form.description" :maxlength="500" placeholder="例如：每日盘后汇总重点标的公告并推送" />
            </div>
          </div>
        </div>
      </div>
    </div>

    <template #footer-note>
      <p v-if="previewRuns.length && !previewError" class="automation-editor__next-run">
        <t-icon name="time" size="14px" />
        <span>{{ t('automation.fields.nextRun') }}</span>
        <time :datetime="previewRuns[0]">{{ formatInZone(previewRuns[0], timezone, locale) }}</time>
      </p>
    </template>
    <template #footer>
      <t-button theme="default" variant="outline" @click="modalShell.requestClose">{{ t('common.cancel') }}</t-button>
      <t-button theme="primary" :loading="saving" @click="save">
        {{ automation ? t('common.save') : t('common.create') }}
      </t-button>
    </template>
  </SettingsModalShell>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { MessagePlugin } from 'tdesign-vue-next'
import SettingsModalShell from '@nexus-web/core/components/SettingsModalShell.vue'
import { useModalShell } from '@nexus-web/core/composables/useModalShell'
import {
  createAutomation,
  listAutomations,
  updateAutomation,
  validateAutomationTrigger,
  type Automation,
  type AutomationAccessLevel,
  type AutomationDeliveryTarget,
  type AutomationInput,
} from '@nexus-web/core/api/automation'
import {
  browserTimezone,
  defaultScheduleForm,
  formatInZone,
  MIN_INTERVAL_MINUTES,
  scheduleFormFromTrigger,
  timezoneOptions,
  triggerFromScheduleForm,
  weekdayName,
  type ScheduleKind,
} from '@/utils/automationSchedule'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { listNexusAgents, type NexusAgent } from '@nexus-web/core/api/nexus-agents'
import { listMyIMConnections } from '@nexus-web/core/api/im-connections'
import type { AgentChannel, ChannelKind, ChannelStatus } from '@nexus-web/core/api/enterprise-connections'

const props = defineProps<{
  visible: boolean
  automation: Automation | null
}>()
const emit = defineEmits<{ 'update:visible': [value: boolean]; saved: [value: Automation] }>()

const { t, locale } = useI18n()
const authStore = useAuthStore()

type Section = 'basic' | 'notify' | 'advanced'

interface SelectedImTarget {
  channel_id: string
  send_attachments: boolean
  on_events: Array<'completed' | 'failed' | 'paused'>
}

interface ImChannelRow {
  id: string
  name: string
  kind: ChannelKind | string
  status: ChannelStatus | string
  personal_binding: boolean
  proactiveSupported: boolean
  attachmentSupported: boolean
  accountBound: boolean
  selectable: boolean
  missing?: boolean
}

const PROACTIVE_IM_KINDS = new Set<string>([
  'wecom_app', 'wechat', 'qq', 'feishu', 'lark', 'dingtalk',
  'slack', 'telegram', 'mattermost', 'yunzhijia',
])
const ATTACHMENT_IM_KINDS = new Set<string>(['wecom_app', 'wechat', 'qq', 'feishu', 'lark', 'dingtalk'])
const CHANNEL_KIND_LABELS: Record<string, string> = {
  wecom_app: '企业微信',
  wecom_bot: '企业微信机器人',
  wechat: '微信',
  qq: 'QQ',
  feishu: '飞书',
  lark: 'Lark',
  dingtalk: '钉钉',
  slack: 'Slack',
  telegram: 'Telegram',
  mattermost: 'Mattermost',
  yunzhijia: '云之家',
}

const VARIABLE_TAGS = ['now', 'last_run_at', 'last_success_at', 'run_id', 'automation_name']
  .map((name) => `{{${name}}}`)
const KINDS: ScheduleKind[] = ['interval', 'daily', 'weekly', 'weekdays', 'monthly', 'hourly', 'once', 'custom']
const WEEK = [1, 2, 3, 4, 5, 6, 0]

const section = ref<Section>('basic')
const navGroups = computed(() => [
  {
    key: 'main',
    label: '配置',
    items: [
      { key: 'basic', label: '任务内容', icon: 'edit-1' },
      { key: 'notify', label: '通知与推送', icon: 'notification' },
      { key: 'advanced', label: '高级设置', icon: 'setting' },
    ],
  },
])

const blank = () => ({
  name: '',
  description: '',
  agent_id: '',
  model_id: '',
  instruction: '',
  session_mode: 'per_run' as 'per_run' | 'persistent',
  carry_last_result: false,
  misfire_policy: 'skip' as 'skip' | 'run_once',
  overlap_policy: 'skip' as 'skip' | 'queue',
  access_level: 'read_only' as AutomationAccessLevel,
  max_consecutive_failures: 3,
  notify_on_success: false,
})

const form = reactive(blank())
const schedule = reactive(defaultScheduleForm())
const timezone = ref(browserTimezone())
const maxMinutes = ref(30)
const maxRuns = ref<number | undefined>(undefined)
const activeHoursEnabled = ref(false)
const activeHoursStart = ref('08:30')
const activeHoursEnd = ref('22:00')
const activeHoursPolicy = ref<'defer_notify' | 'skip_run'>('defer_notify')
const webhookUrl = ref('')
const selectedImTargets = ref<SelectedImTarget[]>([])
const stopCondition = ref('')
const contextFromJobId = ref<string>('')
const saving = ref(false)

const zones = computed(() => timezoneOptions(timezone.value))

const agents = ref<NexusAgent[]>([])
const agentsLoading = ref(false)
const ownJobs = ref<Automation[]>([])
const imChannels = ref<AgentChannel[]>([])
const channelsLoading = ref(false)
const channelsError = ref('')

const agentOptions = computed(() => {
  const list = agents.value.filter(agent => agent.status === 'active').map(agent => ({ value: agent.id, label: agent.name }))
  const current = props.automation?.agent_id
  if (current && !list.some(item => item.value === current)) list.push({ value: current, label: props.automation?.agent_name || current })
  return list
})

const upstreamOptions = computed(() =>
  ownJobs.value
    .filter(item => item.id !== props.automation?.id)
    .map(item => ({ value: item.id, label: item.name })),
)

const imChannelRows = computed<ImChannelRow[]>(() => {
  const visibleChannels = imChannels.value.filter(ch => ch.status !== 'rejected')
  const rows: ImChannelRow[] = visibleChannels.map(ch => {
    const proactiveSupported = PROACTIVE_IM_KINDS.has(ch.kind)
    return {
      id: ch.id,
      name: ch.name || channelKindLabel(ch.kind),
      kind: ch.kind,
      status: ch.status,
      personal_binding: Boolean(ch.personal_binding),
      proactiveSupported,
      attachmentSupported: ATTACHMENT_IM_KINDS.has(ch.kind),
      accountBound: ch.personal_binding ? Boolean(ch.bound) : Boolean(ch.member_bound),
      selectable: ch.status === 'active' && proactiveSupported,
    }
  })
  const knownIds = new Set(rows.map(r => r.id))
  for (const selected of selectedImTargets.value) {
    if (!knownIds.has(selected.channel_id)) {
      rows.push({
        id: selected.channel_id,
        name: `已选渠道 (${selected.channel_id.slice(0, 8)})`,
        kind: '',
        status: 'missing',
        personal_binding: false,
        proactiveSupported: false,
        attachmentSupported: false,
        accountBound: false,
        selectable: false,
        missing: true,
      })
    }
  }
  return rows
})

const WEBHOOK_PLACEHOLDER = 'https://example.com/hooks/nexus'
const IM_EVENT_PRESET_OPTIONS = [
  { value: 'all', label: '完成与失败时推送' },
  { value: 'completed', label: '仅完成时推送' },
  { value: 'failed', label: '仅失败/暂停时推送' },
]

function channelKindLabel(kind: string): string {
  return CHANNEL_KIND_LABELS[kind] || kind || 'IM'
}

function channelStatusTag(row: ImChannelRow): { theme: 'warning' | 'danger'; label: string } | null {
  if (row.missing) return { theme: 'danger', label: '渠道已失效' }
  if (!row.proactiveSupported) return { theme: 'warning', label: '仅支持对话回复' }
  if (row.status === 'expired') return { theme: 'danger', label: row.kind === 'wechat' ? '登录已过期，需重新扫码' : '授权已过期' }
  if (row.status === 'binding') return { theme: 'warning', label: row.kind === 'wechat' ? '待扫码绑定' : '待绑定' }
  if (row.status === 'pending_review') return { theme: 'warning', label: '待审核' }
  if (row.status === 'disabled') return { theme: 'warning', label: '已停用' }
  if (!row.accountBound) return { theme: 'warning', label: '账号未绑定' }
  return null
}

function isImSelected(channelId: string): boolean {
  return selectedImTargets.value.some(item => item.channel_id === channelId)
}

function getImSelection(channelId: string): SelectedImTarget | undefined {
  return selectedImTargets.value.find(item => item.channel_id === channelId)
}

function toggleImChannel(row: ImChannelRow, checked: boolean) {
  if (checked) {
    if (!isImSelected(row.id)) {
      selectedImTargets.value = [
        ...selectedImTargets.value,
        {
          channel_id: row.id,
          send_attachments: row.attachmentSupported,
          on_events: ['completed', 'failed'],
        },
      ]
    }
  } else {
    selectedImTargets.value = selectedImTargets.value.filter(item => item.channel_id !== row.id)
  }
}

function setImSendAttachments(channelId: string, checked: boolean) {
  selectedImTargets.value = selectedImTargets.value.map(item =>
    item.channel_id === channelId ? { ...item, send_attachments: checked } : item,
  )
}

function getImEventPreset(channelId: string): 'all' | 'completed' | 'failed' {
  const events = getImSelection(channelId)?.on_events ?? ['completed', 'failed']
  const hasCompleted = events.includes('completed')
  const hasFailed = events.includes('failed') || events.includes('paused')
  if (hasCompleted && !hasFailed) return 'completed'
  if (!hasCompleted && hasFailed) return 'failed'
  return 'all'
}

function setImEventPreset(channelId: string, preset: string) {
  const on_events: Array<'completed' | 'failed' | 'paused'> =
    preset === 'completed'
      ? ['completed']
      : preset === 'failed'
        ? ['failed', 'paused']
        : ['completed', 'failed']
  selectedImTargets.value = selectedImTargets.value.map(item =>
    item.channel_id === channelId ? { ...item, on_events } : item,
  )
}

async function loadOptions() {
  const tenantId = String(authStore.effectiveTenantId || '')
  agentsLoading.value = true
  channelsLoading.value = Boolean(tenantId)
  channelsError.value = ''

  const loadAgentsTask = (async () => {
    try {
      agents.value = await listNexusAgents(tenantId)
    } catch {
      agents.value = []
    } finally {
      agentsLoading.value = false
    }
  })()

  const loadJobsTask = (async () => {
    try {
      const jobRes = await listAutomations('mine')
      ownJobs.value = jobRes?.data ?? []
    } catch {
      ownJobs.value = []
    }
  })()

  const loadChannelsTask = (async () => {
    if (!tenantId) {
      imChannels.value = []
      channelsLoading.value = false
      return
    }
    try {
      const { enterprise, personal } = await listMyIMConnections(tenantId)
      imChannels.value = [...personal, ...enterprise]
    } catch {
      imChannels.value = []
      channelsError.value = '加载已配置 IM 渠道失败，请稍后重试。'
    } finally {
      channelsLoading.value = false
    }
  })()

  await Promise.all([loadAgentsTask, loadJobsTask, loadChannelsTask])
}

const clock = computed({
  get: () => `${String(schedule.hour).padStart(2, '0')}:${String(schedule.minute).padStart(2, '0')}`,
  set: (v: string) => {
    const [h, m] = String(v || '').split(':').map(Number)
    if (Number.isFinite(h)) schedule.hour = h
    if (Number.isFinite(m)) schedule.minute = m
  },
})

const trigger = computed(() => triggerFromScheduleForm(schedule, timezone.value))

function close() {
  emit('update:visible', false)
}

const modalShell = useModalShell({
  visible: () => props.visible,
  close,
  snapshot: () => ({
    form, schedule, timezone: timezone.value, maxMinutes: maxMinutes.value,
    maxRuns: maxRuns.value, activeHoursEnabled: activeHoursEnabled.value,
    activeHoursStart: activeHoursStart.value, activeHoursEnd: activeHoursEnd.value,
    activeHoursPolicy: activeHoursPolicy.value, webhookUrl: webhookUrl.value,
    selectedImTargets: selectedImTargets.value,
    stopCondition: stopCondition.value, contextFromJobId: contextFromJobId.value,
  }),
})

watch(() => props.visible, (open) => {
  if (!open) return
  const a = props.automation
  section.value = 'basic'
  Object.assign(form, blank())
  Object.assign(schedule, defaultScheduleForm())
  timezone.value = browserTimezone()
  maxMinutes.value = 30
  maxRuns.value = undefined
  activeHoursEnabled.value = false
  activeHoursStart.value = '08:30'
  activeHoursEnd.value = '22:00'
  activeHoursPolicy.value = 'defer_notify'
  webhookUrl.value = ''
  selectedImTargets.value = []
  stopCondition.value = ''
  contextFromJobId.value = ''
  if (a) {
    Object.assign(form, {
      name: a.name,
      description: a.description || '',
      agent_id: a.agent_id || '',
      model_id: a.model_id || '',
      instruction: a.instruction,
      session_mode: a.session_mode,
      carry_last_result: a.carry_last_result,
      misfire_policy: a.misfire_policy,
      overlap_policy: a.overlap_policy,
      access_level: a.access_level === 'auto_write' ? 'auto_write' : 'read_only',
      max_consecutive_failures: a.max_consecutive_failures ?? 3,
      notify_on_success: a.notify_on_success,
    })
    Object.assign(schedule, scheduleFormFromTrigger(a.trigger))
    timezone.value = a.trigger.timezone || 'UTC'
    maxMinutes.value = a.limits?.max_duration_minutes || 30
    maxRuns.value = typeof a.max_runs === 'number' ? a.max_runs : undefined
    if (a.active_hours?.start && a.active_hours?.end) {
      activeHoursEnabled.value = true
      activeHoursStart.value = a.active_hours.start
      activeHoursEnd.value = a.active_hours.end
      activeHoursPolicy.value = a.active_hours.policy || 'defer_notify'
    }
    const targets = a.delivery_config?.targets || []
    const existingWebhook = targets.find(item => item.kind === 'webhook')
    webhookUrl.value = existingWebhook?.url || ''
    selectedImTargets.value = targets
      .filter(item => item.kind === 'im_channel' && item.channel_id)
      .map(item => ({
        channel_id: String(item.channel_id),
        send_attachments: Boolean(item.send_attachments),
        on_events: item.on_events?.length ? [...item.on_events] : ['completed', 'failed'],
      }))
    stopCondition.value = a.stop_condition || ''
    contextFromJobId.value = a.context_from_job_id || ''
  }
  previewRuns.value = []
  previewError.value = ''
  if (open) void loadOptions()
  modalShell.markClean()
}, { immediate: true })

watch(() => authStore.effectiveTenantId, (next, prev) => {
  if (props.visible && next && next !== prev) void loadOptions()
})

const previewRuns = ref<string[]>([])
const previewError = ref('')
const previewLoading = ref(false)
let previewSeq = 0
let previewTimer: ReturnType<typeof setTimeout> | undefined

watch([trigger, () => props.visible], () => {
  clearTimeout(previewTimer)
  const current = trigger.value
  previewRuns.value = []
  previewError.value = ''
  if (!props.visible || !current) return
  previewLoading.value = true
  const seq = ++previewSeq
  previewTimer = setTimeout(async () => {
    try {
      const res = await validateAutomationTrigger(current)
      if (seq === previewSeq) previewRuns.value = res.data?.next_runs ?? []
    } catch (e: any) {
      if (seq === previewSeq) previewError.value = e?.message || t('automation.schedule.invalid')
    } finally {
      if (seq === previewSeq) previewLoading.value = false
    }
  }, 400)
}, { deep: true })

function firstProblem(): [Section, string] | null {
  if (!form.name.trim()) return ['basic', t('automation.editor.errors.name')]
  if (!props.automation && !form.agent_id) return ['basic', t('automation.nexus.agentRequired')]
  if (!form.instruction.trim()) return ['basic', t('automation.editor.errors.instruction')]
  if (!trigger.value || previewError.value) return ['basic', previewError.value || t('automation.editor.errors.schedule')]
  return null
}

async function save() {
  const problem = firstProblem()
  if (problem) {
    section.value = problem[0]
    MessagePlugin.warning(problem[1])
    return
  }
  saving.value = true
  const imTargets: AutomationDeliveryTarget[] = selectedImTargets.value.map(item => ({
    key: `im-${item.channel_id}`,
    kind: 'im_channel',
    channel_id: item.channel_id,
    recipient_mode: 'owner',
    send_attachments: item.send_attachments,
    on_events: item.on_events,
  }))
  const trimmedWebhook = webhookUrl.value.trim()
  const targets: AutomationDeliveryTarget[] = trimmedWebhook
    ? [...imTargets, { key: 'webhook-primary', kind: 'webhook', url: trimmedWebhook, on_events: ['completed', 'failed'] }]
    : imTargets
  const input: AutomationInput = {
    ...form,
    agent_id: form.agent_id || undefined,
    name: form.name.trim(),
    description: form.description.trim(),
    trigger: trigger.value!,
    limits: { max_duration_minutes: maxMinutes.value },
    max_runs: maxRuns.value ?? null,
    active_hours: activeHoursEnabled.value
      ? { start: activeHoursStart.value, end: activeHoursEnd.value, policy: activeHoursPolicy.value }
      : null,
    delivery_config: targets.length || props.automation?.delivery_config?.failure_destination
      ? { ...(props.automation?.delivery_config || {}), targets }
      : {},
    stop_condition: stopCondition.value.trim() || null,
    execution_mode: 'agent',
    pre_script: null,
    context_from_job_id: contextFromJobId.value || null,
  }
  try {
    const res = props.automation
      ? await updateAutomation(props.automation.id, input)
      : await createAutomation(input)
    MessagePlugin.success(props.automation ? t('common.saveSuccess') : t('common.createSuccess'))
    modalShell.markClean()
    emit('saved', res.data)
    close()
  } catch (e: any) {
    MessagePlugin.error(e?.message || t('common.saveFailed'))
  } finally {
    saving.value = false
  }
}
</script>

<style scoped lang="less">
.automation-editor__next-run {
  display: flex;
  flex: 1;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  min-width: 0;
  margin: 0 auto 0 0;
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-xs);
  line-height: 1.6;

  > .t-icon { flex-shrink: 0; }
  > span { white-space: nowrap; }
  time { font-variant-numeric: tabular-nums; }
}

.content-wrapper {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
  padding: 28px 40px 48px;
  box-sizing: border-box;
}

.section { width: 100%; }

.section-header {
  margin-bottom: 20px;

  h2 {
    margin: 0 0 6px;
    color: var(--td-text-color-primary);
    font-size: var(--app-text-3xl);
    font-weight: 600;
  }

  .section-description {
    margin: 0;
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-base);
    line-height: 1.5;
  }
}

.settings-group { display: flex; flex-direction: column; }

.setting-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  min-width: 0;
  padding: 16px 0;
  border-bottom: 1px solid var(--td-component-stroke);

  &:last-child { border-bottom: none; }

  &.setting-row-vertical {
    flex-direction: column;
    gap: 12px;
    .setting-info { flex: none; max-width: 100%; }
  }
}

.setting-info {
  flex: 0 0 42%;
  max-width: 42%;
  min-width: 0;

  label {
    display: block;
    margin-bottom: 4px;
    color: var(--td-text-color-primary);
    font-size: var(--app-text-lg);
    font-weight: 500;
    .required { margin-left: 2px; color: var(--td-error-color); }
  }

  .desc {
    margin: 0;
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-md);
    line-height: 1.5;
  }
}

.setting-control {
  display: flex;
  flex: 1 1 58%;
  justify-content: flex-end;
  align-items: flex-start;
  min-width: 0;
  max-width: 58%;

  > :deep(.t-select__wrap),
  > :deep(.t-input__wrap),
  > :deep(.t-date-picker) {
    width: 100%;
    max-width: 320px;
  }

  &.setting-control-full {
    width: 100%;
    max-width: 100%;
    justify-content: flex-start;
  }
}

.automation-editor__tz-badge {
  margin-left: 6px;
  font-size: var(--app-text-xs);
  font-weight: 400;
  color: var(--td-text-color-placeholder);
}

.automation-editor__range {
  align-items: center;
  gap: 8px;
}

.automation-editor__stack {
  flex-direction: column;
  gap: 8px;
}

.automation-editor__hint {
  margin: 0;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-sm);
  line-height: 1.8;

  code {
    margin: 0 2px;
    padding: 1px 6px;
    border-radius: var(--app-radius-xs);
    background: var(--td-bg-color-secondarycontainer);
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-xs);
  }
}

.automation-editor__frequency {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.automation-editor__frequency-option {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;

  input {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    margin: 0;
    opacity: 0;
    cursor: pointer;
  }

  span {
    display: block;
    padding: 8px 16px;
    border: 1px solid var(--td-component-stroke);
    border-radius: var(--app-radius-pill);
    color: var(--td-text-color-secondary);
    font-size: var(--app-text-base);
    transition: background-color var(--app-motion-fast) ease, border-color var(--app-motion-fast) ease;
  }

  &:hover span { background: var(--td-bg-color-container-hover); }
  input:checked + span {
    color: var(--td-brand-color);
    border-color: color-mix(in srgb, var(--td-brand-color) 40%, var(--td-component-stroke));
    background: color-mix(in srgb, var(--td-brand-color) 7%, var(--td-bg-color-container));
    font-weight: 500;
  }
  input:focus-visible + span {
    outline: 2px solid var(--td-brand-color-focus);
    outline-offset: 3px;
  }
}

.automation-editor__im-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 14px 16px;
  border-radius: var(--app-radius-md);
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-secondary);
  font-size: var(--app-text-sm);
  line-height: 1.5;
}

.automation-editor__im-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  margin: 0;
  padding: 0;
  list-style: none;
}

.automation-editor__im-item {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-md);
  background: var(--td-bg-color-container);
  transition: border-color var(--app-motion-fast) ease, background-color var(--app-motion-fast) ease;

  &.is-selected {
    border-color: color-mix(in srgb, var(--td-brand-color) 45%, var(--td-component-stroke));
    background: color-mix(in srgb, var(--td-brand-color) 4%, var(--td-bg-color-container));
  }

  &.is-disabled {
    opacity: 0.65;
  }
}

.automation-editor__im-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}

.automation-editor__im-name {
  color: var(--td-text-color-primary);
  font-size: var(--app-text-base);
  font-weight: 500;
}

.automation-editor__im-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.automation-editor__im-options {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding-top: 8px;
  border-top: 1px dashed var(--td-component-stroke);
}

.automation-editor__im-events {
  width: 170px;
}

.automation-editor__number {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--td-text-color-secondary);
  white-space: nowrap;

  :deep(.t-input-number) {
    width: 160px;
    flex: none;
  }
}

.automation-editor__days {
  flex-wrap: wrap;
  justify-content: flex-end;
  row-gap: 4px;
}

.automation-editor__mono :deep(input) {
  font-family: var(--app-font-family-mono);
}

.automation-editor__preview {
  width: 100%;
  padding: 12px 16px;
  border-radius: var(--app-radius-md);
  background: var(--td-bg-color-secondarycontainer);
  color: var(--td-text-color-primary);
  font-size: var(--app-text-base);

  &.is-error {
    display: flex;
    align-items: center;
    gap: 6px;
    background: var(--td-error-color-light);
    color: var(--td-error-color);
  }
}

.automation-editor__runs {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
  font-variant-numeric: tabular-nums;

  li {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  :deep(.t-icon) { color: var(--td-brand-color); }
}

.automation-editor__muted { color: var(--td-text-color-placeholder); }
</style>
