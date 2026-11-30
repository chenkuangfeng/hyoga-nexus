<script setup lang="ts">
/** 智能体旧入口保留为个人 IM 管理快捷入口，企业共享机器人统一在企业端维护。 */
import IMConnectionManager from './IMConnectionManager.vue'
defineProps<{ tenantId: string; agentId: string; ownership: 'personal' | 'enterprise'; personalOnly?: boolean }>()
</script>
<template>
  <div class="agent-im-connections">
    <IMConnectionManager :tenant-id="tenantId" :agent-id="agentId" scope="available" />
    <IMConnectionManager :tenant-id="tenantId" :agent-id="agentId" scope="personal" />
  </div>
</template>
<style scoped>
.agent-im-connections { display: grid; gap: 32px; }
</style>
