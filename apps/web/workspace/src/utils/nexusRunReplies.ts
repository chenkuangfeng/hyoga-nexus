import type { AgentStreamAnswer, AgentStreamEvent, AgentStreamToolCall } from './nexusAgentEvents'

type ProcessStep = Exclude<AgentStreamEvent, AgentStreamAnswer>

interface ReplySection {
  answer: AgentStreamAnswer
  steps: ProcessStep[]
  alerts: ProcessStep[]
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
export function partitionRunReplies(events: readonly AgentStreamEvent[], settled: boolean) {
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

/** Pick the most recent meaningful progress among in-flight invocations. */
export function runPreview(steps: readonly ProcessStep[], showTools: boolean) {
  const tools = showTools
    ? steps.filter((step): step is AgentStreamToolCall => step.type === 'tool_call' && step.pending)
    : []
  const latest = tools.reduce<AgentStreamToolCall | undefined>((selected, tool) =>
    !selected || (tool.progressSequence ?? 0) >= (selected.progressSequence ?? 0) ? tool : selected, undefined)
  const frontier = [...steps].reverse().find(step => step.type === 'thinking' || step.type === 'tool_call')
  return {
    toolCount: tools.length,
    toolName: latest?.tool_name,
    text: latest ? (latest.progressText ?? '') : frontier?.type === 'thinking' ? frontier.content : '',
  }
}
