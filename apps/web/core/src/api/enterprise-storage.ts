/** 当前企业知识文件存储配置。能力受服务端目录与权限策略约束。 */
import { get, post, put, del } from '../utils/request'

export interface EnterpriseStorageBackend {
  id: string
  name: string
  provider: string
  builtin: boolean
  config: Record<string, unknown>
}

export interface StorageFieldCondition {
  field: string
  equals?: unknown
  not_equals?: unknown
}

export type StorageFieldGroup = 'basic' | 'connection' | 'advanced'

export interface EnterpriseStorageField {
  name: string
  type: 'string' | 'select' | 'boolean'
  required: boolean
  sensitive: boolean
  description: string
  group: StorageFieldGroup
  visible_when: StorageFieldCondition[]
  required_when: StorageFieldCondition[]
  default?: string | boolean
  options?: string[]
}

export interface EnterpriseStorageProvider {
  type: string
  display_name: string
  status: string
  stage: string | null
  verified: boolean
  fields: EnterpriseStorageField[]
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('admin_response_invalid')
  return value as Record<string, unknown>
}
function backend(value: unknown): EnterpriseStorageBackend {
  const row = object(value), config = object(row.config)
  if (typeof row.id !== 'string' || typeof row.name !== 'string' || typeof row.provider !== 'string' || typeof row.builtin !== 'boolean') throw new Error('admin_response_invalid')
  return { id: row.id, name: row.name, provider: row.provider, builtin: row.builtin, config }
}
function condition(value: unknown): StorageFieldCondition {
  const row = object(value)
  if (typeof row.field !== 'string' || (!('equals' in row) && !('not_equals' in row))) throw new Error('admin_response_invalid')
  return { field: row.field, ...('equals' in row ? { equals: row.equals } : {}), ...('not_equals' in row ? { not_equals: row.not_equals } : {}) }
}
function field(value: unknown): EnterpriseStorageField {
  const row = object(value)
  const conditions = (key: string): StorageFieldCondition[] => {
    const items = row[key]
    if (!Array.isArray(items)) throw new Error('admin_response_invalid')
    return items.map(condition)
  }
  const group = row.group
  if (typeof row.name !== 'string' || typeof row.description !== 'string' || typeof row.type !== 'string'
    || typeof row.required !== 'boolean' || typeof row.sensitive !== 'boolean'
    || (group !== 'basic' && group !== 'connection' && group !== 'advanced')) throw new Error('admin_response_invalid')
  if (row.default !== undefined && typeof row.default !== 'string' && typeof row.default !== 'boolean') throw new Error('admin_response_invalid')
  if (row.options !== undefined && (!Array.isArray(row.options) || !row.options.every(item => typeof item === 'string'))) throw new Error('admin_response_invalid')
  return {
    name: row.name, type: row.type as EnterpriseStorageField['type'], required: row.required, sensitive: row.sensitive,
    description: row.description, group, visible_when: conditions('visible_when'), required_when: conditions('required_when'),
    ...(row.default !== undefined ? { default: row.default } : {}),
    ...(row.options !== undefined ? { options: row.options as string[] } : {}),
  }
}
function provider(value: unknown): EnterpriseStorageProvider {
  const row = object(value)
  if (typeof row.type !== 'string' || typeof row.display_name !== 'string' || typeof row.status !== 'string'
    || (row.stage !== null && typeof row.stage !== 'string') || typeof row.verified !== 'boolean' || !Array.isArray(row.fields)) throw new Error('admin_response_invalid')
  return { type: row.type, display_name: row.display_name, status: row.status, stage: row.stage, verified: row.verified, fields: row.fields.map(field) }
}
function tenantPath(tenantId: string): string { return `/api/v1/tenants/${encodeURIComponent(tenantId)}/admin/knowledge/storage-backends` }
function knowledgePath(tenantId: string): string { return `/api/v1/tenants/${encodeURIComponent(tenantId)}/admin/knowledge` }
/** 能力目录中已实现的存储提供方及动态字段；计划提供方不会返回。 */
export async function listEnterpriseStorageProviders(tenantId: string): Promise<EnterpriseStorageProvider[]> {
  const response = object(await get(`${knowledgePath(tenantId)}/storage-backend-types`))
  if (!Array.isArray(response.items)) throw new Error('admin_response_invalid')
  return response.items.map(provider)
}
/** 列出当前企业可见的内置与自定义存储后端。 */
export async function listEnterpriseStorageBackends(tenantId: string): Promise<EnterpriseStorageBackend[]> {
  const response = object(await get(tenantPath(tenantId)))
  if (!Array.isArray(response.items)) throw new Error('admin_response_invalid')
  return response.items.map(backend)
}
/** 添加存储提供方配置；服务端会先实际探测连接，失败不落库。 */
export async function createEnterpriseStorageBackend(tenantId: string, input: { name: string; provider: string; config: Record<string, unknown> }): Promise<EnterpriseStorageBackend> {
  return backend(await post(tenantPath(tenantId), input))
}
/** 只允许更新名称；提供方与连接配置创建后不可变。 */
export async function updateEnterpriseStorageBackend(tenantId: string, id: string, input: { name: string }): Promise<EnterpriseStorageBackend> {
  return backend(await put(`${tenantPath(tenantId)}/${encodeURIComponent(id)}`, input))
}
/** 删除自定义配置；若知识库正在使用，服务端会拒绝。 */
export async function deleteEnterpriseStorageBackend(tenantId: string, id: string): Promise<void> {
  await del(`${tenantPath(tenantId)}/${encodeURIComponent(id)}`)
}
/** 测试已保存后端，返回后端提供的连通结果。 */
export async function testEnterpriseStorageBackend(tenantId: string, id: string): Promise<{ ok: boolean; message?: string }> {
  const response = object(await post(`${tenantPath(tenantId)}/${encodeURIComponent(id)}/test`, {}))
  if (typeof response.ok !== 'boolean') throw new Error('admin_response_invalid')
  return { ok: response.ok, message: typeof response.message === 'string' ? response.message : undefined }
}
/** 测试未保存配置，不要求名称也不持久化；仍由服务端复核角色、提供方与部署策略。 */
export async function testEnterpriseStorageDraft(tenantId: string, input: { provider: string; config: Record<string, unknown> }): Promise<{ ok: boolean; message?: string }> {
  const response = object(await post(`${tenantPath(tenantId)}/test`, input))
  if (typeof response.ok !== 'boolean') throw new Error('admin_response_invalid')
  return { ok: response.ok, message: typeof response.message === 'string' ? response.message : undefined }
}
