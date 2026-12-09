/**
 * Adapter between Nexus automation API (`/api/v1/tenants/{id}/schedules`) and the Web UI shapes
 * (openspec 2026-12-09-automation-platform, phases 1-3, Option A autonomous execution).
 */
import type {
  Automation,
  AutomationAccessLevel,
  AutomationRun,
  AutomationRunStatus,
  AutomationTrigger,
} from './automation'

type Json = Record<string, any>

const EVERY = /^@every (\d+)([mh])$/
const FIVE_FIELD = /^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)$/
const NUM = /^\d{1,2}$/

/** Convert UI AutomationTrigger into Nexus schedule rule JSON. */
export function ruleFromTrigger(trigger: AutomationTrigger | undefined): Json {
  if (!trigger) throw new Error('请选择或填写有效的触发规则')
  if (trigger.type === 'once') {
    const at = String(trigger.at || '').trim()
    if (!at) throw new Error('一次性定时任务需要指定执行时间')
    return { kind: 'once', at }
  }
  const expr = String(trigger.expr || '').trim()
  if (!expr) throw new Error('请填写有效的调度规则')
  const every = EVERY.exec(expr)
  if (every) {
    return { kind: 'interval', every_minutes: Number(every[1]) * (every[2] === 'h' ? 60 : 1) }
  }
  const fields = FIVE_FIELD.exec(expr)
  if (!fields) throw new Error('Cron 表达式必须为 5 段：分 时 日 月 周')
  const [, mi, h, dom, mon, dow] = fields
  if (NUM.test(mi) && NUM.test(h) && dom === '*' && mon === '*') {
    const at = `${h.padStart(2, '0')}:${mi.padStart(2, '0')}`
    if (dow === '*') return { kind: 'daily', at }
    if (/^[0-6](,[0-6])*$/.test(dow)) {
      const days = [...new Set(dow.split(',').map(d => (Number(d) + 6) % 7))].sort((a, b) => a - b)
      return days.length === 1
        ? { kind: 'weekly', weekday: days[0], at }
        : { kind: 'weekly', weekdays: days, at }
    }
  }
  return { kind: 'cron', expr }
}

/** Convert Nexus schedule rule JSON back into UI AutomationTrigger. */
export function triggerFromRule(rule: Json | undefined, timezone: string): AutomationTrigger {
  const tz = timezone || 'UTC'
  if (!rule || typeof rule !== 'object') return { type: 'cron', expr: '', timezone: tz }
  if (rule.kind === 'once') {
    return { type: 'once', at: String(rule.at || ''), timezone: tz }
  }
  if (rule.kind === 'interval') {
    return { type: 'cron', expr: `@every ${Number(rule.every_minutes)}m`, timezone: tz }
  }
  if (rule.kind === 'cron') {
    return { type: 'cron', expr: String(rule.expr || ''), timezone: tz }
  }
  const [hour, minute] = String(rule.at || '00:00').split(':').map(part => Number(part))
  if (rule.kind === 'weekly') {
    const rawDays: number[] = Array.isArray(rule.weekdays) && rule.weekdays.length
      ? rule.weekdays.map(Number)
      : [Number(rule.weekday ?? 0)]
    const cronDays = [...new Set(rawDays.map(d => (d + 1) % 7))].sort((a, b) => a - b)
    return { type: 'cron', expr: `${minute} ${hour} * * ${cronDays.join(',')}`, timezone: tz }
  }
  return { type: 'cron', expr: `${minute} ${hour} * * *`, timezone: tz }
}

function normalizeAccessLevel(raw: unknown): AutomationAccessLevel {
  return raw === 'auto_write' ? 'auto_write' : 'read_only'
}

