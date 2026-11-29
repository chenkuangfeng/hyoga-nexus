import {
  clearSessionMessages,
  delSession,
  pinSession,
  unpinSession,
  updateSession,
} from '@nexus-web/core/api/chat/index'
import { deleteSession, isRecord } from '@nexus-web/core/api/native-runs'

export const SESSION_MUTATION_EVENT = 'nexus:session-mutation'

export interface SessionMutationPatch {
  title?: string
  is_pinned?: boolean
  pinned_at?: string | null
}

export interface SessionMutationDetail {
  sessionId: string
  patch?: SessionMutationPatch
  messagesCleared?: boolean
  removed?: boolean
}

export function notifySessionMutation(detail: SessionMutationDetail): void {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent<SessionMutationDetail>(SESSION_MUTATION_EVENT, { detail }))
}

function ensureSuccess(response: any): any {
  if (!response?.success) {
    throw new Error(response?.message || 'session mutation failed')
  }
  return response
}

export async function renameSession(
  sessionId: string,
  title: string,
  description = '',
): Promise<any> {
  const response = ensureSuccess(await updateSession(sessionId, { title, description }))
  const nextTitle = response.data?.title || title
  notifySessionMutation({ sessionId, patch: { title: nextTitle } })
  return response.data
}

export async function setSessionPinned(sessionId: string, pinned: boolean): Promise<void> {
  const response = ensureSuccess(pinned ? await pinSession(sessionId) : await unpinSession(sessionId))
  notifySessionMutation({
    sessionId,
    patch: {
      is_pinned: pinned,
      pinned_at: pinned ? new Date().toISOString() : null,
    },
  })
}

export async function clearSession(sessionId: string): Promise<void> {
  ensureSuccess(await clearSessionMessages(sessionId))
  notifySessionMutation({ sessionId, messagesCleared: true })
}

export async function removeSession(sessionId: string): Promise<void> {
  ensureSuccess(await delSession(sessionId))
  notifySessionMutation({ sessionId, removed: true })
}

/** Poll accepted deletions; worker retries independently when the browser leaves. */
export async function removeNativeSession(tenantId: string, sessionId: string): Promise<boolean> {
  let accepted = false
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      if (await deleteSession(tenantId, sessionId)) {
        notifySessionMutation({ sessionId, removed: true })
        return true
      }
      accepted = true
    } catch (error: unknown) {
      const status = isRecord(error) ? error.status : undefined
      const gone = isRecord(error) && isRecord(error.error) && error.error.code === 'session_unavailable'
      if (accepted && status === 404 && gone) {
        notifySessionMutation({ sessionId, removed: true })
        return true
      }
      if (!accepted || status === 401 || status === 403) throw error
      // Once accepted, transient polling failures must not turn a durable deletion into a failure.
    }
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
  return false
}
