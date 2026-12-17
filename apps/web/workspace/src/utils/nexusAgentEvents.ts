/**
 * 把平台 Run 事件转换为 WeKnora 智能体时间线（AgentStreamDisplay）使用的事件流。
 *
 * AgentStreamDisplay 只认识 WeKnora 的 `agentEventStream` 事件格式（answer / tool_call / stop），
 * 本模块负责映射，使组件本身可以原样复用，不必为 Nexus 另写一套渲染。
 *
 * 映射规则：
 * - `message.delta`：同一轮（turn）的文本合并为一个 `answer` 事件；遇到工具事件、轮次变化或运行结束时该 answer 标记为 done。
 *   该事件可能只存在于实时通道（`ephemeral`），不一定写库。
 * - `message.completed`：该轮助手文本的持久事件；替换同一轮已流出的文本并标记 done，已完成 Run 的历史只靠它重建回答。工具轮的正文标记为阶段性回复。
 * - `reasoning.delta` / `reasoning.completed`：按轮次累计与定稿独立的思考块。
 * - `tool.started` / `tool.completed` / `tool.failed`：按 invocation_id 对应为一个 `tool_call`，pending / success 随之更新。
 * - `approval.requested` / `approval.resolved`：映射为 WeKnora 的 `tool_approval_required`，由 `ToolApprovalCard` 渲染。
 *   事件不携带工具参数（只对 Run 所有者通过审批接口开放），参数由调用方经 `approvalArgs` 传入。
 * - `input.requested` / `input.received`：映射为 `agent_prompt_required`（kind = ask_user），由 `AskUserCard` 渲染；
 *   候选项作为选项，并允许自由输入。
 * - `memory.draft_proposed`：模型在对话中提出的记忆草稿，映射为 `memory_draft`，由 `MemoryDraftCard` 渲染，
 *   所有者可在对话内发布或拒绝（openspec 2026-11-06-memory-evolution E1）。
 * - `memory.used` 不进入时间线，由 `usedMemoriesFromEvents` 汇总为 WeKnora 的“本次使用了 N 条记忆”行（B5）。
 * - 运行被取消时追加 `stop`，与 WeKnora 的用户停止事件一致。
 * - 运行失败或中断时，与 WeKnora 处理运行级 error 一致：把错误说明作为一段已完成的回答追加（需传入 `failureMessage`）。
 * - 其他事件（进度、模型调用等）不进入时间线。
 *
 * 纯函数，不依赖 Vue 或网络，便于单元测试。
 */
import { TERMINAL_RUN_STATUSES, type RunEvent } from '@nexus-web/core/api/native-run-types'

/** AgentStreamDisplay 消费的事件（只列出本模块会生成的字段）。 */
export interface AgentStreamAnswer {
  type: 'answer'
  id: string
  turn: number
  content: string
  done: boolean
  /** The authoritative message.completed snapshot was received. */
  sealed?: boolean
  intermediate_answer?: boolean
  superseded?: boolean
}

/** Model-provided reasoning is an independently replayable timeline item. */
export interface AgentStreamThinking {
  type: 'thinking'
  event_id: string
  content: string
  thinking: boolean
  done: boolean
  native_reasoning: true
  iteration: number
}

export interface AgentStreamToolCall {
  type: 'tool_call'
  tool_call_id: string
  tool_name: string
  pending: boolean
  /** Latest public progress for this invocation, shown while it runs. */
  progressText?: string
  progressSequence?: number
  completedSequence?: number
  success?: boolean
  tool_data: { summary?: string; error_code?: string }
}

export interface AgentStreamStop {
  type: 'stop'
}

/** WeKnora `tool_approval_required`; `pending_id` is the Nexus approval id. */
export interface AgentStreamApproval {
  type: 'tool_approval_required'
  pending_id: string
  mcp_tool_name: string
  service_name: string
  args_json: string
  resolved: boolean
  approved?: boolean
  canceled?: boolean
  /** Set when the approval may be remembered for the session: WeKnora's card then offers "allow in session". */
  grant_scope?: string
  /** Guard rules that asked for this approval (tool-call-hardening F), shown as the card description. */
  description?: string
}

