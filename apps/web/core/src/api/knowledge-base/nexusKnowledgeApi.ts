/**
 * Nexus knowledge requests behind the WeKnora-shaped functions of `./index.ts`
 * (openspec 2026-11-06-knowledge-base K0.3 / K1.9).
 *
 * Every call targets `/api/v1/tenants/{effective tenant}/knowledge/...` and converts the answer with
 * `./nexusAdapter`. Features not implemented yet go through {@link planned} (rejects without a request) or
 * {@link plannedEmpty} (resolves an empty WeKnora envelope for read-only lists, so pages render).
 */
import { del, get, getDown, patch, post, postDown, postUpload, put } from '@nexus-web/core/utils/request'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import {
  PlannedFeatureError, ok, pageToOffset, toNexusBaseInput, toNexusFaqInput, toWeKnoraFaqEntry, toWeKnoraBase, toWeKnoraChunk, toWeKnoraKnowledge,
  toWeKnoraSearchHit,
} from './nexusAdapter'

type Json = Record<string, any>

export function knowledgePath(): string {
  const tenantId = useAuthStore().effectiveTenantId || ''
  return `/api/v1/tenants/${encodeURIComponent(tenantId)}/knowledge`
}

export function planned(feature: string, stage: string | null = null): Promise<never> {
  return Promise.reject(new PlannedFeatureError(feature, stage))
}

export function plannedEmpty<T>(data: T, extra: Json = {}): Promise<Json> {
  return Promise.resolve(ok(data, extra))
}

export async function listBases(): Promise<Json> {
  const res: Json = await get(`${knowledgePath()}/bases`)
  return ok((res.items || []).map(toWeKnoraBase))
}

export async function createBase(data: Json): Promise<Json> {
  return ok(toWeKnoraBase(await post(`${knowledgePath()}/bases`, toNexusBaseInput(data))))
}

export async function getBase(id: string): Promise<Json> {
  return ok(toWeKnoraBase(await get(`${knowledgePath()}/bases/${encodeURIComponent(id)}`)))
}

export async function updateBase(id: string, data: Json): Promise<Json> {
  const body = toNexusBaseInput(data)
  return ok(toWeKnoraBase(await patch(`${knowledgePath()}/bases/${encodeURIComponent(id)}`, body)))
}

export async function deleteBase(id: string): Promise<Json> {
  await del(`${knowledgePath()}/bases/${encodeURIComponent(id)}`)
  return ok(null)
}

export async function rebuildBase(id: string): Promise<Json> {
  return ok(await post(`${knowledgePath()}/bases/${encodeURIComponent(id)}/rebuild`, {}))
}

export async function listActivity(id: string, limit = 50): Promise<Json> {
  const res: Json = await get(`${knowledgePath()}/bases/${encodeURIComponent(id)}/activity?limit=${limit}`)
  const rows = (res.items || []).map((item: Json) => ({
    id: item.id, tenant_id: '', actor_user_id: item.actor_user_id, actor_role: '', action: item.action,
    scope_type: 'knowledge_base', scope_id: id, target_type: item.target_type, target_id: item.target_id,
    target_user_id: '', request_path: '', request_method: '', outcome: item.result === 'success' ? 'success' : item.result,
    details: item.metadata ?? null, created_at: item.created_at,
  }))
  return { success: true, data: rows }
}

export async function uploadDocument(kbId: string, file: File, fileName: string | undefined,
  onProgress?: (event: any) => void, config?: { signal?: AbortSignal }): Promise<Json> {
  const form = new FormData()
  form.append('file', file)
  if (fileName) form.append('filename', fileName)
  const res: Json = await postUpload(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/documents`, form,
    onProgress, config)
  return ok(toWeKnoraKnowledge(res.document), { deduplicated: res.deduplicated === true })
}

export async function listDocuments(kbId: string, params: Json): Promise<Json> {
  const { offset, limit } = pageToOffset(params.page, params.page_size)
  const query = new URLSearchParams({ offset: String(offset), limit: String(limit) })
  if (params.keyword) query.set('keyword', String(params.keyword))
  if (params.tag_ids) query.set('tag_ids', String(params.tag_ids))
  if (params.file_type) query.set('file_type', String(params.file_type))
  if (params.parse_status) query.set('parse_status', String(params.parse_status))
  if (params.source) query.set('source', String(params.source))
  if (params.start_time) query.set('start_time', String(params.start_time))
  if (params.end_time) query.set('end_time', String(params.end_time))
  query.set('sort_by', String(params.sort_by || 'created_at'))
  query.set('sort_order', String(params.sort_order || 'desc'))
  if (params.folder_path !== undefined) {
    query.set('folder_path', String(params.folder_path))
    query.set('folder_recursive', String(params.folder_recursive === true))
  }
  const res: Json = await get(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/documents?${query}`)
  return ok((res.items || []).map((doc: Json) => toWeKnoraKnowledge(doc)), {
    total: res.total ?? 0, page: params.page ?? 1, page_size: limit })
}

