import type { AgentStreamAnswer, AgentStreamEvent, AgentStreamToolCall } from './nexusAgentEvents'

type ProcessStep = Exclude<AgentStreamEvent, AgentStreamAnswer>

interface ReplySection {
  answer: AgentStreamAnswer
  steps: ProcessStep[]
  alerts: ProcessStep[]
}

export interface RunReplies {
  replies: ReplySection[]
  steps: ProcessStep[]
  alerts: ProcessStep[]
  draft: AgentStreamAnswer | undefined
}

export interface RunProcessOverview {
  steps: ProcessStep[]
  alerts: ProcessStep[]
  interimReplies: ReplySection[]
  finalReply: ReplySection | undefined
  reasoningRounds: number
  toolCalls: number
}

/** Keep interactive cards outside disclosures so Run execution can be resumed. */
function isInlineStep(event: ProcessStep): boolean {
  switch (event.type) {
    case 'tool_approval_required':
    case 'agent_prompt_required':
      return !event.resolved
    case 'memory_draft':
      return true
    default:
      return false
  }
}

/** Each durable reply owns only the steps that occurred since the previous
 * reply. A live draft stays visible but does not consume those steps yet.
 */
export function partitionRunReplies(events: readonly AgentStreamEvent[], settled: boolean): RunReplies {
  const replies: ReplySection[] = []
  let steps: ProcessStep[] = []
  let alerts: ProcessStep[] = []
  let draft: AgentStreamAnswer | undefined
  for (const event of events) {
    if (event.type === 'stop') continue
    if (event.type !== 'answer') {
      if (isInlineStep(event)) alerts.push(event)
      else steps.push(event)
      continue
    }
    if (!event.content.trim()) continue
    if (!event.sealed && !settled) {
      draft = event
      continue
    }
    replies.push({ answer: event, steps, alerts })
    steps = []
    alerts = []
    draft = undefined
  }
  return { replies, steps, alerts, draft }
}

/** True once the last durable reply is a finalized (non-interim) answer and no
 * live draft or un-filed steps remain. The live activity card can then hide
 * instead of flashing "waiting for model" before `run.completed` is observed.
 */
export function finalAnswerSealed(process: RunReplies): boolean {
  const last = process.replies[process.replies.length - 1]
  return !process.draft && process.steps.length === 0 && !!last && !last.answer.intermediate_answer
}

/** Hide the tail activity card while awaiting user interaction or once the final
 * answer has been sealed. While a live draft streams, the card stays visible
 * under the thinking heading with stale reasoning cleared.
 */
export function shouldHideLiveActivity(process: RunReplies): boolean {
  if (process.alerts.some(step => step.type === 'agent_prompt_required' || step.type === 'tool_approval_required')) {
    return true
  }
  return finalAnswerSealed(process)
}

/** Normalize an answer segment for BotMessage / AgentStreamDisplay rendering.
 *
 * AgentStreamDisplay folds `superseded` answers into progress steps in the
 * process tree. Clearing `superseded` keeps every segmented reply rendered
 * with the same chat markdown presentation as the final answer, while setting
 * `intermediate_answer` on non-final segments suppresses the action toolbar.
 */
export function presentReplyAnswer(answer: AgentStreamAnswer, isFinal: boolean): AgentStreamAnswer {
  return {
    ...answer,
    superseded: false,
    ...(isFinal ? {} : { intermediate_answer: true }),
  }
}

/** Aggregate one Run's steps, alerts and reply roles for the unified single-heading layout. */
export function collectRunProcess(sections: RunReplies): RunProcessOverview {
  const steps: ProcessStep[] = []
  const alerts: ProcessStep[] = []
  for (const section of sections.replies) {
    steps.push(...section.steps)
    alerts.push(...section.alerts)
  }
  steps.push(...sections.steps)
  alerts.push(...sections.alerts)

  const last = sections.replies[sections.replies.length - 1]
  const finalReply = last && !last.answer.intermediate_answer ? last : undefined
  const interimReplies = finalReply ? sections.replies.slice(0, -1) : sections.replies

  let reasoningRounds = 0
  let toolCalls = 0
  for (const step of steps) {
    if (step.type === 'thinking' && step.content.trim()) reasoningRounds += 1
    else if (step.type === 'tool_call' && step.tool_name !== 'thinking') toolCalls += 1
  }
  return { steps, alerts, interimReplies, finalReply, reasoningRounds, toolCalls }
}

/** Pick the most recent meaningful progress among in-flight invocations. */
export function runPreview(steps: readonly ProcessStep[], showTools: boolean) {
  const calls = showTools ? steps.filter((step): step is AgentStreamToolCall => step.type === 'tool_call') : []
  const tools = calls.filter(call => call.pending)
  const latest = tools.reduce<AgentStreamToolCall | undefined>((selected, tool) =>
    !selected || (tool.progressSequence ?? 0) >= (selected.progressSequence ?? 0) ? tool : selected, undefined)
  const frontier = [...steps].reverse().find(step => step.type === 'thinking' || step.type === 'tool_call')
  return {
    toolCount: tools.length,
    toolName: latest?.tool_name,
    toolNames: latest ? [latest.tool_name, ...tools.filter(tool => tool !== latest).map(tool => tool.tool_name)] : [],
    completed: calls.filter(call => call.success === true).reduce<AgentStreamToolCall | undefined>((selected, call) =>
      !selected || (call.completedSequence ?? 0) >= (selected.completedSequence ?? 0) ? call : selected, undefined),
    text: latest ? (latest.progressText ?? '') : frontier?.type === 'thinking' ? frontier.content : '',
  }
}

/** Parse ISO timestamps as UTC when the server omits an explicit timezone suffix (e.g. SQLite naive UTC). */
export function parseUtcTimestamp(value?: string | null): number {
  if (!value) return NaN
  const text = value.trim()
  if (!text) return NaN
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text)
  const normalized = !hasZone && /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}/.test(text)
    ? `${text.replace(' ', 'T')}Z`
    : text
  return Date.parse(normalized)
}

/** Format Run elapsed duration for the summary row (e.g. `12 秒` / `1 分 5 秒` or `12s` / `1m 5s`). */
export function formatRunDuration(ms: number, locale = 'zh-CN'): string {
  const totalSeconds = Math.max(1, Math.round(ms / 1000))
  const isZh = locale.toLowerCase().startsWith('zh')
  if (totalSeconds < 60) {
    return isZh ? `${totalSeconds} 秒` : `${totalSeconds}s`
  }
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  if (isZh) {
    return seconds > 0 ? `${minutes} 分 ${seconds} 秒` : `${minutes} 分`
  }
  return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`
}

/** Format live ticking elapsed seconds once it reaches 1 minute (always showing both minutes and seconds). */
export function formatLiveElapsed(seconds: number, locale = 'zh-CN'): string | null {
  const total = Math.max(0, Math.floor(seconds))
  if (total < 60) return null
  const minutes = Math.floor(total / 60)
  const remaining = total % 60
  return locale.toLowerCase().startsWith('zh')
    ? `${minutes} 分 ${remaining} 秒`
    : `${minutes}m ${remaining}s`
}
