import { del, get, getDown, put, post, postUpload } from '@nexus-web/core/utils/request'
import { useAuthStore } from '@nexus-web/core/stores/auth'

/** One directory entry under the caller's own user workspace. */
export interface WorkspaceEntry {
  name: string
  /** Workspace-relative path with a leading slash, e.g. `/project/plan.md`. */
  path: string
  kind: 'dir' | 'file' | 'symlink'
  /** True when the entry is a directory, including a symbolic link to one. */
  directory: boolean
  size: number
  modified_at: string | null
  /** `mtime_ns:size` at list time; save requests must echo it back. */
  revision: string
  readonly: boolean
  readonly_reason: 'managed' | 'protected' | 'symlink' | null
}

export interface WorkspaceListing {
  path: string
  parent: string | null
  readonly: boolean
  readonly_reason: WorkspaceEntry['readonly_reason']
  truncated: boolean
  entries: WorkspaceEntry[]
}

export interface WorkspaceFile {
  path: string
  content: string
  start_line: number
  total_lines: number
  next_line: number | null
  size: number
  revision: string
  readonly: boolean
  readonly_reason: WorkspaceEntry['readonly_reason']
  /** Binary files carry no text; use {@link downloadWorkspaceFile} instead. */
  binary: boolean
}

const KINDS = new Set(['dir', 'file', 'symlink'])
const REASONS = new Set(['managed', 'protected', 'symlink'])

function fail(): never {
  throw new Error('workspace_response_invalid')
}

function reason(value: unknown): WorkspaceEntry['readonly_reason'] {
  if (value === null || value === undefined) return null
  if (typeof value === 'string' && REASONS.has(value)) return value as WorkspaceEntry['readonly_reason']
  fail()
}

function positiveNumber(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) fail()
  return value
}

function string(value: unknown): string {
  if (typeof value !== 'string') fail()
  return value
}

function entry(row: unknown): WorkspaceEntry {
  if (!row || typeof row !== 'object') fail()
  const value = row as Record<string, unknown>
  if (typeof value.kind !== 'string' || !KINDS.has(value.kind)) fail()
  if (typeof value.readonly !== 'boolean' || typeof value.directory !== 'boolean') fail()
  return {
    name: string(value.name),
    path: string(value.path),
    kind: value.kind as WorkspaceEntry['kind'],
    directory: value.directory,
    size: positiveNumber(value.size),
    modified_at: value.modified_at === null || value.modified_at === undefined ? null : string(value.modified_at),
    revision: string(value.revision),
    readonly: value.readonly,
    readonly_reason: reason(value.readonly_reason),
  }
}

function listing(payload: unknown): WorkspaceListing {
  if (!payload || typeof payload !== 'object') fail()
  const value = payload as Record<string, unknown>
  if (!Array.isArray(value.entries) || typeof value.readonly !== 'boolean' || typeof value.truncated !== 'boolean') fail()
  return {
    path: string(value.path),
    parent: value.parent === null || value.parent === undefined ? null : string(value.parent),
    readonly: value.readonly,
    readonly_reason: reason(value.readonly_reason),
    truncated: value.truncated,
    entries: value.entries.map(entry),
  }
}

function file(payload: unknown): WorkspaceFile {
  if (!payload || typeof payload !== 'object') fail()
  const value = payload as Record<string, unknown>
  if (typeof value.binary !== 'boolean' || typeof value.readonly !== 'boolean') fail()
  return {
    path: string(value.path),
    content: string(value.content),
    start_line: positiveNumber(value.start_line),
    total_lines: positiveNumber(value.total_lines),
    next_line: value.next_line === null || value.next_line === undefined ? null : positiveNumber(value.next_line),
    size: positiveNumber(value.size),
    revision: string(value.revision),
    readonly: value.readonly,
    readonly_reason: reason(value.readonly_reason),
    binary: value.binary,
  }
}

/** `/api/v1/tenants/{effective tenant}/workspace`: the caller's own user workspace. */
function workspacePath(): string {
  const tenantId = useAuthStore().effectiveTenantId || ''
  return `/api/v1/tenants/${encodeURIComponent(tenantId)}/workspace`
}

function query(params: Record<string, string | number>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) search.set(key, String(value))
  return search.toString()
}

export async function listWorkspaceFiles(path = '/'): Promise<WorkspaceListing> {
  return listing(await get(`${workspacePath()}/files?${query({ path })}`))
}

export async function readWorkspaceFile(path: string, startLine = 1, maxLines = 2000): Promise<WorkspaceFile> {
  return file(await get(`${workspacePath()}/files/content?${query({ path, start_line: startLine, max_lines: maxLines })}`))
}

export async function saveWorkspaceFile(path: string, content: string, revision: string): Promise<{ revision: string }> {
  const result: any = await put(`${workspacePath()}/files/content`, { path, content, revision })
  if (!result || typeof result.revision !== 'string') fail()
  return { revision: result.revision }
}

export async function deleteWorkspaceFile(path: string): Promise<void> {
  await del(`${workspacePath()}/files?${query({ path })}`)
}

/** File bytes as an attachment; the caller creates and revokes its own object URL. */
export function downloadWorkspaceFile(path: string): Promise<Blob> {
  return getDown(`${workspacePath()}/files/download?${query({ path })}`)
}

/** Stable server error code from a rejected request, for conflict/read-only messaging. */
export function workspaceErrorCode(error: unknown): string {
  const payload = error as { error?: { code?: unknown } } | null
  return typeof payload?.error?.code === 'string' ? payload.error.code : ''
}

/** 引用不携带正文。产物 ID 本身已唯一标识版本。 */
export interface WorkspaceRef { name: string; path?: string; revision?: string; artifact_id?: string }
export type WorkspaceCategory = 'favorites' | 'recent' | 'search' | 'saved'
export type WorkspaceAction = 'create' | 'mkdir' | 'move' | 'copy' | 'favorite' | 'visit'

/** 按空间读取个人索引，服务端过滤失效路径。 */
export async function workspaceOverview(category: WorkspaceCategory, q = '', offset = 0) {
  const data = await get<any>(workspacePath() + '/overview?' + query({ category, q, offset }))
  if (!Array.isArray(data.entries) || typeof data.more !== 'boolean') fail()
  return { entries: data.entries.map((row: any) => ({ ...entry(row), artifact_id: row.artifact_id as string | undefined })), more: data.more }
}

export async function workspaceUsage() {
  const data = await get<any>(workspacePath() + '/overview?category=usage')
  return { used: positiveNumber(data.used), quota: positiveNumber(data.quota) }
}

export async function organizeFile(action: WorkspaceAction, path: string, source?: WorkspaceEntry, favorite?: boolean) {
  return post<{favorite: boolean; revision: string}>(workspacePath() + '/files/actions',
    { action, path, source: source?.path, revision: source?.revision, favorite })
}

export async function uploadWorkspaceFile(
  file: File,
  path: string,
  options?: { autoRename?: boolean },
): Promise<WorkspaceEntry> {
  const form = new FormData()
  form.append('file', file)
  const params: Record<string, string | number> = { path }
  if (options?.autoRename) params.auto_rename = 'true'
  return entry(await postUpload(workspacePath() + '/files/upload?' + query(params), form))
}

export async function saveArtifactCopy(id: string, path: string) {
  return entry(await post(workspacePath() + '/files/save-artifact', { artifact_id: id, path }))
}
