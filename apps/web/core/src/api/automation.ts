import { get, post, patch, del } from '@nexus-web/core/utils/request'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import {
  ok,
  toNexusCreateBody,
  toNexusUpdateBody,
  toWeKnoraAutomation,
  toWeKnoraRun,
  ruleFromTrigger,
} from './nexusAutomationAdapter'

export type AutomationTriggerType = 'cron' | 'once'
export type AutomationSessionMode = 'per_run' | 'persistent'
export type AutomationMisfirePolicy = 'skip' | 'run_once'
export type AutomationOverlapPolicy = 'skip' | 'queue'
export type AutomationAccessLevel = 'read_only' | 'auto_write'
export type AutomationExecutionMode = 'agent' | 'script_then_agent' | 'script_only'
export type AutomationTriggerMode = 'schedule' | 'event' | 'hybrid'
export type AutomationRunStatus =
  | 'queued'
  | 'running'
  | 'awaiting_approval'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'skipped'
  | 'needs_attention'
export type AutomationRunTrigger = 'schedule' | 'manual' | 'misfire' | 'event'

export interface AutomationTrigger {
  type: AutomationTriggerType
  expr?: string
  at?: string
  timezone?: string
}

export interface AutomationLimits {
  max_duration_minutes?: number
}

export interface AutomationActiveHours {
  start: string
  end: string
  timezone?: string
  policy: 'skip_run' | 'defer_notify'
}

export interface AutomationDeliveryTarget {
  key: string
  kind: 'im_channel' | 'webhook'
  channel_id?: string
  recipient_mode?: 'owner' | 'explicit'
  recipient?: string
  send_attachments?: boolean
  url?: string
  secret_ref?: string
  on_events?: Array<'completed' | 'failed' | 'paused'>
}

export interface AutomationDeliveryConfig {
  targets?: AutomationDeliveryTarget[]
  failure_destination?: Omit<AutomationDeliveryTarget, 'on_events'> | null
  suppress_empty?: boolean
}

export interface AutomationPreScript {
  skill_name: string
  script: string
  args?: string[]
  timeout_seconds?: number
  skip_agent_on_empty?: boolean
}

export interface AutomationEventRule {
  id: string
  job_id: string
  name: string
  source_kind: 'webhook' | 'kb_sync' | 'market_alert' | 'internal'
  filter_expr: Record<string, any>
  dedupe_window_seconds: number
  cooldown_seconds: number
  enabled: boolean
  webhook_path?: string
  webhook_secret?: string
  last_triggered_at: string | null
  created_at: string
}

export interface AutomationDelivery {
  id: string
  job_run_id: string
  event_kind: string
  target_key: string
  target_kind: string
  status: string
  attempts: number
  next_retry_at: string | null
  remote_id: string | null
  last_error: string
  created_at: string
  updated_at: string
}

export interface Automation {
  id: string
  name: string
  description: string
  enabled: boolean
  model_id: string
  instruction: string
  trigger: AutomationTrigger
  session_mode: AutomationSessionMode
  persistent_session_id: string
  carry_last_result: boolean
  misfire_policy: AutomationMisfirePolicy
  overlap_policy: AutomationOverlapPolicy
  access_level: AutomationAccessLevel
  approval_timeout_minutes: number
  limits: AutomationLimits
  max_runs?: number | null
  end_at?: string | null
  max_consecutive_failures?: number
  notify_on_success: boolean
  active_hours?: AutomationActiveHours | null
  delivery_config?: AutomationDeliveryConfig
  stop_condition?: string | null
  execution_mode?: AutomationExecutionMode
  pre_script?: AutomationPreScript | null
  context_from_job_id?: string | null
  trigger_mode?: AutomationTriggerMode
  next_run_at: string | null
  last_run_at: string | null
  last_success_at: string | null
  last_run_status: AutomationRunStatus | ''
  active_run_status?: 'queued' | 'running' | 'awaiting_approval' | ''
  consecutive_failures: number
  paused_reason: string
  created_at: string
  updated_at: string
  agent_id?: string | null
  agent_name?: string
  state?: 'active' | 'paused' | 'suspended' | 'completed' | string
  run_count?: number
  owner_user_id?: string
  owner_name?: string
  session_id?: string
}

