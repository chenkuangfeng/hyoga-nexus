<script setup lang="ts">
/** 长期 MCP 端点的只读工具选择。只发出新的白名单，由外层表单保存。 */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { endpointCards, toggleEndpointTool, type EndpointTool } from './endpointTools'

const props = defineProps<{ modelValue: string[]; original?: string[]; disabled: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [tools: string[]] }>()
const { t } = useI18n()
const cards = computed(() => endpointCards(props.modelValue))

function toggle(name: EndpointTool, enabled: boolean) {
  if (!props.disabled) emit('update:modelValue', toggleEndpointTool(props.modelValue, props.original ?? [], name, enabled))
}
</script>

<template>
  <div class="endpoint-tools">
    <article v-for="card in cards" :key="card.name" class="endpoint-tool" :class="{ selected: card.enabled }">
      <header>
        <strong>{{ card.name }}</strong>
        <t-switch :value="card.enabled" :disabled="disabled" :aria-label="card.name" role="switch"
          :aria-checked="card.enabled" :tabindex="disabled ? -1 : 0"
          @keydown.enter.prevent="toggle(card.name, !card.enabled)"
          @keydown.space.prevent="toggle(card.name, !card.enabled)"
          @change="(enabled: boolean) => toggle(card.name, enabled)" />
      </header>
      <p>{{ t(`endpointUses.${card.name}`) }}</p>
      <p v-if="card.partial" class="partial">
        {{ t('toolUi.partial') }} · {{ card.selected.map(op => t(`toolUi.tools.${op}.label`)).join(' / ') }}
      </p>
    </article>
  </div>
</template>

<style scoped>
.endpoint-tools {
  display: grid;
  width: 100%;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.endpoint-tool {
  padding: 12px 14px;
  border: 1px solid var(--td-component-stroke);
  border-radius: var(--app-radius-md);
  background: var(--td-bg-color-container);
  overflow-wrap: anywhere;
}
.endpoint-tool.selected {
  border-color: var(--td-brand-color);
  background: var(--td-brand-color-1);
}
header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
p { margin: 6px 0 0; line-height: 1.5; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
.partial { color: var(--td-warning-color); }
@media (max-width: 600px) { .endpoint-tools { grid-template-columns: 1fr; } }
</style>
