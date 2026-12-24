import type { WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import type { ArtifactLibraryItem } from '@nexus-web/core/api/artifacts'
import { defineStore } from 'pinia'

export const WORKSPACE_PANEL_DEFAULT_WIDTH = 340
export const WORKSPACE_PANEL_MIN_WIDTH = 280
export const WORKSPACE_PANEL_MAX_WIDTH = 480
export const WORKSPACE_PANEL_COLLAPSED_WIDTH = 48
export const WORKSPACE_PANEL_NARROW_BREAKPOINT = 1100
export const WORKSPACE_MAX_ATTACHMENTS = 12

export type WorkspaceSidebarTab = 'files' | 'recent' | 'favorites' | 'artifacts' | 'skills'

export interface WorkspaceUploadingItem {
  id: string
  name: string
}

export function clampWorkspacePanelWidth(width: number): number {
  if (!Number.isFinite(width) || width <= 0) return WORKSPACE_PANEL_DEFAULT_WIDTH
  return Math.min(WORKSPACE_PANEL_MAX_WIDTH, Math.max(WORKSPACE_PANEL_MIN_WIDTH, Math.round(width)))
}

function savedCollapsed(): boolean {
  const stored = localStorage.getItem('workspace_panel_collapsed')
  if (stored === 'true' || stored === 'false') return stored === 'true'
  return window.innerWidth < WORKSPACE_PANEL_NARROW_BREAKPOINT
}

/** Global right sidebar shell state: collapsed flag, width, active chat context and cross-panel actions. */
export const useWorkspacePanelStore = defineStore('workspacePanel', {
  state: () => ({
    collapsed: savedCollapsed(),
    width: clampWorkspacePanelWidth(Number(localStorage.getItem('workspace_panel_width'))),
    resizing: false,
    sessionId: '',
    agentId: '',
    chat: false,
    pending: [] as WorkspaceRef[],
    uploading: [] as WorkspaceUploadingItem[],
    history: [] as WorkspaceRef[],
    artifacts: [] as ArtifactLibraryItem[],
    busy: false,
    failed: false,
    retry: 0,
    changed: 0,
    navigation: null as null | {
      view: 'current' | 'files' | 'artifacts' | 'skills'
      target?: WorkspaceRef
      skillName?: string
      draft?: boolean
    },
    dragged: null as WorkspaceRef | null,
    editing: false,
    editRequest: 0,
    prefillText: '',
  }),

  getters: {
    displayWidth: (state) => state.collapsed ? WORKSPACE_PANEL_COLLAPSED_WIDTH : state.width,
    isUploading: (state) => state.uploading.length > 0,
    totalAttachmentCount: (state) => state.pending.length + state.uploading.length,
    remainingAttachmentSlots: (state) =>
      Math.max(0, WORKSPACE_MAX_ATTACHMENTS - state.pending.length - state.uploading.length),
  },

  actions: {
    /** 会话和身份变更时同步作废引用与预览，保留用户布局。 */
    resetChat() {
      this.sessionId = ''
      this.agentId = ''
      this.chat = false
      this.pending = []
      this.uploading = []
      this.history = []
      this.artifacts = []
      this.dragged = null
      this.navigation = null
      this.busy = this.failed = false
    },
    startUpload(id: string, name: string): boolean {
      if (!this.chat || this.pending.length + this.uploading.length >= WORKSPACE_MAX_ATTACHMENTS) return false
      this.uploading = [...this.uploading, { id, name }]
      return true
    },
    finishUpload(id: string) {
      if (!this.uploading.some(item => item.id === id)) return
      this.uploading = this.uploading.filter(item => item.id !== id)
    },
    attach(file: WorkspaceRef) {
      if (!this.chat) return
      const key = file.artifact_id || file.path
      const existing = this.pending.some(x => (x.artifact_id || x.path) === key)
      if (!existing && this.pending.length + this.uploading.length >= WORKSPACE_MAX_ATTACHMENTS) return
      this.pending = [...this.pending.filter(x => (x.artifact_id || x.path) !== key), file]
      if (window.innerWidth < WORKSPACE_PANEL_NARROW_BREAKPOINT) this.collapse()
    },
    requestPrefill(text = '') {
      if (!this.chat) return
      this.prefillText = text
      this.editRequest++
      if (window.innerWidth < WORKSPACE_PANEL_NARROW_BREAKPOINT) this.collapse()
    },
    locate(target?: WorkspaceRef) {
      this.expand()
      this.navigation = { view: target?.path ? 'files' : 'current', target }
    },
    locateSkill(skillName: string, draft = false) {
      this.expand()
      this.navigation = { view: 'skills', skillName, draft }
    },
    toggle() {
      this.collapsed = !this.collapsed
      localStorage.setItem('workspace_panel_collapsed', String(this.collapsed))
    },
    collapse() {
      this.collapsed = true
      localStorage.setItem('workspace_panel_collapsed', 'true')
    },
    expand() {
      this.collapsed = false
      localStorage.setItem('workspace_panel_collapsed', 'false')
    },
    resize(width: number) {
      if (!Number.isFinite(width)) return
      if (width < WORKSPACE_PANEL_MIN_WIDTH * 0.7) {
        this.collapse()
        return
      }
      this.width = clampWorkspacePanelWidth(width)
      localStorage.setItem('workspace_panel_width', String(this.width))
      this.expand()
    },
  },
})
