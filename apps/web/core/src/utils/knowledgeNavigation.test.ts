import assert from 'node:assert/strict'
import test from 'node:test'
import { isKnowledgeBrowsingTransition, isKnowledgeContentPath } from './knowledgeNavigation.ts'

test('recognizes knowledge content paths in both application shells', () => {
  assert.equal(isKnowledgeContentPath('/knowledge/kb-1/content'), true)
  assert.equal(isKnowledgeContentPath('/platform/knowledge-bases/kb-1'), true)
  assert.equal(isKnowledgeContentPath('/platform/knowledge-bases'), false)
  assert.equal(isKnowledgeContentPath('/knowledge'), false)
})

test('same-page tab, wiki view, document and editor changes are browsing transitions', () => {
  const path = '/platform/knowledge-bases/kb-1'
  assert.equal(isKnowledgeBrowsingTransition(path, path, { tab: 'wiki', wiki_view: 'graph' }, { tab: 'documents' }), true)
  assert.equal(isKnowledgeBrowsingTransition(path, path, { knowledge_id: 'doc-1' }, { tab: 'wiki' }), true)
  assert.equal(isKnowledgeBrowsingTransition(path, path, { editor: '1' }, {}), true)
})

test('path changes and unrelated query changes still require normal authorization', () => {
  assert.equal(isKnowledgeBrowsingTransition('/platform/knowledge-bases/other', '/platform/knowledge-bases/kb-1',
    { tab: 'wiki' }, { tab: 'documents' }), false)
  assert.equal(isKnowledgeBrowsingTransition('/platform/knowledge-bases/kb-1', '/platform/knowledge-bases/kb-1',
    { tab: 'wiki', tenant: 'other' }, { tab: 'documents' }), false)
  assert.equal(isKnowledgeBrowsingTransition('/settings', '/settings', { tab: 'billing' }, { tab: 'profile' }), false)
  assert.equal(isKnowledgeBrowsingTransition('/knowledge/kb-1/content', '/knowledge/kb-1/content',
    { tab: 'wiki' }, { tab: 'wiki' }), false)
})
