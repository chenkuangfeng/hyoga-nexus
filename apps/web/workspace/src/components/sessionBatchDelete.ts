import type { BatchDeleteSessionFailure, BatchDeleteSessionsResult } from '@nexus-web/core/api/native-runs'

/** Server-enforced upper bound per `POST .../sessions/batch-delete` call. */
export const BATCH_DELETE_CHUNK_SIZE = 50

/** Concurrency cap when checking unsaved artifacts across selected sessions. */
export const BATCH_ARTIFACT_CHECK_CONCURRENCY = 4

export interface BatchDeletableCandidate {
  id: string
  owner_user_id?: string
  status?: string
}

/** Only conversations owned by the current user and not already deleting can be selected. */
export function isSessionBatchDeletable(
  item: BatchDeletableCandidate,
  currentUserId: string | undefined,
  deletingIds: ReadonlySet<string>,
): boolean {
  if (!currentUserId || !item.id) return false
  if (item.owner_user_id !== currentUserId) return false
  if (item.status === 'deleting' || deletingIds.has(item.id)) return false
  return true
}

export interface SessionArtifactSummary {
  id: string
  file_name: string
  source_path?: string
}

export interface SavedArtifactOverviewPage {
  entries: Array<{ artifact_id?: string }>
  more: boolean
}

export interface BatchUnsavedArtifactReport {
  affectedSessions: number
  unsavedCount: number
  previewNames: string[]
  checkFailed: boolean
}

/**
 * Inspect selected sessions for outputs not yet saved into the user's workspace.
 * Reads the saved index once, then checks each session with bounded concurrency.
 */
export async function collectBatchUnsavedArtifacts(
  sessionIds: readonly string[],
  fetchSavedPage: (offset: number) => Promise<SavedArtifactOverviewPage>,
  fetchSessionArtifacts: (sessionId: string) => Promise<SessionArtifactSummary[]>,
  options: { concurrency?: number; maxSavedPages?: number; maxPreviewNames?: number } = {},
): Promise<BatchUnsavedArtifactReport> {
  const ids = [...new Set(sessionIds.filter(Boolean))]
  if (!ids.length) {
    return { affectedSessions: 0, unsavedCount: 0, previewNames: [], checkFailed: false }
  }
  const concurrency = Math.max(1, options.concurrency ?? BATCH_ARTIFACT_CHECK_CONCURRENCY)
  const maxSavedPages = Math.max(1, options.maxSavedPages ?? 20)
  const maxPreviewNames = Math.max(1, options.maxPreviewNames ?? 4)

  const savedIds = new Set<string>()
  try {
    let offset = 0
    for (let page = 0; page < maxSavedPages; page += 1) {
      const res = await fetchSavedPage(offset)
      for (const row of res.entries) {
        if (row.artifact_id) savedIds.add(row.artifact_id)
      }
      if (!res.more || !res.entries.length) break
      offset += res.entries.length
    }
  } catch {
    return { affectedSessions: 0, unsavedCount: 0, previewNames: [], checkFailed: true }
  }

  let cursor = 0
  let affectedSessions = 0
  let unsavedCount = 0
  let checkFailed = false
  const previewNames: string[] = []
  const seenNames = new Set<string>()

  const worker = async () => {
    while (cursor < ids.length) {
      const sessionId = ids[cursor++]
      try {
        const artifacts = await fetchSessionArtifacts(sessionId)
        const latestByKey = new Map<string, SessionArtifactSummary>()
        for (const art of artifacts) {
          latestByKey.set(art.source_path || art.file_name || art.id, art)
        }
        const unsaved = [...latestByKey.values()].filter(art => !savedIds.has(art.id))
        if (unsaved.length > 0) {
          affectedSessions += 1
          unsavedCount += unsaved.length
          for (const art of unsaved) {
            const label = art.file_name || art.source_path || art.id
            if (previewNames.length < maxPreviewNames && !seenNames.has(label)) {
              seenNames.add(label)
              previewNames.push(label)
            }
          }
        }
      } catch {
        checkFailed = true
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, ids.length) }, worker))
  return { affectedSessions, unsavedCount, previewNames, checkFailed }
}

/**
 * Split arbitrarily many selected session IDs into <=50-item chunks and run them serially,
 * aggregating deleted, pending, and failed outcomes across all chunks.
 */
export async function executeBatchDeleteChunks(
  tenantId: string,
  sessionIds: readonly string[],
  deleteBatch: (tenantId: string, chunk: string[], force: boolean) => Promise<BatchDeleteSessionsResult>,
  force = true,
  chunkSize = BATCH_DELETE_CHUNK_SIZE,
): Promise<BatchDeleteSessionsResult> {
  const uniqueIds = [...new Set(sessionIds.filter(Boolean))]
  const deleted: string[] = []
  const pending: string[] = []
  const failed: BatchDeleteSessionFailure[] = []
  const size = Math.max(1, chunkSize)

  for (let i = 0; i < uniqueIds.length; i += size) {
    const chunk = uniqueIds.slice(i, i + size)
    const res = await deleteBatch(tenantId, chunk, force)
    deleted.push(...res.deleted)
    pending.push(...res.pending)
    failed.push(...res.failed)
  }

  return { deleted, pending, failed }
}
