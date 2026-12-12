<script setup lang="ts">
import ManualKnowledgeEditor from '@nexus-web/core/components/manual-knowledge-editor.vue'
import UploadConfirmHost from '@nexus-web/core/components/UploadConfirmHost.vue'
import UploadTasksPanel from '@nexus-web/core/components/upload-tasks/UploadTasksPanel.vue'
</script>

<template>
  <t-config-provider>
    <router-view />
    <ManualKnowledgeEditor />
    <UploadConfirmHost scope="enterprise" />
    <UploadTasksPanel scope="enterprise" />
  </t-config-provider>
</template>
<style>
html { color-scheme: light dark; }
body, html, #app {
  width: 100%; height: 100%; margin: 0; padding: 0;
  font-size: var(--app-text-base); font-family: var(--app-font-family);
  -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale;
  color: var(--td-text-color-primary); background: var(--td-bg-color-page);
}
* { box-sizing: border-box; }
</style>
