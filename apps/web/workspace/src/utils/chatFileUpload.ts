import type { WorkspaceEntry, WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { sanitizeUploadFilename } from './workspacePath'

export interface ChatUploadStoreLike {
  chat: boolean
  changed: number
  startUpload(id: string, name: string): boolean
  finishUpload(id: string): void
  attach(file: WorkspaceRef): void
}

export interface ChatUploadDeps {
  store: ChatUploadStoreLike
  getScopeKey: () => string
  uploadFile: (file: File, path: string, options: { autoRename: true }) => Promise<WorkspaceEntry>
  onLimitReached: () => void
  onFileError: (displayName: string, error: unknown) => void
  now?: () => number
  concurrency?: number
}

/** Extract local files from a clipboard paste event without affecting pure-text pastes. */
export function extractClipboardFiles(clipboardData: DataTransfer | null | undefined): File[] {
  if (!clipboardData) return []
  if (clipboardData.files && clipboardData.files.length > 0) {
    return Array.from(clipboardData.files)
  }
  const files: File[] = []
  if (clipboardData.items) {
    for (const item of Array.from(clipboardData.items)) {
      if (item.kind === 'file') {
        const file = item.getAsFile()
        if (file) files.push(file)
      }
    }
  }
  return files
}

/**
 * Upload local files to `/uploads/` with atomic `auto_rename=true` and attach each
 * successful entry to the chat composer reference bar.
 */
export async function uploadLocalFilesToChat(
  files: readonly File[],
  deps: ChatUploadDeps,
): Promise<{ uploaded: WorkspaceEntry[]; failed: number; skipped: number }> {
  if (!files.length || !deps.store.chat) {
    return { uploaded: [], failed: 0, skipped: 0 }
  }
  const now = deps.now ?? (() => Date.now())
  const startScope = deps.getScopeKey()
  const accepted: Array<{ token: string; file: File; safeName: string; displayName: string }> = []
  let skipped = 0

  for (let idx = 0; idx < files.length; idx += 1) {
    const file = files[idx]
    const safeName = sanitizeUploadFilename(file.name, now() + idx)
    const displayName = file.name?.trim() || safeName
    const token = `upload-${now()}-${idx}-${Math.random().toString(36).slice(2, 8)}`
    if (!deps.store.startUpload(token, displayName)) {
      skipped += files.length - idx
      break
    }
    accepted.push({ token, file, safeName, displayName })
  }

  if (skipped > 0) {
    deps.onLimitReached()
  }
  if (!accepted.length) {
    return { uploaded: [], failed: 0, skipped }
  }

  const uploaded: WorkspaceEntry[] = []
  let failed = 0
  let cursor = 0
  const concurrency = Math.max(1, deps.concurrency ?? 3)

  const worker = async () => {
    while (cursor < accepted.length) {
      const item = accepted[cursor++]
      try {
        const entry = await deps.uploadFile(item.file, `/uploads/${item.safeName}`, { autoRename: true })
        deps.store.finishUpload(item.token)
        if (deps.getScopeKey() !== startScope) continue
        deps.store.attach({ name: entry.name, path: entry.path, revision: entry.revision })
        uploaded.push(entry)
      } catch (error) {
        deps.store.finishUpload(item.token)
        failed += 1
        if (deps.getScopeKey() === startScope) {
          deps.onFileError(item.displayName, error)
        }
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, accepted.length) }, worker))

  if (uploaded.length > 0 && deps.getScopeKey() === startScope) {
    deps.store.changed += 1
  }
  return { uploaded, failed, skipped }
}
