import assert from 'node:assert/strict'
import test from 'node:test'
import {
  workspaceBreadcrumbs,
  workspaceChild,
  workspaceImageType,
  workspaceParent,
  workspaceTextEditable,
} from './workspacePath.ts'

test('breadcrumbs split a workspace path and keep navigable prefixes', () => {
  assert.deepEqual(workspaceBreadcrumbs('/'), [])
  assert.deepEqual(workspaceBreadcrumbs('/project/2026/plan.md'), [
    { name: 'project', path: '/project' },
    { name: '2026', path: '/project/2026' },
    { name: 'plan.md', path: '/project/2026/plan.md' },
  ])
})

test('parent and child paths stay workspace-relative', () => {
  assert.equal(workspaceParent('/'), null)
  assert.equal(workspaceParent('/project'), '/')
  assert.equal(workspaceParent('/project/2026'), '/project')
  assert.equal(workspaceChild('/', 'project'), '/project')
  assert.equal(workspaceChild('/project/', '2026'), '/project/2026')
})

test('image and text classification drives preview and edit choices', () => {
  assert.equal(workspaceImageType('photo.PNG'), 'image/png')
  assert.equal(workspaceImageType('photo.jpg'), 'image/jpeg')
  assert.equal(workspaceImageType('notes.md'), '')
  assert.equal(workspaceTextEditable('notes.md'), true)
  assert.equal(workspaceTextEditable('archive.zip'), false)
  assert.equal(workspaceTextEditable('photo.png'), false)
})