/** WeKnora `agent_prompt_required` (ask_user); `pending_id` is the Nexus input request id. */
export interface AgentStreamPrompt {
  type: 'agent_prompt_required'
  kind: 'ask_user'
  pending_id: string
  request: { question: string; options?: string[]; allow_free_text: boolean }
  resolved: boolean
  answered?: boolean
  canceled?: boolean
}

/** A memory draft the model proposed in this Run; the owner reviews it in the conversation. */
export interface AgentStreamMemoryDraft {
  type: 'memory_draft'
  draft_id: string
  kind: string
  diff: string
  topic: string
  /** Entry the draft edits, or null for a new entry. */
  base_entry: { id: string; title: string; version: number } | null
  /** Titles of entries the draft may conflict with (review hint only). */
  conflicts: string[]
  /** Titles of entries that likely say the same thing (review hint only). */
  similar: string[]
}

export type AgentStreamEvent = AgentStreamAnswer | AgentStreamToolCall | AgentStreamStop | AgentStreamApproval
  | AgentStreamPrompt | AgentStreamMemoryDraft | AgentStreamThinking

/** One memory the turn used, in the shape of WeKnora's `used_memories` (content shows the entry title). */
export interface UsedMemoryRef {
  id: string
  kind: string
  content: string
}

/** Memories a Run injected or read (`memory.used`), de-duplicated by entry id in first-use order. */
export function usedMemoriesFromEvents(events: readonly RunEvent[]): UsedMemoryRef[] {
  const seen = new Map<string, UsedMemoryRef>()
  for (const event of events) {
    if (event.event_type !== 'memory.used' || !Array.isArray(event.payload.entries)) continue
    for (const entry of event.payload.entries) {
      if (!entry || typeof entry !== 'object') continue
      const { id, kind, title } = entry as Record<string, unknown>
      if (typeof id !== 'string' || seen.has(id)) continue
      seen.set(id, { id, kind: typeof kind === 'string' ? kind : 'memory', content: typeof title === 'string' ? title : '' })
    }
  }
  return [...seen.values()]
}

export interface AgentEventStreamOptions {
  /** Arguments of pending approvals by approval id, from `GET .../approvals`. */
  approvalArgs?: ReadonlyMap<string, Record<string, unknown>>
  /** Text shown as the answer of a failed or interrupted Run, from its error code (may be empty). */
  failureMessage?: (errorCode: string, details?: unknown) => string
  failureCode?: string | null
  failureDetails?: unknown
}

