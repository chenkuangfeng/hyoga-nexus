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
