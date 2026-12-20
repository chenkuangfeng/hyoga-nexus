import { defineStore } from 'pinia'

export const WORKSPACE_PANEL_DEFAULT_WIDTH = 340
export const WORKSPACE_PANEL_MIN_WIDTH = 280
export const WORKSPACE_PANEL_MAX_WIDTH = 480
export const WORKSPACE_PANEL_COLLAPSED_WIDTH = 48
export const WORKSPACE_PANEL_NARROW_BREAKPOINT = 1100

export function clampWorkspacePanelWidth(width: number): number {
  if (!Number.isFinite(width) || width <= 0) return WORKSPACE_PANEL_DEFAULT_WIDTH
  return Math.min(WORKSPACE_PANEL_MAX_WIDTH, Math.max(WORKSPACE_PANEL_MIN_WIDTH, Math.round(width)))
}

function savedCollapsed(): boolean {
  const stored = localStorage.getItem('workspace_panel_collapsed')
  if (stored === 'true' || stored === 'false') return stored === 'true'
  return window.innerWidth < WORKSPACE_PANEL_NARROW_BREAKPOINT
}

/** Global right sidebar shell state: collapsed flag, width and drag flag. */
export const useWorkspacePanelStore = defineStore('workspacePanel', {
  state: () => ({
    collapsed: savedCollapsed(),
    width: clampWorkspacePanelWidth(Number(localStorage.getItem('workspace_panel_width'))),
    resizing: false,
  }),

  getters: {
    displayWidth: (state) => state.collapsed ? WORKSPACE_PANEL_COLLAPSED_WIDTH : state.width,
  },

  actions: {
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
