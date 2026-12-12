<script setup lang="ts">
/** 企业管理端只提供知识库内容工作区的宿主壳；维护界面与员工端共用 core 页面。 */
import KnowledgeBase from '@nexus-web/core/views/knowledge/KnowledgeBase.vue'
</script>

<template>
  <KnowledgeBase scope="enterprise" />
</template>
