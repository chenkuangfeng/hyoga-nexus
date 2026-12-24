<script setup lang="ts">
import type { WorkspaceRef } from '@nexus-web/core/api/workspace-files'
import { useWorkspacePanelStore } from '@/stores/workspacePanel'

defineProps<{ history?: WorkspaceRef[] }>()
const store = useWorkspacePanelStore()
</script>

<template>
  <div v-if="(history ?? store.pending).length" class="ws-attachments">
    <t-tag v-for="(file, i) in history ?? store.pending" :key="file.artifact_id || file.path"
      :closable="!history" @close="store.pending.splice(i, 1)">
      <button type="button" :title="file.path || file.name" @click="store.locate(file)">
        <t-icon name="file" /> {{ file.name }}
      </button>
    </t-tag>
  </div>
</template>

<style scoped>
.ws-attachments { display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 0; }
button { border: 0; background: transparent; color: inherit; cursor: pointer; max-width: 200px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
</style>
