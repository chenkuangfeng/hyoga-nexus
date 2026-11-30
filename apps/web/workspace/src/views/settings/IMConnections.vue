<script setup lang="ts">
/** 企业共享机器人与本人连接并列；配置共用 WeKnora 卡片和四步抽屉。 */
import { computed } from 'vue'
import { useAuthStore } from '@nexus-web/core/stores/auth'
import IMConnectionManager from '@nexus-web/core/components/IMConnectionManager.vue'
const auth = useAuthStore()
const tenantId = computed(() => String(auth.effectiveTenantId || ''))
</script>
<template>
  <section v-if="tenantId" class="my-im">
    <IMConnectionManager :tenant-id="tenantId" scope="available" />
    <IMConnectionManager :tenant-id="tenantId" scope="personal" />
  </section>
</template>
<style scoped>
.my-im { display: grid; gap: 32px; min-width: 0; }
</style>
