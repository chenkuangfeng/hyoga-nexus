import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import { computed, ref } from 'vue'

const source = readFileSync(new URL('./NexusArtifactPanel.vue', import.meta.url), 'utf8')
function setup() {
  const pending = [], watchers = [], unmount = []
  const script = source.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '')
  const code = ts.transpile(script + '\n;({scope,page,allItems,total,allLoading,allError,loadAll,visibleItems})')
  const state = vm.runInNewContext(code, {
    computed, ref, defineProps: () => ({ items: [{ id: 'session' }], loading: false, error: false }),
    defineEmits: () => () => {}, useI18n: () => ({ t: x => x }),
    watch: (_sources, cb) => watchers.push(cb), onBeforeUnmount: cb => unmount.push(cb),
    listArtifactLibrary: params => new Promise((resolve, reject) => pending.push({ params, resolve, reject })),
  })
  return { state, pending, watchers, unmount }
}
test('default session scope and paginated all scope use separate data', async () => {
  const { state, pending } = setup()
  assert.equal(state.scope.value, 'session')
  assert.equal(state.visibleItems.value[0].id, 'session')
  state.scope.value = 'all'; state.page.value = 2
  const load = state.loadAll()
  assert.equal(pending[0].params.page, 2)
  assert.equal(pending[0].params.pageSize, 30)
  pending[0].resolve({ data: [{ id: 'all' }], total: 60 }); await load
  assert.equal(state.visibleItems.value[0].id, 'all')
  assert.equal(state.total.value, 60)
})
test('new queries and unmount invalidate late responses; failure permits retry', async () => {
  const { state, pending, unmount } = setup()
  const first = state.loadAll(), second = state.loadAll()
  pending[1].reject(new Error('failed')); await second
  pending[0].resolve({ data: [{ id: 'stale' }], total: 1 }); await first
  assert.equal(state.allItems.value.length, 0)
  assert.equal(state.allError.value, true)
  const retry = state.loadAll()
  assert.equal(state.allError.value, false)
  unmount[0]()
  pending[2].resolve({ data: [{ id: 'unmounted' }], total: 1 }); await retry
  assert.equal(state.allItems.value.length, 0)
})
