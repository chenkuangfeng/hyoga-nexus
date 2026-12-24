/**
 * Pure types and runtime guards for the Native Run API. No network, axios or i18n imports, so the
 * workbench state and its tests can use them directly. `api/native-runs.ts` re-exports everything here.
 */

export const RUN_STATUSES = [
  'queued',
  'running',
  'waiting_input',
  'waiting_approval',
  'completed',
  'failed',
  'cancelled',
  'interrupted',
] as const
export type RunStatus = (typeof RUN_STATUSES)[number]

export const TERMINAL_RUN_STATUSES: ReadonlySet<string> = new Set(['completed', 'failed', 'cancelled', 'interrupted'])

/** Safe, version-tolerant diagnostics. Provider messages are deliberately not part of this shape. */
export interface RunFailureDetails {
  reason?: string
  used?: number
  limit?: number
  phase?: string
  exit_code?: number
  diagnostic?: string
}
export interface RunView {
  runtime_type?: string | null
  id: string
  tenant_id: string
  session_id: string
  principal_id: string
  status: RunStatus
  attempt: number
  error_code: string | null
  error_message: string | null
  error_details?: RunFailureDetails
  created_at: string
  started_at: string | null
  ended_at: string | null
  queue_position: number | null
  attention_required: boolean
}

export interface RunEvent {
  event_id: string
  run_id: string
  sequence: number
  event_type: string
  schema_version: number
  payload: Record<string, unknown>
  occurred_at: string
  /** Live-only text: not stored, `sequence` is just the last stored event before it. Dropped on `stream.resync`. */
  ephemeral?: boolean
}

/** 可公开的同步状态。序号仅来自平台成功确认事件。 */
export interface RunContextStatus {
  sourceCount: number | null
  rebuilt: boolean
  confirmedSequence: number | null
}

/** Durable trajectory entry. `context_compaction` is a non-billable operation;
 * `context_summary` is its optional model request, linked by request_snapshot.parent_record_id.
 * Other purposes retain the existing model-request presentation for historical compatibility.
 */
export interface RunTrajectoryRecord {
  /** 服务端复核后可见的 Run 级分类计数，旧记录及不可见来源不展示。 */
  context_sources?: Record<string, number> | null
  id: string
  run_id: string
  sequence: number
  turn: number
  attempt: number
  purpose: string
  status: string
  input_estimate_tokens: number
  run_total_tokens: number | null
  request_snapshot: Record<string, unknown>
  response_snapshot: Record<string, unknown>
  usage: Record<string, number>
  error_code: string | null
  started_at: string
  completed_at: string | null
}

export interface SessionView {
  id: string
  tenant_id: string
  owner_user_id: string
  agent_id: string
  runtime_type: string
  kind?: string
  title: string
  status: string
  created_at: string
  updated_at: string
}

export interface AgentView {
  id: string
  name: string
  description: string
  status: string
  /** Tool bindings of the agent. */
  resource_bindings?: Array<{ kind: string; resource_id: string }>
}

export interface ConversationMessage {
  file_refs?: import("./workspace-files").WorkspaceRef[]
  id: string
  run_id: string | null
  sequence: number
  role: string
  content: string
  created_at: string
  /** Opaque call identity used to pair a persisted tool result with its trajectory call. */
  tool_call_id?: string | null
  /** Knowledge citations of an assistant answer; empty for other messages. */
  citations?: KnowledgeCitation[]
}

/** One resolved `[ID:n]` handle of an answer (openspec 2026-11-06-knowledge-base K1.8). */
export interface KnowledgeCitation {
  handle: number
  chunk_id: string
  kb_id?: string
  document_id?: string
  version_id?: string
  filename?: string
  page?: number | null
  section?: string[]
  ordinal?: number
}

