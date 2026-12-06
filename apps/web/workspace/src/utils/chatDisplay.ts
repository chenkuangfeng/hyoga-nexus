/** 纯展示投影：仅渲染有模板的事件，不删改原始事件；同类调用聚合保留最新状态。 */
import type { ToolProgressMode } from '@nexus-web/core/api/chat-display'

export interface DisplayEvent {
  type: string
  content?: string
  tool_name?: string
  pending?: boolean
  success?: boolean
  display_count?: number
}
const visibleTypes = new Set(['answer', 'thinking', 'progress', 'tool_call', 'child_task',
  'plan_task_change', 'context_compacted', 'memory_draft', 'tool_approval_required',
  'agent_prompt_required', 'mcp_oauth_required'])
const importantTypes = new Set(['memory_draft', 'tool_approval_required', 'agent_prompt_required', 'mcp_oauth_required'])

/** 隐藏模式和自动折叠均不能吞掉错误、审批、提问及记忆审核。 */
export function isImportantDisplayEvent(event: DisplayEvent): boolean {
  return importantTypes.has(event.type) || event.type === 'tool_call' && event.success === false
}

/** 返回独立的渲染列表；聚合项使用最新调用内容，完整记录仍在原始流中。 */
export function projectDisplayEvents<T extends DisplayEvent>(events: readonly T[], mode: ToolProgressMode): T[] {
  const result: T[] = []
  for (const event of events) {
    if (!visibleTypes.has(event.type)) continue
    if (['answer', 'progress'].includes(event.type) && !event.content?.trim()) continue
    if (mode === 'off' && event.type !== 'answer' && !isImportantDisplayEvent(event) && event.type !== 'child_task') continue
    const previous = result[result.length - 1]
    // Failures and thinking-tool calls are independent steps, even when the name matches.
    if (mode === 'new' && event.type === 'tool_call' && event.tool_name && event.tool_name !== 'thinking' &&
        event.success !== false && previous?.type === 'tool_call' && previous.tool_name === event.tool_name && previous.success !== false) {
      result[result.length - 1] = { ...event, display_count: (previous.display_count ?? 1) + 1,
        pending: previous.pending === true || event.pending === true }
    } else result.push({ ...event })
  }
  return result
}
