<script setup lang="ts">
/** 本人 IM 认领码展示；父组件负责申请和权限，绑定码仅保留在内存中。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { copyToClipboard } from '../utils/clipboard'

const props = defineProps<{
  code: string
  expiresAt: string
  channelName: string
  platformName: string
  platformLogo?: string
  agentName?: string
}>()
defineEmits<{ close: [] }>()
const { t, locale } = useI18n()
const copying = ref(false), copyStatus = ref<'success' | 'error' | null>(null)
const expiry = computed(() => {
  const date = new Date(props.expiresAt)
  return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat(locale.value, {
    dateStyle: 'medium', timeStyle: 'short',
  }).format(date)
})
let copyEpoch = 0
watch(() => props.code, () => { copyEpoch++; copyStatus.value = null; copying.value = false })
onBeforeUnmount(() => { copyEpoch++ })
/** 复制原始绑定码；异步完成后仅更新当前展示码的反馈，不写入存储。 */
async function copyCode() {
  if (copying.value) return
  const current = ++copyEpoch
  copying.value = true
  const copied = await copyToClipboard(props.code)
  if (current !== copyEpoch) return
  copying.value = false
  copyStatus.value = copied ? 'success' : 'error'
}
</script>

<template>
  <t-dialog visible placement="center" :dialog-style="{ maxHeight: 'calc(100dvh - 32px)', overflowY: 'auto' }" :header="t('integrations.accountBinding.title')" width="min(480px, calc(100vw - 32px))"
    :footer="false" @close="$emit('close')">
    <div class="account-binding">
      <div class="account-binding__identity">
        <span class="account-binding__icon" aria-hidden="true">
          <img v-if="platformLogo" :src="platformLogo" alt="" />
          <t-icon v-else name="chat-message" size="24px" />
        </span>
        <div class="account-binding__identity-text">
          <h3>{{ channelName }}</h3>
          <p>{{ platformName }}<template v-if="agentName"> · {{ t('integrations.boundAgent') }}：{{ agentName }}</template></p>
        </div>
      </div>
      <p class="account-binding__intro">{{ t('integrations.accountBinding.intro') }}</p>
      <div class="account-binding__code-panel">
        <span id="im-binding-code-label" class="account-binding__code-label">{{ t('integrations.accountBinding.codeLabel') }}</span>
        <code aria-labelledby="im-binding-code-label" dir="ltr" tabindex="0">{{ code }}</code>
        <t-button theme="primary" variant="base" :loading="copying" @click="copyCode">
          <template #icon><t-icon :name="copyStatus === 'success' ? 'check' : 'copy'" /></template>
          {{ t(copyStatus === 'success' ? 'integrations.accountBinding.copied' : 'integrations.accountBinding.copyCode') }}
        </t-button>
        <p v-if="expiry" class="account-binding__expiry">
          <t-icon name="time" aria-hidden="true" />
          {{ t('integrations.accountBinding.expiresAt') }} <time :datetime="expiresAt">{{ expiry }}</time>
        </p>
      </div>
      <p v-if="copyStatus" class="account-binding__feedback" :class="{'account-binding__feedback--error': copyStatus === 'error'}" role="status">
        {{ t(copyStatus === 'success' ? 'integrations.accountBinding.copySuccess' : 'common.copyFailed') }}
      </p>
      <ol class="account-binding__steps">
        <li>{{ t('integrations.accountBinding.stepCopy') }}</li>
        <li>{{ t('integrations.accountBinding.stepSend', { platform: platformName, name: channelName }) }}</li>
      </ol>
      <p class="account-binding__hint">{{ t('integrations.accountBinding.completeHint') }}</p>
      <div class="account-binding__footer">
        <p>{{ t('integrations.accountBinding.privacy') }}</p>
        <t-button variant="outline" @click="$emit('close')">{{ t('common.close') }}</t-button>
      </div>
    </div>
  </t-dialog>
</template>

<style scoped lang="less">
.account-binding {
  min-width: 0;
  color: var(--td-text-color-primary);
  &__identity { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
  &__icon { display: grid; place-items: center; flex: 0 0 44px; height: 44px; border-radius: var(--app-radius-lg); background: var(--td-bg-color-secondarycontainer); }
  &__icon img { width: 26px; height: 26px; object-fit: contain; }
  &__identity-text { min-width: 0; }
  &__identity h3 { margin: 0 0 4px; font-size: var(--app-text-base); font-weight: 600; overflow-wrap: anywhere; }
  &__identity p, &__intro, &__hint, &__footer p { margin: 0; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); line-height: 1.6; overflow-wrap: anywhere; }
  &__intro { margin-bottom: 16px; }
  &__code-panel { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 20px; border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-lg); background: var(--td-bg-color-secondarycontainer); }
  &__code-label { font-size: var(--app-text-sm); color: var(--td-text-color-secondary); }
  code { display: block; max-width: 100%; padding: 2px; font-family: var(--td-font-family-code, monospace); font-size: 24px; font-weight: 600; line-height: 1.5; letter-spacing: 0.08em; text-align: center; overflow-wrap: anywhere; user-select: all; }
  code:focus-visible { outline: 2px solid var(--td-brand-color); outline-offset: 4px; border-radius: 4px; }
  &__code-panel :deep(.t-button) { min-height: 40px; }
  &__expiry { display: flex; align-items: center; justify-content: center; gap: 4px; flex-wrap: wrap; margin: 0; color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
  &__feedback { margin: 10px 0 0; font-size: var(--app-text-sm); line-height: 1.6; color: var(--td-success-color); }
  &__feedback--error { color: var(--td-error-color); }
  &__steps { display: grid; gap: 12px; padding: 0; margin: 20px 0 10px; list-style: none; counter-reset: binding-step; }
  &__steps li { display: flex; align-items: flex-start; gap: 10px; font-size: var(--app-text-md); line-height: 1.6; overflow-wrap: anywhere; }
  &__steps li::before { counter-increment: binding-step; content: counter(binding-step); display: grid; place-items: center; flex: 0 0 22px; height: 22px; margin-top: 1px; border-radius: 50%; background: var(--td-bg-color-secondarycontainer); color: var(--td-text-color-secondary); font-size: var(--app-text-sm); }
  &__hint { padding-left: 32px; }
  &__footer { display: flex; align-items: center; gap: 16px; margin-top: 24px; padding-top: 16px; border-top: 1px solid var(--td-component-stroke); }
  &__footer p { flex: 1; }
  &__footer :deep(.t-button) { flex-shrink: 0; min-height: 36px; }
  @media (max-width: 480px) {
    &__code-panel { padding: 16px; }
    &__code-panel :deep(.t-button) { width: 100%; min-height: 44px; }
    &__footer { flex-direction: column; align-items: stretch; gap: 12px; }
    &__footer :deep(.t-button) { min-height: 44px; }
  }
}
</style>
