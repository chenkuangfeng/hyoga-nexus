import type { AgentToolCatalog } from '@nexus-web/core/api/nexus-agents'

/** Shared user-facing tool text. Stable tool identifiers and model schemas remain unchanged. */
type Translate = (key: string) => string
type Exists = (key: string) => boolean

export function toolDisplayName(name: string, t: Translate, te: Exists): string {
  const key = `toolUi.tools.${name}.label`
  const legacy = `nexusAgent.tools.${name}.label`
  return te(key) ? t(key) : te(legacy) ? t(legacy) : name
}

export function toolDisplayDescription(tool: { name: string; description: string }, t: Translate, te: Exists): string {
  const key = `toolUi.tools.${tool.name}.desc`
  const legacy = `nexusAgent.tools.${tool.name}.desc`
  return te(key) ? t(key) : te(legacy) ? t(legacy) : tool.description
}

/** 用公开名称查找用途。未知入口和内部权限不展示推测的说明。 */
export function publicToolUse(name: string, t: Translate, te: Exists): string {
  const key = `publicTool.uses.${name}`
  return te(key) ? t(key) : ''
}

/** 公开入口按工具控制，内部能力只展示图片分析，不加入模型工具列表。 */
export function toolCards(catalog: AgentToolCatalog, t: Translate, te: Exists) {
  const cards = (catalog.public_tools ?? []).map(entry => ({
    key: entry.name, label: toolDisplayName(entry.name, t, te), usage: publicToolUse(entry.name, t, te),
    operations: [...new Set(Object.values(entry.actions))],
  }))
  for (const name of catalog.internal_operations ?? []) {
    if (name !== 'analyze_image') continue
    const tool = catalog.tools.find(item => item.name === name)
    if (!tool) continue
    cards.push({
      key: name, label: toolDisplayName(name, t, te), operations: [name],
      usage: publicToolUse(name, t, te) || toolDisplayDescription(tool, t, te),
    })
  }
  return cards
}

/** 仅对新版目录分组，保留调用方过滤后的顺序与旧目录布局。 */
export function toolCardGroups<T extends { key: string }>(catalog: AgentToolCatalog | null, items: T[]) {
  if (!catalog?.public_tools) return [{ key: '', items }]
  const base = new Set(catalog.public_tools.filter(entry => entry.tier === 'base').map(entry => entry.name))
  return [
    { key: 'base', items: items.filter(item => base.has(item.key)) },
    { key: 'extended', items: items.filter(item => !base.has(item.key)) },
  ].filter(group => group.items.length)
}