export async function getDocument(id: string): Promise<Json> {
  return ok(toWeKnoraKnowledge(await get(`${knowledgePath()}/documents/${encodeURIComponent(id)}`)))
}

export async function retryDocument(id: string): Promise<Json> {
  return ok(await post(`${knowledgePath()}/documents/${encodeURIComponent(id)}/retry`, {}))
}

export async function deleteDocument(id: string): Promise<Json> {
  await del(`${knowledgePath()}/documents/${encodeURIComponent(id)}`)
  return ok(null)
}

export function downloadDocument(id: string): Promise<Blob> {
  return getDown(`${knowledgePath()}/documents/${encodeURIComponent(id)}/download`)
}

export async function createKnowledgeFromUrl(kbId: string, data: Json): Promise<Json> {
  const body = {
    url: data.url,
    file_name: data.file_name ?? '',
    file_type: data.file_type ?? '',
    title: data.title ?? '',
    tag_ids: Array.isArray(data.tag_ids) ? data.tag_ids : [],
    enable_multimodel: data.enable_multimodel,
    process_config: data.process_config,
    channel: 'web',
  }
  return ok(toWeKnoraKnowledge(await post(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/url`, body)))
}

export async function createManualKnowledge(kbId: string, data: Json): Promise<Json> {
  return ok(toWeKnoraKnowledge(await post(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/manual`, {
    title: data.title ?? '', content: data.content ?? '', status: data.status ?? 'draft',
    tag_ids: Array.isArray(data.tag_ids) ? data.tag_ids : [], process_config: data.process_config,
  })))
}

export async function updateManualKnowledge(id: string, data: Json): Promise<Json> {
  return ok(toWeKnoraKnowledge(await put(`${knowledgePath()}/manual/${encodeURIComponent(id)}`, {
    title: data.title ?? '', content: data.content ?? '', status: data.status ?? 'draft',
    tag_ids: Array.isArray(data.tag_ids) ? data.tag_ids : [], process_config: data.process_config,
  })))
}

export async function cancelKnowledgeParse(id: string): Promise<Json> {
  return ok(toWeKnoraKnowledge(await post(
    `${knowledgePath()}/documents/${encodeURIComponent(id)}/cancel-parse`, {})))
}

export async function getKnowledgeSpans(id: string, attempt?: number): Promise<Json> {
  const query = attempt ? `?attempt=${encodeURIComponent(String(attempt))}` : ''
  return ok(await get(`${knowledgePath()}/documents/${encodeURIComponent(id)}/spans${query}`))
}