export type AutomationInput = Partial<Pick<Automation,
  | 'agent_id'
  | 'name'
  | 'description'
  | 'model_id'
  | 'instruction'
  | 'trigger'
  | 'session_mode'
  | 'carry_last_result'
  | 'misfire_policy'
  | 'overlap_policy'
  | 'access_level'
  | 'limits'
  | 'max_runs'
  | 'end_at'
  | 'max_consecutive_failures'
  | 'notify_on_success'
  | 'active_hours'
  | 'delivery_config'
  | 'stop_condition'
  | 'execution_mode'
  | 'pre_script'
  | 'context_from_job_id'
  | 'trigger_mode'
>>

export interface AutomationRun {
  id: string
  automation_id: string
  scheduled_at: string
  trigger_kind: AutomationRunTrigger
  status: AutomationRunStatus
  session_id: string
  user_message_id: string
  assistant_message_id: string
  pending_prompt_id: string
  cancel_requested: boolean
  answer: string
  error: string
  started_at: string | null
  finished_at: string | null
  created_at: string
}

/** Deprecated legacy types retained for backward compatibility with older tests (Option A removes approval grants). */
export interface AutomationGrant {
  id: string
  grant_key: string
  label: string
  risk: string
  prompt_id: string
  created_at: string
  last_used_at: string | null
  lapse?: string
}

export interface AutomationGrantCandidate {
  prompt_id: string
  grant_key: string
  label: string
  risk: string
  tool: string
  service_name?: string
  asked_at: string
}

function tenantPath(): string {
  const tenantId = useAuthStore().effectiveTenantId || ''
  return `/api/v1/tenants/${encodeURIComponent(tenantId)}`
}

function schedulesPath(): string {
  return `${tenantPath()}/schedules`
}

const enc = encodeURIComponent

export async function listAutomations(scope: 'mine' | 'all' = 'mine') {
  const res: any = await get(`${schedulesPath()}?scope=${scope}`)
  return ok((res.items || []).map(toWeKnoraAutomation)) as { success: boolean; data: Automation[] }
}

export async function getAutomation(id: string) {
  return ok(toWeKnoraAutomation(await get(`${schedulesPath()}/${enc(id)}`))) as { success: boolean; data: Automation }
}

export async function getAutomationBySession(sessionId: string) {
  return ok(toWeKnoraAutomation(await get(`${schedulesPath()}/by-session/${enc(sessionId)}`))) as {
    success: boolean
    data: Automation
  }
}

export async function createAutomation(input: AutomationInput) {
  return ok(toWeKnoraAutomation(await post(schedulesPath(), toNexusCreateBody(input)))) as {
    success: boolean
    data: Automation
  }
}

export async function updateAutomation(id: string, input: AutomationInput) {
  return ok(toWeKnoraAutomation(await patch(`${schedulesPath()}/${enc(id)}`, toNexusUpdateBody(input)))) as {
    success: boolean
    data: Automation
  }
}

export async function deleteAutomation(id: string) {
  await del(`${schedulesPath()}/${enc(id)}`)
  return ok(null) as { success: boolean }
}

export async function pauseAutomation(id: string) {
  return ok(toWeKnoraAutomation(await post(`${schedulesPath()}/${enc(id)}/pause`, {}))) as {
    success: boolean
    data: Automation
  }
}

export async function resumeAutomation(id: string) {
  return ok(toWeKnoraAutomation(await post(`${schedulesPath()}/${enc(id)}/resume`, {}))) as {
    success: boolean
    data: Automation
  }
}

export async function runAutomationNow(id: string) {
  const res: any = await post(`${schedulesPath()}/${enc(id)}/run`, {})
  const triggered = res.triggered_run || {
    id: res.last_run_id,
    session_id: res.session_id,
    status: 'queued',
    created_at: res.last_run_at,
    trigger_kind: 'manual',
  }
  return ok(toWeKnoraRun(triggered, id)) as { success: boolean; data: AutomationRun }
}