/** Map Nexus `/schedules` DTO into the Web UI Automation object. */
export function toWeKnoraAutomation(job: Json): Automation & Json {
  const state = String(job.state || 'active')
  return {
    id: String(job.id),
    name: String(job.name || ''),
    description: String(job.description || ''),
    enabled: state === 'active',
    model_id: job.model_profile_id ? String(job.model_profile_id) : '',
    instruction: String(job.prompt || ''),
    trigger: triggerFromRule(job.rule, String(job.timezone || 'UTC')),
    session_mode: job.session_mode === 'persistent' ? 'persistent' : 'per_run',
    persistent_session_id: String(job.persistent_session_id || job.session_id || ''),
    carry_last_result: Boolean(job.carry_last_result),
    misfire_policy: job.misfire_policy === 'run_once' ? 'run_once' : 'skip',
    overlap_policy: job.overlap_policy === 'queue' ? 'queue' : 'skip',
    access_level: normalizeAccessLevel(job.access_level),
    approval_timeout_minutes: 0,
    limits: job.limits && typeof job.limits === 'object' ? job.limits : { max_duration_minutes: 30 },
    max_runs: typeof job.max_runs === 'number' ? job.max_runs : null,
    end_at: job.end_at ?? null,
    max_consecutive_failures: typeof job.max_consecutive_failures === 'number' ? job.max_consecutive_failures : 3,
    notify_on_success: Boolean(job.notify_on_success),
    active_hours: job.active_hours ?? null,
    delivery_config: job.delivery_config && typeof job.delivery_config === 'object' ? job.delivery_config : {},
    stop_condition: job.stop_condition ?? null,
    execution_mode: job.execution_mode || 'agent',
    pre_script: job.pre_script ?? null,
    context_from_job_id: job.context_from_job_id ?? null,
    trigger_mode: job.trigger_mode || 'schedule',
    next_run_at: job.next_run_at ?? null,
    last_run_at: job.last_run_at ?? null,
    last_success_at: job.last_success_at ?? null,
    last_run_status: (job.last_run_status || '') as AutomationRunStatus | '',
    active_run_status: job.active_run_status || '',
    consecutive_failures: Number(job.consecutive_failures || 0),
    paused_reason: String(job.paused_reason || (state === 'suspended' ? (job.last_error || 'suspended') : '')),
    created_at: String(job.created_at || ''),
    updated_at: String(job.updated_at || job.created_at || ''),
    agent_id: job.agent_id ?? null,
    agent_name: String(job.agent_name || ''),
    state,
    run_count: Number(job.run_count || 0),
    owner_user_id: String(job.owner_user_id || ''),
    owner_name: String(job.owner_name || ''),
    session_id: String(job.session_id || ''),
  }
}

/** Build `POST /schedules` request body. */
export function toNexusCreateBody(input: Json): Json {
  const trigger = input.trigger as AutomationTrigger | undefined
  const body: Json = {
    name: String(input.name || '').trim(),
    description: String(input.description || '').trim(),
    prompt: String(input.instruction || ''),
    agent_id: input.agent_id,
    schedule: ruleFromTrigger(trigger),
    timezone: trigger?.timezone || 'UTC',
    session_mode: input.session_mode === 'persistent' ? 'persistent' : 'per_run',
    carry_last_result: Boolean(input.carry_last_result),
    misfire_policy: input.misfire_policy === 'run_once' ? 'run_once' : 'skip',
    overlap_policy: input.overlap_policy === 'queue' ? 'queue' : 'skip',
    access_level: normalizeAccessLevel(input.access_level),
    limits: input.limits || { max_duration_minutes: 30 },
    notify_on_success: Boolean(input.notify_on_success),
    execution_mode: input.execution_mode || 'agent',
    trigger_mode: input.trigger_mode || 'schedule',
  }
  if (input.model_id) body.model_profile_id = input.model_id
  if (input.max_runs !== undefined && input.max_runs !== null) body.max_runs = Number(input.max_runs)
  if (input.end_at) body.end_at = input.end_at
  if (typeof input.max_consecutive_failures === 'number') body.max_consecutive_failures = input.max_consecutive_failures
  if (input.active_hours) body.active_hours = input.active_hours
  if (input.delivery_config) body.delivery_config = input.delivery_config
  if (input.stop_condition) body.stop_condition = input.stop_condition
  if (input.pre_script) body.pre_script = input.pre_script
  if (input.context_from_job_id) body.context_from_job_id = input.context_from_job_id
  return body
}