/** 运行结束时的状态；只有 cancelled 会追加 stop 事件。 */
export function toAgentEventStream(events: readonly RunEvent[], runStatus: string | null,
  options: AgentEventStreamOptions = {}): AgentStreamEvent[] {
  const stream: AgentStreamEvent[] = []
  const toolById = new Map<string, AgentStreamToolCall>()
  const approvalById = new Map<string, AgentStreamApproval>()
  const promptById = new Map<string, AgentStreamPrompt>()
  let openAnswer: AgentStreamAnswer | null = null
  const answerByTurn = new Map<number, AgentStreamAnswer>()
  const thinkingByTurn = new Map<number, AgentStreamThinking>()
  let lastAnswer: AgentStreamAnswer | undefined

  const closeAnswer = () => {
    if (openAnswer) openAnswer.done = true
    openAnswer = null
  }
  const payloadText = (payload: Record<string, unknown>): string => (
    typeof payload.text === 'string' ? payload.text
      : typeof payload.content === 'string' ? payload.content
        : typeof payload.delta === 'string' ? payload.delta : ''
  )

  for (const event of events) {
    const payload = event.payload
    switch (event.event_type) {
      case 'reasoning.delta':
      case 'reasoning.completed': {
        const text = payloadText(payload)
        if (!text) break
        const turn = typeof payload.turn === 'number' ? payload.turn : 0
        const done = event.event_type === 'reasoning.completed'
        const previous = thinkingByTurn.get(turn)
        if (previous) {
          // Ignore stale reasoning deltas replayed after the turn's reasoning completed.
          if (!done && previous.done) break
          previous.content = done ? text : previous.content + text
          previous.thinking = !done
          previous.done = done
        } else {
          const thought: AgentStreamThinking = {
            type: 'thinking', event_id: `reasoning-${event.run_id}-${turn}`,
            content: text, thinking: !done, done, native_reasoning: true, iteration: turn,
          }
          thinkingByTurn.set(turn, thought)
          stream.push(thought)
        }
        break
      }
      case 'message.delta': {
        const text = payloadText(payload)
        if (!text) break
        const turn = typeof payload.turn === 'number' ? payload.turn : 0
        // Ignore stale deltas replayed for a turn whose answer was already sealed or closed.
        const existing = answerByTurn.get(turn)
        if (existing && (existing.sealed || existing.done)) break
        if (openAnswer && openAnswer.turn === turn) {
          openAnswer.content += text
        } else {
          closeAnswer()
          openAnswer = { type: 'answer', id: `answer-${event.run_id}-${turn}`, turn, content: text, done: false }
          lastAnswer = openAnswer
          answerByTurn.set(turn, openAnswer)
          stream.push(openAnswer)
        }
        break
      }
      case 'message.completed': {
        // The stored whole text of the turn. Streamed deltas of the same turn (live, or kept in the log by the
        // database channel) are replaced by it; a finished Run rebuilt from stored events has only this one.
        const text = payloadText(payload)
        const turn = typeof payload.turn === 'number' ? payload.turn : 0
        if (!text) break
        const existing = answerByTurn.get(turn)
        if (existing) {
          existing.content = text
          existing.done = true
          existing.sealed = true
          if (payload.interim === true) {
            existing.intermediate_answer = true
            existing.superseded = true
          } else if (payload.interim === false) {
            delete existing.intermediate_answer
            delete existing.superseded
          }
          if (openAnswer === existing) openAnswer = null
          // A provider can interleave reasoning with public text. Archive at the
          // authoritative completion boundary, while keeping the draft's key.
          const draftIndex = stream.indexOf(existing)
          if (draftIndex >= 0 && draftIndex !== stream.length - 1) {
            stream.splice(draftIndex, 1)
            stream.push(existing)
          }
        } else {
          closeAnswer()
          const answer: AgentStreamAnswer = { type: 'answer', id: `answer-${event.run_id}-${turn}`, turn, content: text, done: true, sealed: true }
          if (payload.interim === true) {
            answer.intermediate_answer = true
            answer.superseded = true
          }
          lastAnswer = answer
          answerByTurn.set(turn, answer)
          stream.push(answer)
        }
        break
      }
      case 'tool.started': {
        closeAnswer()
        const id = typeof payload.invocation_id === 'string' ? payload.invocation_id : ''
        if (!id || toolById.has(id)) break
        const call: AgentStreamToolCall = {
          type: 'tool_call',
          tool_call_id: id,
          tool_name: typeof payload.name === 'string' ? payload.name : 'tool',
          pending: true,
          tool_data: {},
        }
        // Historical runs lacked the interim flag. A subsequent tool marks the
        // latest assistant text as narration for that tool round.
        if (lastAnswer) {
          lastAnswer.intermediate_answer = true
          lastAnswer.superseded = true
        }
        toolById.set(id, call)
        stream.push(call)
        break
      }
      case 'tool.progress': {
        const call = toolById.get(typeof payload.invocation_id === 'string' ? payload.invocation_id : '')
        if (call?.pending && typeof payload.text === 'string' && payload.text.trim()) {
          call.progressText = payload.text
          call.progressSequence = event.sequence
        }
        break
      }
      case 'tool.completed':
      case 'tool.failed': {
        closeAnswer()
        const id = typeof payload.invocation_id === 'string' ? payload.invocation_id : ''
        const call = toolById.get(id)
        if (!call) break
        call.pending = false
        delete call.progressText
        delete call.progressSequence
        call.success = event.event_type === 'tool.completed'
        call.completedSequence = event.sequence
        call.tool_data = {
          summary: typeof payload.summary === 'string' ? payload.summary : undefined,
          error_code: typeof payload.error_code === 'string' ? payload.error_code : undefined,
        }
        break
      }
      case 'approval.requested': {
        closeAnswer()
        const id = typeof payload.approval_id === 'string' ? payload.approval_id : ''
        if (!id || approvalById.has(id)) break
        const args = options.approvalArgs?.get(id)
        const card: AgentStreamApproval = {
          type: 'tool_approval_required',
          pending_id: id,
          mcp_tool_name: typeof payload.tool_name === 'string' ? payload.tool_name : 'tool',
          service_name: '',
          args_json: args ? JSON.stringify(args, null, 2) : '',
          resolved: false,
        }
        if (payload.rememberable === true) card.grant_scope = card.mcp_tool_name
        if (Array.isArray(payload.guard_rules) && payload.guard_rules.length) {
          card.description = payload.guard_rules
            .map(rule => (rule && typeof rule === 'object' ? String((rule as Record<string, unknown>).description ?? '') : ''))
            .filter(Boolean).map(text => `- ${text}`).join('\n')
        }
        approvalById.set(id, card)
        stream.push(card)
        break
      }
      case 'approval.resolved': {
        const card = approvalById.get(typeof payload.approval_id === 'string' ? payload.approval_id : '')
        if (!card) break
        card.resolved = true
        card.approved = payload.approved === true
        break
      }
      case 'input.requested': {
        closeAnswer()
        const id = typeof payload.input_request_id === 'string' ? payload.input_request_id : ''
        if (!id || promptById.has(id)) break
        const candidates = Array.isArray(payload.candidates)
          ? payload.candidates.filter((item): item is string => typeof item === 'string') : []
        const card: AgentStreamPrompt = {
          type: 'agent_prompt_required',
          kind: 'ask_user',
          pending_id: id,
          request: {
            question: typeof payload.question === 'string' ? payload.question : '',
            ...(candidates.length ? { options: candidates } : {}),
            allow_free_text: true,
          },
          resolved: false,
        }
        promptById.set(id, card)
        stream.push(card)
        break
      }
      case 'memory.draft_proposed': {
        closeAnswer()
        const id = typeof payload.draft_id === 'string' ? payload.draft_id : ''
        if (!id) break
        const base = payload.base_entry
        const baseEntry = base && typeof base === 'object' && typeof (base as Record<string, unknown>).id === 'string'
          ? {
              id: (base as Record<string, unknown>).id as string,
              title: String((base as Record<string, unknown>).title ?? ''),
              version: Number((base as Record<string, unknown>).version ?? 0),
            }
          : null
        const annotations = payload.annotations && typeof payload.annotations === 'object'
          ? payload.annotations as Record<string, unknown> : {}
        const titles = (hints: unknown): string[] => (Array.isArray(hints)
          ? hints.map(hint => (hint && typeof hint === 'object' ? String((hint as Record<string, unknown>).title ?? '') : ''))
            .filter(Boolean)
          : [])
        stream.push({
          type: 'memory_draft',
          draft_id: id,
          kind: typeof payload.kind === 'string' ? payload.kind : 'memory',
          diff: typeof payload.diff === 'string' ? payload.diff : '',
          topic: typeof payload.topic === 'string' ? payload.topic : '',
          base_entry: baseEntry,
          conflicts: titles(annotations.conflict),
          similar: titles(annotations.similar),
        })
        break
      }
      case 'input.received': {
        const card = promptById.get(typeof payload.input_request_id === 'string' ? payload.input_request_id : '')
        if (!card) break
        card.resolved = true
        card.answered = true
        break
      }
      default:
        break
    }
  }

  // A Run that ended while a card was still open closes it, so history never shows an answerable card.
  if (runStatus !== null && TERMINAL_RUN_STATUSES.has(runStatus)) {
    for (const card of [...approvalById.values(), ...promptById.values()]) {
      if (!card.resolved) { card.resolved = true; card.canceled = true }
    }
  }

  // 运行未结束时最后一段文本仍在流式输出，不能标记为 done。
  if (runStatus !== null && TERMINAL_RUN_STATUSES.has(runStatus)) closeAnswer()
  if (runStatus === 'cancelled') stream.push({ type: 'stop' })
  if ((runStatus === 'failed' || runStatus === 'interrupted') && options.failureMessage) {
    const terminal = [...events].reverse().find(e => e.event_type === `run.${runStatus}`)
    const code = typeof terminal?.payload.error_code === 'string' ? terminal.payload.error_code : options.failureCode ?? (runStatus === 'interrupted' ? 'interrupted' : '')
    const runId = terminal?.run_id ?? events[events.length - 1]?.run_id ?? 'run'
    stream.push({ type: 'answer', id: `answer-${runId}-failure`, turn: -1, content: options.failureMessage(code, terminal?.payload.error_details ?? options.failureDetails), done: true, sealed: true })
  }
  return stream
}
