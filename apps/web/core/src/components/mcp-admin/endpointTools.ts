import type { ENDPOINT_TOOLS } from '../../api/enterprise-connections'

/** 发布入口和旧客户端只读操作之间的映射。网页工具的协议没有变化。 */
const operations = {
  knowledge: ['search_knowledge', 'list_documents', 'read_document', 'find_chunks', 'document_outline', 'query_knowledge_graph'],
  web_search: ['web_search'],
  web_fetch: ['web_fetch'],
  skill: ['search_skills', 'load_skill', 'read_skill_file'],
  memory: ['search_memory', 'read_memory'],
  history: ['search_conversations', 'read_conversation'],
} satisfies Record<string, Array<typeof ENDPOINT_TOOLS[number]>>

export type EndpointTool = keyof typeof operations
const names = Object.keys(operations) as EndpointTool[]

/** 保留旧端点的具体授权，按入口统计并标记部分权限。 */
export function endpointCards(allowlist: readonly string[]) {
  return names.map(name => {
    const selected = operations[name].filter(op => allowlist.includes(op))
    const full = allowlist.includes(name) || selected.length === operations[name].length
    return { name, selected, enabled: full || selected.length > 0, partial: !full && selected.length > 0 }
  })
}

/** 根据打开时的白名单识别旧协议。仅变更当前工具，不改写其他授权。 */
export function toggleEndpointTool(allowlist: readonly string[], original: readonly string[], name: EndpointTool, enabled: boolean) {
  const legacy = endpointCards(original).some(card => card.selected.length && !original.includes(card.name))
  const members: readonly string[] = operations[name]
  const retained = allowlist.filter(value => value !== name && !members.includes(value))
  return enabled ? [...retained, ...(legacy ? members : [name])] : retained
}
