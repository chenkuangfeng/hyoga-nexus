<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { CompactionPhase } from '@/views/native/nativeRunState'

/** A transient Run phase, never an assistant message or an invented percentage. */
defineProps<{ active: boolean; phase?: CompactionPhase | null; elapsed?: number }>()
const { t } = useI18n()
</script>

<template>
  <div v-if="active" class="context-compaction-status" role="status" aria-atomic="true" data-testid="chat-compaction-status" :data-phase="phase ?? 'unknown'">
    <span class="context-compaction-status__spinner" aria-hidden="true"></span>
    <span>{{ t(phase === 'tool' ? 'nexusChat.compactingTools' : phase === 'model' ? 'nexusChat.compactingModel' : phase === 'history' ? 'nexusChat.compactingHistory' : 'nexusChat.compactingContext') }}</span>
    <span v-if="elapsed !== undefined && elapsed >= 2" class="context-compaction-status__elapsed" aria-hidden="true">
      {{ t('localBrowser.elapsedSeconds', { seconds: elapsed }) }}
    </span>
  </div>
</template>

<style scoped>
.context-compaction-status { display: flex; align-items: center; gap: 8px; min-height: 28px; padding: 4px; color: var(--td-text-color-secondary); font-size: var(--app-text-sm, 14px); overflow-wrap: anywhere; }
.context-compaction-status__spinner { flex: 0 0 12px; height: 12px; box-sizing: border-box; border: 1.5px solid var(--td-component-stroke); border-top-color: var(--td-text-color-secondary); border-radius: 50%; animation: context-compaction-spin 0.8s linear infinite; }
.context-compaction-status__elapsed { flex: none; font-variant-numeric: tabular-nums; }
@keyframes context-compaction-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .context-compaction-status__spinner { animation: none; } }
</style>
