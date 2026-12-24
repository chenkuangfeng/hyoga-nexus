/** Pure helpers for the global workspace file sidebar. */

export interface WorkspaceCrumb {
  name: string
  path: string
}

/** Split a workspace-relative path into navigable breadcrumbs below the root. */
export function workspaceBreadcrumbs(path: string): WorkspaceCrumb[] {
  const parts = path.split('/').filter(part => part && part !== '.')
  const crumbs: WorkspaceCrumb[] = []
  parts.forEach((name, index) => crumbs.push({ name, path: '/' + parts.slice(0, index + 1).join('/') }))
  return crumbs
}

/** Parent directory of `/a/b`, `/a` → `/`, and the root → null. */
export function workspaceParent(path: string): string | null {
  const parts = path.split('/').filter(part => part && part !== '.')
  if (parts.length === 0) return null
  return parts.length === 1 ? '/' : '/' + parts.slice(0, -1).join('/')
}

export function workspaceChild(directory: string, name: string): string {
  return (directory === '/' ? '' : directory.replace(/\/$/, '')) + '/' + name
}

const IMAGE_EXTENSIONS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif'])
const BINARY_EXTENSIONS = new Set([
  'pdf', 'zip', 'gz', 'tar', '7z', 'rar', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
  'mp3', 'wav', 'mp4', 'mov', 'avi', 'webm', 'woff', 'woff2', 'ttf', 'otf', 'exe', 'dll', 'so',
])

function extension(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot > 0 && dot < name.length - 1 ? name.slice(dot + 1).toLowerCase() : ''
}

export function workspaceImageType(name: string): string {
  const ext = extension(name)
  return IMAGE_EXTENSIONS.has(ext) ? `image/${ext === 'jpg' ? 'jpeg' : ext}` : ''
}

export function workspaceTextEditable(name: string): boolean {
  const ext = extension(name)
  return !IMAGE_EXTENSIONS.has(ext) && !BINARY_EXTENSIONS.has(ext)
}

const MAX_UPLOAD_FILENAME_BYTES = 240

/**
 * Clean a client-supplied filename for `/uploads/<name>` without losing its extension.
 * Strips path separators, control characters, colons, and leading/trailing dots/spaces.
 */
export function sanitizeUploadFilename(rawName: string, fallbackTimestamp = Date.now()): string {
  const base = (rawName || '').split(/[\\/]/).pop() || ''
  let cleaned = base
    // eslint-disable-next-line no-control-regex
    .replace(/[\x00-\x1f\x7f]/g, '')
    .replace(/[:*?"<>|]/g, '_')
    .trim()
    .replace(/^\.+/, '')
    .replace(/[. ]+$/, '')

  if (!cleaned || cleaned === '.' || cleaned === '..') {
    return `upload-${fallbackTimestamp}`
  }

  const encoder = new TextEncoder()
  if (encoder.encode(cleaned).length <= MAX_UPLOAD_FILENAME_BYTES) {
    return cleaned
  }

  const dot = cleaned.lastIndexOf('.')
  const hasExt = dot > 0 && dot < cleaned.length - 1
  const ext = hasExt ? cleaned.slice(dot) : ''
  const extBytes = encoder.encode(ext).length
  const maxStemBytes = MAX_UPLOAD_FILENAME_BYTES - (extBytes < 64 ? extBytes : 0)
  const effectiveExt = extBytes < 64 ? ext : ''
  let stem = effectiveExt ? cleaned.slice(0, dot) : cleaned

  while (stem.length > 1 && encoder.encode(stem).length > maxStemBytes) {
    stem = stem.slice(0, -1)
  }
  stem = stem.replace(/[. ]+$/, '')
  return (stem || `upload-${fallbackTimestamp}`) + effectiveExt
}