export async function validateAutomationTrigger(trigger: AutomationTrigger) {
  const rule = ruleFromTrigger(trigger)
  const res: any = await post(`${schedulesPath()}/preview`, {
    schedule: rule,
    timezone: trigger.timezone || 'UTC',
    count: 3,
  })
  return ok({ next_runs: res.times || [] }) as { success: boolean; data: { next_runs: string[] } }
}

export async function listAutomationRuns(id: string, page = 1, pageSize = 20) {
  const offset = Math.max(0, (page - 1) * pageSize)
  const res: any = await get(`${schedulesPath()}/${enc(id)}/runs?limit=${pageSize}&offset=${offset}`)
  const items = (res.items || []).map((run: any) => toWeKnoraRun(run, id))
  const total = typeof res.total === 'number' ? res.total : items.length
  return ok(items, { total }) as { success: boolean; data: AutomationRun[]; total: number }
}

export async function cancelAutomationRun(jobRunId: string) {
  const res: any = await post(`${schedulesPath()}/runs/${enc(jobRunId)}/cancel`, {})
  return ok(toWeKnoraRun(res, String(res.job_id || ''))) as { success: boolean; data: AutomationRun }
}

export async function listAutomationRunDeliveries(jobId: string, jobRunId: string) {
  const res: any = await get(`${schedulesPath()}/${enc(jobId)}/runs/${enc(jobRunId)}/deliveries`)
  return ok((res.items || []) as AutomationDelivery[]) as { success: boolean; data: AutomationDelivery[] }
}

export async function listAutomationEventRules(jobId: string) {
  const res: any = await get(`${schedulesPath()}/${enc(jobId)}/event-rules`)
  return ok((res.items || []) as AutomationEventRule[]) as { success: boolean; data: AutomationEventRule[] }
}

export async function createAutomationEventRule(
  jobId: string,
  input: {
    name: string
    source_kind: AutomationEventRule['source_kind']
    filter_expr?: Record<string, any>
    dedupe_window_seconds?: number
    cooldown_seconds?: number
  },
) {
  const res: any = await post(`${schedulesPath()}/${enc(jobId)}/event-rules`, input)
  return ok(res as AutomationEventRule) as { success: boolean; data: AutomationEventRule }
}

export async function deleteAutomationEventRule(jobId: string, ruleId: string) {
  await del(`${schedulesPath()}/${enc(jobId)}/event-rules/${enc(ruleId)}`)
  return ok(null) as { success: boolean }
}

// Deprecated compatibility exports (Option A uses read_only / auto_write without standing approval grants).
export function listAutomationGrants(_id: string) {
  return Promise.resolve(ok([] as AutomationGrant[]))
}

export function listAutomationGrantCandidates(_id: string) {
  return Promise.resolve(ok([] as AutomationGrantCandidate[]))
}

// ---------------------------------------------------------------------------
// In-app notifications (Phase 2).
// ---------------------------------------------------------------------------

export type NotificationKind =
  | 'automation.succeeded'
  | 'automation.failed'
  | 'automation.awaiting_approval'
  | 'automation.paused'

export interface AppNotification {
  id: string
  kind: NotificationKind | string
  title: string
  body: string
  link: string
  source_type: string
  source_id: string
  read_at: string | null
  created_at: string
}

export interface PendingNotification {
  id: string
  title: string
  kind: string
  link: string
  created_at: string
}

export interface NotificationPage {
  items: AppNotification[]
  pending: PendingNotification[]
  unread: number
  read_count: number
  next_cursor: string
}

export async function listNotifications(limit = 20, cursor = '') {
  const query = new URLSearchParams({ limit: String(limit) })
  if (cursor) query.set('cursor', cursor)
  const res: any = await get(`${tenantPath()}/notifications?${query.toString()}`)
  const page: NotificationPage = {
    items: res.items || [],
    pending: res.pending || [],
    unread: Number(res.unread || 0),
    read_count: Number(res.read_count || 0),
    next_cursor: String(res.next_cursor || ''),
  }
  return ok(page) as { success: boolean; data: NotificationPage }
}

export async function clearReadNotifications() {
  await del(`${tenantPath()}/notifications/read`)
  return { success: true }
}

export async function markNotificationsRead(ids: string[] = []) {
  await post(`${tenantPath()}/notifications/read`, { ids })
  return { success: true }
}
