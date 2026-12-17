<script setup lang="ts">
/**
 * Composer context-window usage: a small ring plus percentage, with the exact numbers in a
 * click/focus popup. Values come from `utils/contextUsage`, which reads the platform-resolved
 * window and the measured, estimated or unknown request input count.
 */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ContextUsage } from '@/utils/contextUsage'

const props = defineProps<{ usage: ContextUsage }>()
const { t, locale } = useI18n()

const RING_RADIUS = 6.5
const RING_LENGTH = 2 * Math.PI * RING_RADIUS

const dashLength = computed(() => (RING_LENGTH * (props.usage.percent ?? 0)) / 100)

function formatTokens(value: number): string {
  return value.toLocaleString(locale.value)
}

const usedText = computed(() => props.usage.usedTokens === null ? '—' : formatTokens(props.usage.usedTokens))
const windowText = computed(() => formatTokens(props.usage.windowTokens))
const remainingText = computed(() => props.usage.usedTokens === null ? '—' : formatTokens(Math.max(0, props.usage.windowTokens - props.usage.usedTokens)))
/** Screen readers and hover get the same 3 facts that the popup shows. */
const hint = computed(() => t(props.usage.source === 'measured' ? 'input.contextUsage.measuredHint'
  : props.usage.source === 'unknown' ? 'input.contextUsage.unknownHint' : 'input.contextUsage.estimateHint'))
const label = computed(() => props.usage.percent === null ? hint.value : t('input.contextUsage.aria', {
  percent: props.usage.percent, used: usedText.value, window: windowText.value,
}))
</script>

<template>
  <t-popup trigger="click" placement="top" destroy-on-close>
    <button type="button" class="context-usage" :class="`is-${usage.level}`"
      :aria-label="label" :title="label" data-testid="composer-context-usage">
      <svg v-if="usage.percent !== null" class="context-usage__ring" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
        <circle class="context-usage__track" cx="8" cy="8" :r="RING_RADIUS" />
        <circle class="context-usage__value" cx="8" cy="8" :r="RING_RADIUS"
          :stroke-dasharray="`${dashLength} ${RING_LENGTH}`" />
      </svg>
      <span class="context-usage__percent">{{ usage.percent === null ? '—' : usage.percent + '%' }}</span>
    </button>
    <template #content>
      <div class="context-usage-popover" role="dialog" :aria-label="t('input.contextUsage.title')">
        <div class="context-usage-popover__title">{{ t('input.contextUsage.title') }}</div>
        <dl class="context-usage-popover__rows">
          <div class="context-usage-popover__row">
            <dt>{{ t('input.contextUsage.used') }}</dt>
            <dd>{{ usedText }}</dd>
          </div>
          <div class="context-usage-popover__row">
            <dt>{{ t('input.contextUsage.window') }}</dt>
            <dd>{{ windowText }}</dd>
          </div>
          <div class="context-usage-popover__row">
            <dt>{{ t('input.contextUsage.remaining') }}</dt>
            <dd>{{ remainingText }}</dd>
          </div>
        </dl>
        <p class="context-usage-popover__hint">{{ hint }}</p>
      </div>
    </template>
  </t-popup>
</template>

<style scoped>
.context-usage {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--app-radius-sm);
  color: var(--td-text-color-secondary);
  background: transparent;
  font-size: var(--app-text-xs);
  font-variant-numeric: tabular-nums;
  line-height: 20px;
  cursor: pointer;
  transition: background-color var(--app-motion-fast) ease, color var(--app-motion-fast) ease;
}

.context-usage:hover {
  background: var(--td-bg-color-container-hover);
}

.context-usage:focus-visible {
  outline: 2px solid var(--td-brand-color);
  outline-offset: 1px;
}

.context-usage__ring {
  flex: 0 0 auto;
  transform: rotate(-90deg);
}

.context-usage__track {
  fill: none;
  stroke: var(--td-component-stroke);
  stroke-width: 2;
}

.context-usage__value {
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
}

.context-usage.is-warning {
  color: var(--td-warning-color);
}

.context-usage.is-danger {
  color: var(--td-error-color);
}

.context-usage-popover {
  min-width: 220px;
  max-width: 280px;
  padding: 12px;
  color: var(--td-text-color-primary);
  font-size: var(--app-text-sm);
  line-height: 1.5;
}

.context-usage-popover__title {
  margin-bottom: 8px;
  font-weight: 600;
}

.context-usage-popover__rows {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
}

.context-usage-popover__row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
}

.context-usage-popover__row dt {
  flex: 0 0 auto;
  color: var(--td-text-color-secondary);
}

.context-usage-popover__row dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}

.context-usage-popover__hint {
  margin: 8px 0 0;
  color: var(--td-text-color-placeholder);
  font-size: var(--app-text-xs);
}
</style>
