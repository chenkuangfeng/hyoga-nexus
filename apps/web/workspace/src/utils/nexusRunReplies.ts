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

/** Keep interactive cards outside disclosures so Run execution can be resumed. */
function isInlineStep(event: ProcessStep): boolean {
  switch (event.type) {
    case 'tool_approval_required':
    case 'agent_prompt_required':
      return !event.resolved
    case 'tool_call':
      return event.success === false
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

/** Hide the tail activity card while awaiting user interaction, while the model
 * is actively streaming reply text (unless a tool call is still running), or
 * once the final answer has been sealed.
 */
export function shouldHideLiveActivity(process: RunReplies): boolean {
  if (process.alerts.some(step => step.type === 'agent_prompt_required' || step.type === 'tool_approval_required')) {
    return true
  }
  if (finalAnswerSealed(process)) return true
  const hasPendingTool = process.steps.some(step => step.type === 'tool_call' && step.pending)
  return Boolean(process.draft) && !hasPendingTool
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