export function batchDownloadKnowledge(kbId: string, ids: string[], signal?: AbortSignal): Promise<Blob> {
  return postDown(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/documents/batch-download`,
    { ids }, { signal })
}

export async function listMoveTargets(sourceKbId: string): Promise<Json> {
  const res: Json = await get(`${knowledgePath()}/bases/${encodeURIComponent(sourceKbId)}/move-targets`)
  return ok((res.items || []).map(toWeKnoraBase))
}

export async function moveKnowledge(data: Json): Promise<Json> {
  return ok(await post(`${knowledgePath()}/move`, {
    knowledge_ids: data.knowledge_ids, source_kb_id: data.source_kb_id,
    target_kb_id: data.target_kb_id, mode: data.mode,
  }))
}

export async function getKnowledgeMoveProgress(taskId: string): Promise<Json> {
  return ok(await get(`${knowledgePath()}/move/progress/${encodeURIComponent(taskId)}`))
}

export async function copyKnowledgeBase(data: { source_id: string; target_id?: string }): Promise<Json> {
  return ok(await post(`${knowledgePath()}/copy`, data))
}

export async function getKnowledgeCopyProgress(taskId: string): Promise<Json> {
  const res: Json = await get(`${knowledgePath()}/copy/progress/${encodeURIComponent(taskId)}`)
  return ok(res.data ?? res)
}

export async function batchDeleteKnowledge(kbId: string, ids: string[]): Promise<Json> {
  return ok(await post(`${knowledgePath()}/batch-delete`, { kb_id: kbId, ids }))
}

export async function batchReparseKnowledge(kbId: string, ids: string[],
  processConfig?: Record<string, unknown>): Promise<Json> {
  return ok(await post(`${knowledgePath()}/batch-reparse`, {
    kb_id: kbId, ids, ...(processConfig ? { process_config: processConfig } : {}),
  }))
}

export function previewKnowledgeFile(id: string): Promise<Blob> {
  return getDown(`${knowledgePath()}/documents/${encodeURIComponent(id)}/preview`)
}

export async function duplicateKnowledgeBase(id: string): Promise<Json> {
  return ok(toWeKnoraBase(await post(`${knowledgePath()}/bases/${encodeURIComponent(id)}/duplicate`, {})))
}

export async function listChunks(id: string, page: number, pageSize: number): Promise<Json> {
  const limit = Math.max(1, Math.min(Number(pageSize) || 25, 100))
  const current = Math.max(1, Number(page) || 1)
  const query = new URLSearchParams({ page: String(current), page_size: String(limit), chunk_type: 'text' })
  const res: Json = await get(`${knowledgePath()}/documents/${encodeURIComponent(id)}/chunks?${query}`)
  return ok((res.items || []).map((chunk: Json) => toWeKnoraChunk(chunk, id)), {
    total: res.total ?? 0, page: res.page ?? current, page_size: res.page_size ?? limit })
}

export async function updateDocumentChunk(knowledgeId: string, chunkId: string, data: Json): Promise<Json> {
  const res: Json = await put(`${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}/chunks/${encodeURIComponent(chunkId)}`, {
    content: data.content,
    is_enabled: data.is_enabled,
    expected_revision: data.expected_revision,
  })
  return ok(toWeKnoraChunk(res.chunk, knowledgeId), {
    summary_status: res.summary_status, description: res.description, index_status: res.chunk?.index_status })
}

export async function listChunkRevisions(knowledgeId: string, chunkId: string): Promise<Json> {
  const res: Json = await get(`${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}/chunks/${encodeURIComponent(chunkId)}/revisions`)
  return ok(res.items || [])
}

export async function revertDocumentChunk(knowledgeId: string, chunkId: string, revision: number,
  expectedRevision: number): Promise<Json> {
  const res: Json = await post(`${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}/chunks/${encodeURIComponent(chunkId)}/revert`, {
    revision, expected_revision: expectedRevision,
  })
  return ok(toWeKnoraChunk(res.chunk, knowledgeId), {
    summary_status: res.summary_status, description: res.description, index_status: res.chunk?.index_status })
}

export async function getChunkByIdOnly(chunkId: string): Promise<Json> {
  return ok(toWeKnoraChunk(await get(`${knowledgePath()}/chunks/by-id/${encodeURIComponent(chunkId)}`), ''))
}

export async function upsertGeneratedQuestion(chunkId: string, question: string, questionId?: string): Promise<Json> {
  const body: Json = { question }
  if (questionId) body.question_id = questionId
  const res: Json = await put(`${knowledgePath()}/chunks/by-id/${encodeURIComponent(chunkId)}/questions`, body)
  return ok(res.item, { index_status: res.index_status })
}

export async function deleteGeneratedQuestion(chunkId: string, questionId: string): Promise<Json> {
  return ok(await del(`${knowledgePath()}/chunks/by-id/${encodeURIComponent(chunkId)}/questions`, { question_id: questionId }))
}

export async function regenerateGeneratedQuestions(chunkId: string): Promise<Json> {
  const res: Json = await post(`${knowledgePath()}/chunks/by-id/${encodeURIComponent(chunkId)}/questions/regenerate`, {})
  return ok(res.items || [], { index_status: res.index_status })
}

export async function updateKnowledgeMetadata(knowledgeId: string, customMetadata: Record<string, unknown>): Promise<Json> {
  return ok(toWeKnoraKnowledge(await put(`${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}`, {
    custom_metadata: customMetadata,
  })))
}

export async function updateKnowledgeSummary(knowledgeId: string, description: string): Promise<Json> {
  return ok(toWeKnoraKnowledge(await put(`${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}`, {
    description,
  })))
}

export async function regenerateKnowledgeSummary(knowledgeId: string): Promise<Json> {
  return ok(toWeKnoraKnowledge(await post(
    `${knowledgePath()}/documents/${encodeURIComponent(knowledgeId)}/regenerate-summary`, {})))
}

export async function searchBases(query: string, kbIds?: string[], limit = 10): Promise<Json> {
  const body: Json = { query, limit }
  if (kbIds?.length) body.kb_ids = kbIds
  const res: Json = await post(`${knowledgePath()}/search`, body)
  return ok((res.items || []).map(toWeKnoraSearchHit), { degraded: res.degraded || [], ignored: res.ignored || [] })
}

// ---------------------------------------------------------------- image registry

export async function fetchImageAttrSchema(): Promise<Json> {
  const res: Json = await get('/api/v1/image-attrs/schema')
  return ok(res.data ?? res)
}

export async function fetchImagePipelines(): Promise<Json> {
  const res: Json = await get('/api/v1/image-pipelines')
  return ok(res.data ?? res)
}

export async function validateImagePipelines(pipelineId: string,
  params: Record<string, unknown>): Promise<Json> {
  const res: Json = await post('/api/v1/image-pipelines/validate', { pipeline_id: pipelineId, params })
  return ok(res.data ?? res)
}

// ---------------------------------------------------------------- FAQ (K3)

function faqPath(kbId: string): string {
  return `${knowledgePath()}/bases/${encodeURIComponent(kbId)}/faq`
}

export async function listFaq(kbId: string, params: Json): Promise<Json> {
  const pageSize = Math.max(1, Math.min(Number(params.page_size) || 20, 200))
  const page = Math.max(1, Number(params.page) || 1)
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (params.keyword) query.set('keyword', String(params.keyword))
  if (params.tag_ids) query.set('tag_ids', String(params.tag_ids))
  if (typeof params.is_enabled === 'boolean') query.set('is_enabled', String(params.is_enabled))
  const res: Json = await get(`${faqPath(kbId)}/entries?${query}`)
  return ok({ data: (res.data || res.items || []).map(toWeKnoraFaqEntry), total: res.total ?? 0 })
}

export async function createFaq(kbId: string, data: Json): Promise<Json> {
  const res: Json = await post(`${faqPath(kbId)}/entry`, toNexusFaqInput(data))
  return ok(toWeKnoraFaqEntry(res.data ?? res))
}

export async function updateFaq(kbId: string, entryId: string, data: Json): Promise<Json> {
  return ok(toWeKnoraFaqEntry(await put(`${faqPath(kbId)}/entries/${encodeURIComponent(entryId)}`, toNexusFaqInput(data))))
}

export async function updateFaqFields(kbId: string, ids: string[], fields: Json): Promise<Json> {
  return ok(await patch(`${faqPath(kbId)}/entries`, { ids, ...fields }))
}

export async function deleteFaq(kbId: string, ids: string[]): Promise<Json> {
  return ok(await del(`${faqPath(kbId)}/entries`, { ids }))
}

export async function updateFaqTagBatch(kbId: string,
  updates: Record<string | number, string | number | null>): Promise<Json> {
  return ok(await put(`${faqPath(kbId)}/entries/tags`, { updates }))
}

export async function updateFaqFieldsBatch(kbId: string, data: Json): Promise<Json> {
  return ok(await put(`${faqPath(kbId)}/entries/fields`, data))
}

/** Import entries. The server answers at once; the result is persisted on the base. */
export async function importFaq(kbId: string, entries: Json[], mode: 'append' | 'replace'): Promise<Json> {
  const result: Json = await post(`${faqPath(kbId)}/import`, { entries: entries.map(toNexusFaqInput), mode })
  return ok({ task_id: result.task_id ?? `faq-import:${kbId}` })
}

/** The persisted last import result (WeKnora keeps it across refreshes). */
export async function lastFaqImportResult(kbId: string): Promise<Json> {
  const res: Json = await get(`${faqPath(kbId)}/import/last-result`)
  return res.data ? ok(res.data) : ok(null)
}

export async function faqImportProgress(taskId: string): Promise<Json> {
  const kbId = taskId.startsWith('faq-import:') ? taskId.slice('faq-import:'.length) : ''
  if (!kbId) return Promise.reject(new PlannedFeatureError('导入任务已过期'))
  return lastFaqImportResult(kbId)
}

export async function updateFaqImportResultDisplay(kbId: string, status: 'open' | 'close'): Promise<Json> {
  const res: Json = await put(`${faqPath(kbId)}/import/last-result/display`, { display_status: status })
  return ok(res.data ?? null)
}

export async function searchKnowledgeFiles(keyword: string, offset = 0, limit = 20,
  fileTypes?: string[], recent = false): Promise<Json> {
  const query = new URLSearchParams()
  if (keyword) query.set('keyword', keyword)
  if (recent) query.set('recent', 'true')
  query.set('offset', String(offset))
  query.set('limit', String(limit))
  if (fileTypes?.length) query.set('file_types', fileTypes.join(','))
  const res: Json = await get(`${knowledgePath()}/search?${query}`)
  return ok(res.items ?? [], { total: res.total ?? 0, has_more: res.has_more ?? false })
}

export async function searchFaq(kbId: string, queryText: string, matchCount = 10): Promise<Json> {
  const res: Json = await post(`${faqPath(kbId)}/search`, { query_text: queryText, match_count: matchCount })
  return ok((res.items || []).map((hit: Json) => ({
    ...toWeKnoraFaqEntry({ id: hit.document_id, kb_id: hit.kb_id, standard_question: hit.filename,
      answers: String(hit.content || '').split('答：').slice(1) }),
    score: hit.score, match_type: Object.keys(hit.channels || {}).length > 1 ? 'hybrid'
      : hit.channels?.vector !== undefined ? 'vector' : 'keyword' })))
}

export function exportFaq(kbId: string, format: 'csv' | 'json'): Promise<Blob> {
  return getDown(`${faqPath(kbId)}/entries/export?format=${format}`)
}

// ---------------------------------------------------------------- organization (K5)

export async function listTags(kbId: string, params: Json = {}): Promise<Json> {
  const query = params.keyword ? `?keyword=${encodeURIComponent(String(params.keyword))}` : ''
  const res: Json = await get(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/tags${query}`)
  const items = res.items || []
  return ok({ data: items, total: items.length }, { total: items.length })
}

