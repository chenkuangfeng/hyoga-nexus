<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { useWorkspacePanelStore } from '@/stores/workspacePanel'

defineProps<{ history?: WorkspaceRef[] }>()
const { t } = useI18n()
const store = useWorkspacePanelStore()
</script>

<template>
  <div v-if="(history ?? store.pending).length || (!history && store.uploading.length)"
    class="ws-attachments" :class="{ 'ws-attachments--history': history !== undefined }">
    <t-tag v-for="(file, i) in history ?? store.pending" :key="file.artifact_id || file.path"
      :closable="!history" data-testid="ws-attachment-chip" @close="store.pending.splice(i, 1)">
      <button type="button" :title="file.path || file.name" @click="store.locate(file)">
        <t-icon name="file" /> {{ file.name }}
      </button>
    </t-tag>
    <t-tag v-for="item in (history ? [] : store.uploading)" :key="item.id"
      theme="default" variant="light-outline" class="ws-attachments__uploading"
      data-testid="ws-attachment-uploading"
      :title="t('workspacePanel.uploadingFile', { name: item.name })">
      <span class="ws-attachments__uploading-inner">
        <t-icon name="loading" class="ws-attachments__spinner" />
        <span class="ws-attachments__name">{{ item.name }}</span>
      </span>
    </t-tag>
  </div>
</template>

<style scoped>
.ws-attachments { display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 0; }
.ws-attachments--history { justify-content: flex-end; padding: 0 0 6px; }
button { border: 0; background: transparent; color: inherit; cursor: pointer; max-width: 200px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.ws-attachments__uploading-inner { display: inline-flex; align-items: center; gap: 4px; max-width: 200px; }
.ws-attachments__name { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.ws-attachments__spinner { flex-shrink: 0; animation: ws-attach-spin 0.9s linear infinite; }
@keyframes ws-attach-spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .ws-attachments__spinner { animation: none; } }
</style>
