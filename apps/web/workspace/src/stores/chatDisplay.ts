/** 账号默认显示偏好与当前 SPA 的会话覆盖；不改变 Run 事件或授权。 */
import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import { normalizeChatDisplay, saveChatDisplay, type ToolProgressMode } from '@nexus-web/core/api/chat-display'
import type { ChatDisplayPreferences } from '@nexus-web/core/api/auth/index'

export const useChatDisplayStore = defineStore('chatDisplay', () => {
  const auth = useAuthStore()
  const overrides = ref<Record<string, ToolProgressMode>>({})
  const saving = ref(false)
  let generation = 0
  watch(() => auth.user?.id, () => { overrides.value = {}; saving.value = false; generation++ }, { flush: 'sync' })
  const preferences = computed(() => normalizeChatDisplay(auth.user?.preferences?.chat_display))

  /** 只有服务端保存成功且账号未变化才更新认证缓存。 */
  async function save(patch: Partial<ChatDisplayPreferences>): Promise<boolean> {
    if (!auth.user || saving.value) return false
    const owner = auth.user.id, version = generation
    saving.value = true
    try {
      const value = await saveChatDisplay({ ...preferences.value, ...patch })
      if (auth.user?.id !== owner || generation !== version) return false
      auth.setUser({ ...auth.user, preferences: { ...auth.user.preferences, chat_display: value } })
      return true
    } finally {
      if (generation === version) saving.value = false
    }
  }
  function mode(sessionId: string): ToolProgressMode { return overrides.value[sessionId] ?? preferences.value.mode }
  function setMode(sessionId: string, value: ToolProgressMode | 'default') {
    if (!sessionId) return
    if (value === 'default') delete overrides.value[sessionId]
    else overrides.value[sessionId] = value
  }
  return { preferences, overrides, saving, save, mode, setMode }
})
