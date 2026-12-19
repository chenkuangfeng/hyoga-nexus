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
