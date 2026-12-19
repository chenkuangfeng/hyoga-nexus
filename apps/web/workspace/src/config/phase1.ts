/**
 * 已接入 Nexus API 的设置分区。集合外的入口展示规划提示。
 */
export const PHASE1_SETTINGS_SECTIONS: ReadonlySet<string> = new Set([
  'general',
  'mcp-endpoints',
  'models',
  'memory',
  'mymemory',
  'userprofile',
  'members', // 仅旧成员书签的迁移说明，不含成员治理实现。
  // 旧书签已实现迁移说明，不再加载部门管理实现。
  'org-structure',
  'vectorstore', // 旧设置书签的 Admin 迁移说明，知识库选择器仍使用真实目录。
  'storage',
  'parser', // 旧书签的独立 Admin 迁移说明。
])

export function isPhase1Section(key: string): boolean {
  return PHASE1_SETTINGS_SECTIONS.has(key)
}
