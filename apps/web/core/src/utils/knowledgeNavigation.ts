/**
 * Knowledge content pages keep browsing state in the URL. Moving between tabs, a Wiki page and its graph, or a
 * document reference is not a new workspace entry, so routers must not re-run identity and permission bootstrap.
 */
const BROWSING_QUERY_KEYS = new Set(['tab', 'slug', 'wiki_view', 'knowledge_id', 'editor'])
const CONTENT_PATHS = [/^\/knowledge\/[^/]+\/content\/?$/, /^\/platform\/knowledge-bases\/[^/]+\/?$/]

export type KnowledgeRouteQuery = Record<string, unknown> | undefined

/** Whether `path` is a knowledge base content page in either application shell. */
export function isKnowledgeContentPath(path: string | null | undefined): boolean {
  return Boolean(path && CONTENT_PATHS.some(pattern => pattern.test(path)))
}

/**
 * True when the navigation only changes browsing state on the same knowledge content page.
 *
 * Any other query key, or a path change, still requires the normal authentication and permission checks.
 */
export function isKnowledgeBrowsingTransition(toPath: string | null | undefined,
  fromPath: string | null | undefined, toQuery: KnowledgeRouteQuery, fromQuery: KnowledgeRouteQuery): boolean {
  if (!toPath || toPath !== fromPath || !isKnowledgeContentPath(toPath)) return false
  const next = toQuery || {}
  const previous = fromQuery || {}
  const changed = [...BROWSING_QUERY_KEYS].some(key => JSON.stringify(next[key]) !== JSON.stringify(previous[key]))
  if (!changed) return false
  return [...new Set([...Object.keys(next), ...Object.keys(previous)])]
    .every(key => BROWSING_QUERY_KEYS.has(key) || JSON.stringify(next[key]) === JSON.stringify(previous[key]))
}