/** A session held by a Run a lost worker left unfinished; releasing it never re-runs that Run. */
export interface BlockedSession {
  reason: 'unknown'
  run_id: string
  admission_id: string
  run_status: string
  /** No unfinished tool call could have changed anything outside, so releasing is the plain choice. */
  safe: boolean
}

export interface ConversationPage {
  session?: SessionView | null
  messages: ConversationMessage[]
  latest_run: RunView | null
  blocked: BlockedSession | null
}

export interface PendingInput {
  input_request_id: string
  question: string
  candidates: string[]
}

type Unknown = Record<string, unknown>

export function isRecord(value: unknown): value is Unknown {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

export function isString(value: unknown): value is string {
  return typeof value === 'string'
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string'
}

function isInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

/** Reject malformed diagnostics while accepting old runs without the new field. */
export function isRunFailureDetails(value: unknown): value is RunFailureDetails {
  if (!isRecord(value) || (value.reason !== undefined && typeof value.reason !== 'string')) return false
  if (value.phase !== undefined && typeof value.phase !== 'string') return false
  if (value.diagnostic !== undefined && typeof value.diagnostic !== 'string') return false
  if (value.exit_code !== undefined && !isInteger(value.exit_code)) return false
  return ['used', 'limit'].every(key => {
    const count = value[key]
    return count === undefined || (typeof count === 'number' && Number.isFinite(count) && count >= 0)
  })
}

/** True when `value` has the RunView shape the workbench relies on. */
export function isRunView(value: unknown): value is RunView {
  return isRecord(value)
    && isString(value.id) && isString(value.tenant_id) && isString(value.session_id)
    && isString(value.principal_id)
    && (RUN_STATUSES as readonly string[]).includes(value.status as string)
    && isInteger(value.attempt)
    && isNullableString(value.error_code) && isNullableString(value.error_message)
    && (value.error_details === undefined || isRunFailureDetails(value.error_details))
    && isString(value.created_at)
    && isNullableString(value.started_at) && isNullableString(value.ended_at)
    && (value.queue_position === null || isInteger(value.queue_position))
    && typeof value.attention_required === 'boolean'
}

/** True when `value` has the RunEvent shape. Payload contents are checked by the reducer per event type. */
export function isRunEvent(value: unknown): value is RunEvent {
  return isRecord(value)
    && isString(value.event_id) && isString(value.run_id)
    && isInteger(value.sequence) && value.sequence >= 1
    && isString(value.event_type)
    && isRecord(value.payload)
    && isString(value.occurred_at)
}

/** Validate a persisted model request record before exposing its snapshot in the inspector. */
export function isRunTrajectoryRecord(value: unknown): value is RunTrajectoryRecord {
  return isRecord(value)
    && isString(value.id) && isString(value.run_id)
    && isInteger(value.sequence) && isInteger(value.turn) && isInteger(value.attempt)
    && isString(value.purpose) && isString(value.status)
    && isInteger(value.input_estimate_tokens)
    && (value.run_total_tokens === null || isInteger(value.run_total_tokens))
    && isRecord(value.request_snapshot) && isRecord(value.response_snapshot)
    && isRecord(value.usage) && Object.values(value.usage).every(isInteger)
    && isNullableString(value.error_code) && isString(value.started_at)
    && isNullableString(value.completed_at)
}

/** A tool the owner allowed for the rest of a session (openspec 2026-11-06-tool-call-hardening E). */
export interface ToolGrant {
  id: string
  tool_name: string
  risk: string
  created_at: string
}

/** Validate `GET .../tool-grants`; malformed items are dropped. */
export function toolGrantsFromResponse(data: unknown): ToolGrant[] {
  if (!Array.isArray(data)) throw new Error('Unexpected tool grant response')
  return data.filter(isRecord).filter(item => isString(item.id) && isString(item.tool_name)).map(item => ({
    id: item.id as string, tool_name: item.tool_name as string,
    risk: isString(item.risk) ? item.risk : 'write', created_at: isString(item.created_at) ? item.created_at : '',
  }))
}