export async function createTag(kbId: string, data: Json): Promise<Json> {
  return ok(await post(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/tags`, data))
}

export async function updateTag(kbId: string, tagId: string, data: Json): Promise<Json> {
  return ok(await put(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/tags/${encodeURIComponent(tagId)}`, data))
}

export async function deleteTag(kbId: string, tagId: string, force: boolean): Promise<Json> {
  return ok(await del(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/tags/${encodeURIComponent(tagId)}?force=${force}`))
}

export async function setDocumentTags(updates: Record<string, string[]>): Promise<Json> {
  return ok(await put(`${knowledgePath()}/document-tags`, { updates }))
}

export async function organizeDocuments(kbId: string, ids: string[], changes: Json): Promise<Json> {
  return ok(await patch(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/documents`, { ids, ...changes }))
}

export async function folderTree(kbId: string): Promise<Json> {
  return ok(await get(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/folders`))
}

export async function createFolder(kbId: string, path: string): Promise<string> {
  const result = await post<{ path: string }>(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/folders`, { path })
  if (typeof result.path !== 'string' || !result.path) throw new Error('Invalid folder response')
  return result.path
}

export async function renameFolder(kbId: string, source: string, target: string): Promise<Json> {
  return ok(await put(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/folders`, { source, target }))
}

export async function togglePin(kbId: string): Promise<Json> {
  return ok(await put(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/pin`, {}))
}

export async function generateProfile(kbId: string): Promise<Json> {
  return ok(await post(`${knowledgePath()}/bases/${encodeURIComponent(kbId)}/profile/generate`, {}))
}
