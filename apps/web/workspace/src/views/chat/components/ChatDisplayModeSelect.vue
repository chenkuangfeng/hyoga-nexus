<template>
  <div v-if="sessionId" class="chat-display-mode">
    <label :for="controlId">{{ t('chatDisplay.process') }}</label>
    <select :id="controlId" :value="store.overrides[sessionId] ?? 'default'" @change="change">
      <option value="default">{{ t('chatDisplay.followDefault') }} · {{ t(`chatDisplay.modes.${store.preferences.mode}`) }}</option>
      <option v-for="mode in TOOL_PROGRESS_MODES" :key="mode" :value="mode">{{ t(`chatDisplay.modes.${mode}`) }}</option>
    </select>
  </div>
</template>
<script setup lang="ts">
import { useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { TOOL_PROGRESS_MODES, type ToolProgressMode } from '@nexus-web/core/api/chat-display'
import { useChatDisplayStore } from '@/stores/chatDisplay'
const props = defineProps<{ sessionId: string }>()
const store = useChatDisplayStore(), { t } = useI18n(), controlId = useId()
function change(event: Event) {
  const element = event.target as HTMLSelectElement
  // Session id comes from the control's component props, never from the displayed tool.
  store.setMode(props.sessionId, element.value as ToolProgressMode | 'default')
}
</script>
<style scoped lang="less">
.chat-display-mode {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 8px;
  color: var(--td-text-color-secondary); font-size: var(--app-text-sm);
  select { max-width: 100%; min-height: 32px; padding: 4px 8px; border: 1px solid var(--td-component-stroke);
    border-radius: var(--td-radius-default); color: var(--td-text-color-secondary); background: var(--td-bg-color-container); }
  select:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: 2px; }
}
@media (max-width: 640px) { .chat-display-mode select { min-height: 44px; } }
</style>
