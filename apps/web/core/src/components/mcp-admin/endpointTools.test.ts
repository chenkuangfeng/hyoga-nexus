import assert from 'node:assert/strict'
import test from 'node:test'
import { endpointCards, toggleEndpointTool } from './endpointTools'

test('新端点只提交六个统一名称，网页读取与搜索独立', () => {
  const cards = endpointCards([])
  const all = cards.reduce<string[]>((tools, card) => toggleEndpointTool(tools, [], card.name, true), [])
  assert.deepEqual(all, ['knowledge', 'web_search', 'web_fetch', 'skill', 'memory', 'history'])
  assert.ok(endpointCards(all).every(card => card.enabled && !card.partial))
  assert.deepEqual(toggleEndpointTool(all, all, 'web_search', false), all.filter(name => name !== 'web_search'))
})

test('旧端点保留具体授权并按工具计数，修改其他卡片不补齐权限', () => {
  const original = ['read_document', 'find_chunks', 'web_fetch']
  const cards = endpointCards(original)
  assert.equal(cards.filter(card => card.enabled).length, 2)
  assert.equal(cards[0].partial, true)
  const added = toggleEndpointTool(original, original, 'history', true)
  assert.deepEqual(added, [...original, 'search_conversations', 'read_conversation'])
  assert.deepEqual(toggleEndpointTool(added, original, 'knowledge', false), ['web_fetch', 'search_conversations', 'read_conversation'])
})
