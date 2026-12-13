/** Display metadata for background job kinds; API filters still use the raw `kind`. */
export const BACKGROUND_JOB_KINDS = [
  { kind: 'knowledge.index', key: 'knowledgeIndex' },
  { kind: 'knowledge.cleanup', key: 'knowledgeCleanup' },
  { kind: 'knowledge.enrich', key: 'knowledgeEnrich' },
  { kind: 'knowledge.wiki.synthesize', key: 'knowledgeWikiSynthesize' },
  { kind: 'knowledge.wiki.index', key: 'knowledgeWikiIndex' },
  { kind: 'knowledge.faq.index', key: 'knowledgeFaqIndex' },
  { kind: 'knowledge.graph.build', key: 'knowledgeGraphBuild' },
  { kind: 'knowledge.graph.cleanup', key: 'knowledgeGraphCleanup' },
  { kind: 'memory.capture', key: 'memoryCapture' },
  { kind: 'memory.consolidation', key: 'memoryConsolidation' },
  { kind: 'memory.embedding', key: 'memoryEmbedding' },
  { kind: 'memory.retention', key: 'memoryRetention' },
  { kind: 'governance.retention', key: 'governanceRetention' },
  { kind: 'skill.install', key: 'skillInstall' },
  { kind: 'skill.reap', key: 'skillReap' },
  { kind: 'session.deletion', key: 'sessionDeletion' },
  { kind: 'automation.schedule', key: 'automationSchedule' },
  { kind: 'delivery.automation', key: 'deliveryAutomation' },
  { kind: 'delivery.channel', key: 'deliveryChannel' },
  { kind: 'wecom.sync', key: 'wecomSync' },
  { kind: 'usage.record', key: 'usageRecord' },
  { kind: 'sandbox.reap', key: 'sandboxReap' },
] as const

const KEY_BY_KIND = new Map(BACKGROUND_JOB_KINDS.map(item => [item.kind, item.key]))

/** Return the i18n key suffix for a job kind, or `unknown` so new kinds remain visible. */
export function jobKindKey(kind: string): string {
  return KEY_BY_KIND.get(kind) ?? 'unknown'
}
