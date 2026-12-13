/** 企业后台 Job 监控：严格解析服务端字段，未知状态保持原值，不把错误响应当作空列表。 */
import { get, post } from '../utils/request'

export type EnterpriseJobState = 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export interface EnterpriseBackgroundJob {
  id: string
  tenant_id: string | null
  kind: string
  lane: string
  state: string
  priority: number
  resource_kind: string | null
  resource_id: string | null
  attempts: number
  max_attempts: number
  last_error: string | null
  cancellation_requested_at: string | null
  run_at: string
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
  can_cancel: boolean
}

export interface EnterpriseBackgroundJobDetail extends EnterpriseBackgroundJob {
  payload: Record<string, unknown>
  dedupe_key: string | null
  heartbeat_at: string | null
}

export interface EnterpriseBackgroundJobPage {
  items: EnterpriseBackgroundJob[]
  total: number
  offset: number
  limit: number
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('job_response_invalid')
  return value as Record<string, unknown>
}

function text(value: unknown): string {
  if (typeof value !== 'string') throw new Error('job_response_invalid')
  return value
}

function nullableText(value: unknown): string | null {
  return value === null || value === undefined ? null : text(value)
}

function number(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error('job_response_invalid')
  return value
}

function bool(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new Error('job_response_invalid')
  return value
}

function jobFrom(value: unknown): EnterpriseBackgroundJob {
  const row = object(value)
  return {
    id: text(row.id),
    tenant_id: nullableText(row.tenant_id),
    kind: text(row.kind),
    lane: text(row.lane),
    state: text(row.state),
    priority: number(row.priority),
    resource_kind: nullableText(row.resource_kind),
    resource_id: nullableText(row.resource_id),
    attempts: number(row.attempts),
    max_attempts: number(row.max_attempts),
    last_error: nullableText(row.last_error),
    cancellation_requested_at: nullableText(row.cancellation_requested_at),
    run_at: text(row.run_at),
    started_at: nullableText(row.started_at),
    finished_at: nullableText(row.finished_at),
    created_at: text(row.created_at),
    updated_at: text(row.updated_at),
    can_cancel: bool(row.can_cancel),
  }
}

function detailFrom(value: unknown): EnterpriseBackgroundJobDetail {
  const row = object(value)
  return {
    ...jobFrom(row),
    payload: object(row.payload ?? {}),
    dedupe_key: nullableText(row.dedupe_key),
    heartbeat_at: nullableText(row.heartbeat_at),
  }
}

const base = (tenant: string) => `/api/v1/tenants/${encodeURIComponent(tenant)}/admin/jobs`

export interface JobFilters { state?: string; kind?: string; lane?: string; offset?: number; limit?: number }

export async function listEnterpriseJobs(tenant: string, filters: JobFilters = {}): Promise<EnterpriseBackgroundJobPage> {
  const params: Record<string, string | number> = {}
  for (const key of ['state', 'kind', 'lane'] as const) {
    const value = filters[key]?.trim()
    if (value) params[key] = value
  }
  if (filters.offset !== undefined) params.offset = filters.offset
  if (filters.limit !== undefined) params.limit = filters.limit
  const value = object(await get(base(tenant), { params }))
  if (!Array.isArray(value.items)) throw new Error('job_response_invalid')
  return {
    items: value.items.map(jobFrom),
    total: number(value.total),
    offset: number(value.offset),
    limit: number(value.limit),
  }
}

export async function getEnterpriseJob(tenant: string, jobId: string): Promise<EnterpriseBackgroundJobDetail> {
  const value = object(await get(`${base(tenant)}/${encodeURIComponent(jobId)}`))
  return detailFrom(value.job)
}

export async function cancelEnterpriseJob(tenant: string, jobId: string): Promise<EnterpriseBackgroundJobDetail> {
  const value = object(await post(`${base(tenant)}/${encodeURIComponent(jobId)}/cancel`))
  return detailFrom(value.job)
}
