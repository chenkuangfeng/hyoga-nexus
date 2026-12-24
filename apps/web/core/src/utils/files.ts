/**
 * Format a byte count as a human-readable string (B / KB / MB).
 * Returns '' for null/undefined/non-positive values so callers can use it as a v-if guard.
 */
export function formatFileSize(bytes?: number | string | null): string {
  if (bytes == null || bytes === '') return '';
  const n = typeof bytes === 'string' ? parseInt(bytes, 10) : bytes;
  if (Number.isNaN(n) || n <= 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Map a knowledge item or filename to a TDesign icon name.
 * Accepts either a string (filename) or a knowledge-like object with `type`/`file_type`/`file_name`.
 */
export function getFileIcon(input: string | { type?: string; file_type?: string; file_name?: string }): string {
  let type: string | undefined;
  let ext: string | undefined;
  if (typeof input === 'string') {
    ext = input.split('.').pop()?.toLowerCase();
  } else {
    type = input.type;
    if (type === 'manual') return 'edit';
    if (type === 'url') return 'link';
    ext = (input.file_type || input.file_name?.split('.').pop() || '').toLowerCase();
  }
  if (!ext) return 'file';
  if (['pdf'].includes(ext)) return 'file-pdf';
  if (['doc', 'docx'].includes(ext)) return 'file-word';
  if (['xls', 'xlsx', 'csv'].includes(ext)) return 'file-excel';
  if (['ppt', 'pptx'].includes(ext)) return 'file-powerpoint';
  if (['md', 'markdown'].includes(ext)) return 'file-markdown';
  if (['txt', 'log'].includes(ext)) return 'file-txt';
  if (['zip', 'gz', 'tar', 'rar', '7z', 'bz2', 'xz'].includes(ext)) return 'file-zip';
  if (['json', 'yaml', 'yml', 'xml', 'toml', 'ini', 'css', 'scss', 'less', 'vue', 'svelte', 'py', 'pyc', 'pyo', 'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'go', 'rs', 'java', 'c', 'cc', 'cpp', 'h', 'hpp', 'sh', 'bash', 'rb', 'php', 'sql', 'html', 'htm'].includes(ext)) return 'code';
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg'].includes(ext)) return 'image';
  if (['mp3', 'wav', 'm4a', 'flac', 'ogg', 'aac'].includes(ext)) return 'sound';
  if (['mp4', 'mov', 'webm', 'mkv', 'avi'].includes(ext)) return 'video';
  return 'file';
}

/** Strip a leading dot and lowercase. Prefers an explicit type over the filename suffix. */
export function resolveFilePreviewExt(fileName?: string, fileType?: string): string {
  const normalizedType = String(fileType || '')
    .trim()
    .replace(/^\./, '')
    .toLowerCase()
  if (normalizedType) return normalizedType
  const name = String(fileName || '')
  const dot = name.lastIndexOf('.')
  if (dot < 0 || dot === name.length - 1) return ''
  return name.slice(dot + 1).toLowerCase()
}
