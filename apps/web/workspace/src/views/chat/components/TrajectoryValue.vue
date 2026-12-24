<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { renderDocumentPreviewMarkdown } from '@nexus-web/core/utils/documentPreviewMarkdown'
import { prepareTrajectoryMarkdown, readableValue } from '../trajectoryPresentation'

/** 只读数据树；正文可选安全 Markdown，参数默认按原文展示；不改写传入值。 */
const props = withDefaults(defineProps<{ value: unknown; parseText?: boolean; markdown?: boolean }>(), { parseText: false, markdown: false })
const { t } = useI18n()
const value = computed(() => props.parseText ? readableValue(props.value) : props.value)
const markdownHtml = computed(() => props.markdown && typeof value.value === 'string'
  ? renderDocumentPreviewMarkdown(prepareTrajectoryMarkdown(value.value)) : '')
const fields = computed<Array<[string, unknown]> | null>(() => value.value !== null && typeof value.value === 'object' && !Array.isArray(value.value)
  ? Object.entries(value.value) : null)
</script>

<template>
  <div class="trajectory-value" :class="{ 'trajectory__markdown': markdown }">
    <dl v-if="fields && fields.length" class="trajectory-value__fields">
      <div v-for="[name, entry] in fields" :key="name" class="trajectory-value__field">
        <dt>{{ name }}</dt><dd><TrajectoryValue :value="entry" :markdown="markdown" /></dd>
      </div>
    </dl>
    <ol v-else-if="Array.isArray(value) && value.length" class="trajectory-value__list">
      <li v-for="(entry, index) in value" :key="index"><TrajectoryValue :value="entry" :markdown="markdown" /></li>
    </ol>
    <span v-else-if="fields || Array.isArray(value)" class="trajectory-value__empty">{{ t('common.noData') }}</span>
    <span v-else-if="value === null || value === undefined" class="trajectory-value__empty">—</span>
    <span v-else-if="typeof value === 'boolean'">{{ t(value ? 'common.yes' : 'common.no') }}</span>
    <div v-else-if="markdown && typeof value === 'string'" v-html="markdownHtml"></div>
    <pre v-else class="trajectory-value__text">{{ String(value) }}</pre>
  </div>
</template>

<style scoped>
.trajectory-value { min-width: 0; font-size: var(--app-text-sm, 13px); line-height: 1.6; overflow-wrap: anywhere; }
.trajectory-value__fields { margin: 0; }
.trajectory-value__field { display: grid; grid-template-columns: minmax(72px, 0.35fr) minmax(0, 1fr); gap: 8px; padding: 5px 0; border-top: 1px solid var(--td-component-stroke); }
.trajectory-value__field:first-child { border-top: 0; }
.trajectory-value__field dt { color: var(--td-text-color-secondary); overflow-wrap: anywhere; }
.trajectory-value__field dd { min-width: 0; margin: 0; padding-left: 8px; border-left: 1px solid var(--td-component-stroke); }
.trajectory-value__list { margin: 0; padding-left: 20px; }
.trajectory-value__list li + li { margin-top: 6px; }
.trajectory-value__empty { color: var(--td-text-color-secondary); }
.trajectory-value__text { margin: 0; font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 600px) { .trajectory-value__field { display: block; } .trajectory-value__field dt { margin-bottom: 3px; } }
</style>
