import assert from 'node:assert/strict'
import test from 'node:test'
import type { WorkspaceEntry, WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { extractClipboardFiles, uploadLocalFilesToChat, type ChatUploadStoreLike } from './chatFileUpload.ts'
import { sanitizeUploadFilename } from './workspacePath.ts'

function makeStore(initialPending: WorkspaceRef[] = []): ChatUploadStoreLike & {
  pending: WorkspaceRef[]
  uploading: Array<{ id: string; name: string }>
} {
  return {
    chat: true,
    changed: 0,
    pending: [...initialPending],
    uploading: [],
    startUpload(id: string, name: string) {
      if (!this.chat || this.pending.length + this.uploading.length >= 12) return false
      this.uploading = [...this.uploading, { id, name }]
      return true
    },
    finishUpload(id: string) {
      this.uploading = this.uploading.filter(item => item.id !== id)
    },
    attach(file: WorkspaceRef) {
      const key = file.artifact_id || file.path
      if (!this.pending.some(x => (x.artifact_id || x.path) === key) && this.pending.length + this.uploading.length >= 12) {
        return
      }
      this.pending = [...this.pending.filter(x => (x.artifact_id || x.path) !== key), file]
    },
  }
}

function fakeFile(name: string, content = 'hello'): File {
  return new File([content], name, { type: 'text/plain' })
}

function fakeEntry(path: string, name: string, revision = '1:5'): WorkspaceEntry {
  return {
    name,
    path,
    kind: 'file',
    directory: false,
    size: 5,
    modified_at: '2026-12-24T12:00:00Z',
    revision,
    readonly: false,
    readonly_reason: null,
  }
}

test('sanitizeUploadFilename cleans unsafe characters and caps long names while keeping extension', () => {
  assert.equal(sanitizeUploadFilename('../../secret/report:2026?.pdf'), 'report_2026_.pdf')
  assert.equal(sanitizeUploadFilename('  ...  ', 1700000000), 'upload-1700000000')
  assert.equal(sanitizeUploadFilename('bad\x00name.txt'), 'badname.txt')
  const longName = `${'a'.repeat(300)}.pdf`
  const cleaned = sanitizeUploadFilename(longName)
  assert.ok(cleaned.endsWith('.pdf'))
  assert.ok(new TextEncoder().encode(cleaned).length <= 240)
})

test('extractClipboardFiles ignores pure-text pastes and collects pasted files', () => {
  assert.deepEqual(extractClipboardFiles(null), [])
  const textOnly = { files: [], items: [{ kind: 'string', getAsFile: () => null }] } as unknown as DataTransfer
  assert.deepEqual(extractClipboardFiles(textOnly), [])

  const shot = fakeFile('screenshot.png')
  const withFile = { files: [shot], items: [] } as unknown as DataTransfer
  assert.deepEqual(extractClipboardFiles(withFile), [shot])
})

test('uploadLocalFilesToChat uploads to /uploads with autoRename, attaches chips, and refreshes sidebar', async () => {
  const store = makeStore()
  const calls: Array<{ path: string; autoRename: boolean }> = []
  let sawUploading = false

  const result = await uploadLocalFilesToChat(
    [fakeFile('report.pdf'), fakeFile('report.pdf')],
    {
      store,
      getScopeKey: () => 't1:u1:s1',
      uploadFile: async (_file, path, options) => {
        if (store.uploading.length > 0) sawUploading = true
        calls.push({ path, autoRename: options.autoRename })
        if (calls.length === 1) return fakeEntry('/uploads/report.pdf', 'report.pdf', '1:5')
        return fakeEntry('/uploads/report (1).pdf', 'report (1).pdf', '2:5')
      },
      onLimitReached: () => { assert.fail('should not hit limit') },
      onFileError: () => { assert.fail('should not fail') },
    },
  )

  assert.equal(sawUploading, true)
  assert.equal(store.uploading.length, 0)
  assert.equal(result.uploaded.length, 2)
  assert.equal(result.failed, 0)
  assert.equal(result.skipped, 0)
  assert.deepEqual(calls, [
    { path: '/uploads/report.pdf', autoRename: true },
    { path: '/uploads/report.pdf', autoRename: true },
  ])
  assert.deepEqual(store.pending.map(item => item.path), ['/uploads/report.pdf', '/uploads/report (1).pdf'])
  assert.equal(store.changed, 1)
})

test('uploadLocalFilesToChat enforces 12-item cap and isolates single-file failures', async () => {
  const existing = Array.from({ length: 10 }, (_, i) => ({
    name: `f${i}.txt`,
    path: `/uploads/f${i}.txt`,
    revision: `${i}:1`,
  }))
  const store = makeStore(existing)
  let limitNotified = 0
  const errors: string[] = []

  const result = await uploadLocalFilesToChat(
    [fakeFile('ok.txt'), fakeFile('too-big.bin'), fakeFile('overflow.txt')],
    {
      store,
      getScopeKey: () => 't1:u1:s1',
      uploadFile: async (file, path) => {
        if (file.name === 'too-big.bin') throw { error: { code: 'workspace_write_too_large' } }
        return fakeEntry(path, file.name)
      },
      onLimitReached: () => { limitNotified += 1 },
      onFileError: (name) => { errors.push(name) },
    },
  )

  assert.equal(limitNotified, 1)
  assert.equal(result.skipped, 1)
  assert.equal(result.uploaded.length, 1)
  assert.equal(result.failed, 1)
  assert.deepEqual(errors, ['too-big.bin'])
  assert.equal(store.uploading.length, 0)
  assert.equal(store.pending.length, 11)
  assert.equal(store.pending[10].path, '/uploads/ok.txt')
  assert.equal(store.changed, 1)
})

test('uploadLocalFilesToChat drops late results when chat scope changes mid-upload', async () => {
  const store = makeStore()
  let scope = 't1:u1:s1'
  let errorCalled = false

  await uploadLocalFilesToChat([fakeFile('late.txt')], {
    store,
    getScopeKey: () => scope,
    uploadFile: async (_file, path) => {
      scope = 't1:u1:s2'
      return fakeEntry(path, 'late.txt')
    },
    onLimitReached: () => {},
    onFileError: () => { errorCalled = true },
  })

  assert.equal(errorCalled, false)
  assert.equal(store.uploading.length, 0)
  assert.equal(store.pending.length, 0)
  assert.equal(store.changed, 0)
})
