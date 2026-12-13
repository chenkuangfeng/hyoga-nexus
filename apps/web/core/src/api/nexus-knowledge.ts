/**
 * Nexus knowledge API (apps/api `/api/v1/tenants/{tenant_id}/knowledge*`, openspec 2026-11-06-knowledge-base).
 *
 * K0 provides the capability catalog; later stages add knowledge bases, documents, vector stores and search.
 */
import { get, post } from '@nexus-web/core/utils/request'
import { catalogFromResponse, type CapabilityCatalog } from './nexus-knowledge-capabilities'

export * from './nexus-knowledge-capabilities'

function knowledgePath(tenantId: string): string {
  return `/api/v1/tenants/${encodeURIComponent(tenantId)}/knowledge`
}

/** The capability catalog of the current build; the same for every space the caller belongs to. */
export async function fetchCapabilities(tenantId: string): Promise<CapabilityCatalog> {
  return catalogFromResponse(await get(`${knowledgePath(tenantId)}/capabilities`))
}

// ---------------------------------------------------------------- graph (openspec 2026-11-06-knowledge-base K2)

export type GraphBuildState = 'pending' | 'running' | 'ready' | 'failed' | 'superseded' | 'cancelled'

export interface GraphBuildView {
  id: string
  state: GraphBuildState
  stage: string
  progress: Record<string, unknown>
  mode: string
  entity_count: number
  relation_count: number
  community_count: number
  error: string | null
  attempts: number
  created_at: string
  updated_at: string
}

export interface GraphStatus {
  enabled: boolean
  artifact_error?: string
  /** Active documents whose current version is not covered by the visible graph yet. */
  unindexed_documents: number
  config: { mode: string, store: string, model_id: string | null, entity_types: string[], relation_types: string[],
    instructions: string, cache_type?: string, language?: string, concurrent_requests?: number,
    batch_size?: number, max_tokens?: number, reasoning_effort?: string }
  /** The build search currently uses. */
  ready: GraphBuildView | null
  /** The newest build that is not the visible one (running, pending or failed). */
  latest: GraphBuildView | null
  /** Newest builds, including the ready one, for diagnostics. */
  history?: GraphBuildView[]
}

export interface GraphNode { id: string, name: string, type: string, description: string, degree: number }
export interface GraphEdge { id: string, source: string, target: string, description: string, keywords: string[], weight: number }
export interface GraphOverview {
  nodes: GraphNode[]
  edges: GraphEdge[]
  communities: Array<{ id: string, level: number, title: string, summary: string, size: number }>
  truncated: boolean
  build: GraphBuildView | null
}

export type GraphBrowseResource = 'entities' | 'relations' | 'segments' | 'communities'

export interface GraphBrowseItem {
  id: string
  name?: string
  type?: string
  description?: string
  degree?: number
  source?: string
  target?: string
  source_id?: string
  target_id?: string
  keywords?: string[]
  weight?: number
  source_count?: number
  document_id?: string
  document_name?: string
  version_id?: string
  ordinal?: number
  page?: number | null
  section?: string[]
  content?: string
  entity_count?: number
  relationship_count?: number
  level?: number
  title?: string
  summary?: string
  size?: number
}

export interface GraphBrowseResponse {
  resource: GraphBrowseResource
  items: GraphBrowseItem[]
  total: number
  offset: number
  limit: number
  build: GraphBuildView | null
  restricted: boolean
}

export interface GraphStoreEngine {
  engine: string
  name: string
  status: 'available' | 'planned'
  stage: string | null
  verified: boolean
  builtin: boolean
}

/** A graph store a base can use: the builtin one or a store registered in the space. */
export interface GraphStoreItem { id: string, name: string, engine: string, builtin: boolean }

function basesPath(tenantId: string, kbId: string): string {
  return `${knowledgePath(tenantId)}/bases/${encodeURIComponent(kbId)}`
}

export function fetchGraphStatus(tenantId: string, kbId: string): Promise<GraphStatus> {
  return get(`${basesPath(tenantId, kbId)}/graph`) as unknown as Promise<GraphStatus>
}

export function rebuildGraph(tenantId: string, kbId: string): Promise<GraphBuildView> {
  return post(`${basesPath(tenantId, kbId)}/graph/rebuild`, {}) as unknown as Promise<GraphBuildView>
}

export function fetchGraphOverview(tenantId: string, kbId: string, names: string[] = [], hops = 1): Promise<GraphOverview> {
  const query = new URLSearchParams({ hops: String(hops) })
  if (names.length) query.set('names', names.join(','))
  return get(`${basesPath(tenantId, kbId)}/graph/overview?${query}`) as unknown as Promise<GraphOverview>
}

export function fetchGraphBrowse(tenantId: string, kbId: string, resource: GraphBrowseResource, options: {
  q?: string
  offset?: number
  limit?: number
} = {}): Promise<GraphBrowseResponse> {
  const query = new URLSearchParams({
    resource,
    q: options.q || '',
    offset: String(options.offset || 0),
    limit: String(options.limit || 50),
  })
  return get(`${basesPath(tenantId, kbId)}/graph/browse?${query}`) as unknown as Promise<GraphBrowseResponse>
}

export async function listGraphStores(tenantId: string): Promise<{ items: GraphStoreItem[], engines: GraphStoreEngine[] }> {
  const res: any = await get(`${knowledgePath(tenantId)}/graph-stores`)
  return { items: res.items || [], engines: res.engines || [] }
}

export function createGraphStore(tenantId: string, body: { name: string, engine: string, connection_config: Record<string, unknown> }) {
  return post(`${knowledgePath(tenantId)}/graph-stores`, body)
}

export function testGraphStore(tenantId: string, body: { name: string, engine: string, connection_config: Record<string, unknown> }) {
  return post(`${knowledgePath(tenantId)}/graph-stores/test`, body) as unknown as Promise<{ ok: boolean, message?: string }>
}
