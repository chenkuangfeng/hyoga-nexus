<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ChatTimelineIcon from '@/components/ChatTimelineIcon.vue'

const props = defineProps<{ label: string; preview: string; startedAt: number }>()
const { t } = useI18n()
const now = ref(Date.now())
const previewElement = ref<HTMLElement>()
const elapsed = computed(() => Math.max(0, Math.floor((now.value - props.startedAt) / 1000)))
// Align updates with the send time. Unmounting stops the timer during user interaction or at completion.
watch(() => props.startedAt, (start, _, onCleanup) => {
  let timer: ReturnType<typeof setTimeout>
  const tick = () => {
    now.value = Date.now()
    timer = setTimeout(tick, 1000 - Math.max(0, now.value - start) % 1000)
  }
  tick()
  onCleanup(() => clearTimeout(timer))
}, { immediate: true })

watch(() => props.preview, async () => {
  await nextTick()
  const element = previewElement.value
  if (element) element.scrollTop = element.scrollHeight
}, { immediate: true })
</script>

<template>
  <div class="run-activity" data-testid="chat-run-activity">
    <div class="run-activity__heading">
      <span class="run-activity__avatar"><ChatTimelineIcon name="agent" /></span>
      <span class="run-activity__label" role="status">{{ label }}</span>
      <span class="run-activity__elapsed" aria-live="off">{{ t('localBrowser.elapsedSeconds', { seconds: elapsed }) }}</span>
    </div>
    <div ref="previewElement" class="run-activity__preview" aria-live="off">{{ preview }}</div>
  </div>
</template>

<style scoped>
.run-activity {
  display: grid;
  grid-template-rows: 24px 40px;
  gap: 2px;
  padding: 6px 0;
  min-width: 0;
  color: var(--td-text-color-secondary);
}
.run-activity__heading {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: var(--app-text-sm);
}
.run-activity__avatar {
  display: grid;
  place-items: center;
  flex: 0 0 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--td-bg-color-secondarycontainer);
}
.run-activity__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.run-activity__elapsed {
  flex: none;
  font-variant-numeric: tabular-nums;
}
.run-activity__preview {
  min-width: 0;
  margin-inline-start: 32px;
  overflow: hidden;
  line-height: 20px;
  font-size: var(--app-text-sm);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