/** Build `PATCH /schedules/{id}` request body. */
export function toNexusUpdateBody(input: Json): Json {
  const body: Json = {}
  if (input.name !== undefined) body.name = String(input.name).trim()
  if (input.description !== undefined) body.description = String(input.description).trim()
  if (input.instruction !== undefined) body.prompt = String(input.instruction)
  if (input.model_id !== undefined) body.model_profile_id = input.model_id || null
  if (input.trigger !== undefined) {
    body.schedule = ruleFromTrigger(input.trigger)
    body.timezone = input.trigger.timezone || 'UTC'
  }
  if (input.session_mode !== undefined) body.session_mode = input.session_mode
  if (input.carry_last_result !== undefined) body.carry_last_result = Boolean(input.carry_last_result)
  if (input.misfire_policy !== undefined) body.misfire_policy = input.misfire_policy
  if (input.overlap_policy !== undefined) body.overlap_policy = input.overlap_policy
  if (input.access_level !== undefined) body.access_level = normalizeAccessLevel(input.access_level)
  if (input.limits !== undefined) body.limits = input.limits
  if (input.max_runs !== undefined) body.max_runs = input.max_runs
  if (input.end_at !== undefined) body.end_at = input.end_at
  if (input.max_consecutive_failures !== undefined) body.max_consecutive_failures = input.max_consecutive_failures
  if (input.notify_on_success !== undefined) body.notify_on_success = Boolean(input.notify_on_success)
  if (input.active_hours !== undefined) body.active_hours = input.active_hours
  if (input.delivery_config !== undefined) body.delivery_config = input.delivery_config
  if (input.stop_condition !== undefined) body.stop_condition = input.stop_condition
  if (input.execution_mode !== undefined) body.execution_mode = input.execution_mode
  if (input.pre_script !== undefined) body.pre_script = input.pre_script
  if (input.context_from_job_id !== undefined) body.context_from_job_id = input.context_from_job_id
  if (input.trigger_mode !== undefined) body.trigger_mode = input.trigger_mode
  return body
}

const RUN_STATUS: Record<string, AutomationRunStatus> = {
  queued: 'queued',
  running: 'running',
  waiting_approval: 'awaiting_approval',
  waiting_input: 'needs_attention',
  succeeded: 'succeeded',
  completed: 'succeeded',
  failed: 'failed',
  cancelled: 'cancelled',
  skipped: 'skipped',
  interrupted: 'needs_attention',
  needs_attention: 'needs_attention',
}

/** Map one `cron_job_runs` record into the Web UI AutomationRun shape. */
export function toWeKnoraRun(run: Json, automationId: string): AutomationRun {
  return {
    id: String(run.id),
    automation_id: automationId,
    scheduled_at: String(run.scheduled_at || run.created_at || ''),
    trigger_kind: run.trigger_kind || 'schedule',
    status: RUN_STATUS[String(run.status)] ?? 'failed',
    session_id: String(run.session_id || ''),
    user_message_id: '',
    assistant_message_id: '',
    pending_prompt_id: '',
    cancel_requested: Boolean(run.cancel_requested),
    answer: String(run.answer || ''),
    error: String(run.error || run.error_code || ''),
    started_at: run.started_at ?? null,
    finished_at: run.finished_at ?? run.ended_at ?? null,
    created_at: String(run.created_at || ''),
  }
}

export function ok<T>(data: T, extra: Json = {}): { success: true; data: T } & Json {
  return { success: true, data, ...extra }
}
