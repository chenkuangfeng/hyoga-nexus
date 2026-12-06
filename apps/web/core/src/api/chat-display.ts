/** 个人对话显示偏好：校验服务端回执，保持既有认证偏好接口的响应契约。 */
import type { ChatDisplayPreferences } from './auth/index'

export type ToolProgressMode = ChatDisplayPreferences['mode']
export const TOOL_PROGRESS_MODES: ToolProgressMode[] = ['new', 'all', 'verbose', 'off']
export const DEFAULT_CHAT_DISPLAY: ChatDisplayPreferences = {
  mode: 'new', friendly_tool_labels: true, auto_collapse: true,
}

/** 兼容尚未设置偏好的账号；无效旧值按字段回退。 */
export function normalizeChatDisplay(value: unknown): ChatDisplayPreferences {
  const data = value && typeof value === 'object' ? value as Record<string, unknown> : {}
  return {
    mode: TOOL_PROGRESS_MODES.includes(data.mode as ToolProgressMode) ? data.mode as ToolProgressMode : 'new',
    friendly_tool_labels: typeof data.friendly_tool_labels === 'boolean' ? data.friendly_tool_labels : true,
    auto_collapse: typeof data.auto_collapse === 'boolean' ? data.auto_collapse : true,
  }
}

/** 保存当前账号偏好；非法或失败回执不更新本地状态。 */
export async function saveChatDisplay(value: ChatDisplayPreferences): Promise<ChatDisplayPreferences> {
  const { put } = await import('@nexus-web/core/utils/request')
  const response: unknown = await put('/api/v1/auth/me/preferences', { chat_display: value })
  const result = response as { success?: boolean; data?: { preferences?: { chat_display?: unknown } } } | null
  const stored = result?.data?.preferences?.chat_display
  const record = stored && typeof stored === 'object' ? stored as Record<string, unknown> : {}
  if (typeof record.friendly_tool_labels !== 'boolean' || typeof record.auto_collapse !== 'boolean' ||
      !TOOL_PROGRESS_MODES.includes(record.mode as ToolProgressMode)) throw new Error('Invalid chat display preferences')
  if (result?.success !== true || !stored || JSON.stringify(normalizeChatDisplay(stored)) !== JSON.stringify(value)) {
    throw new Error('Invalid chat display preferences response')
  }
  return normalizeChatDisplay(stored)
}
