import type { ObjectDirective } from 'vue'

interface NumberInputLabel { id: string; label: string; describedBy?: string; invalid?: boolean }
/** TDesign InputNumber forwards extra attributes to a wrapper. Label its native input explicitly. */
export const vNumberInputLabel: ObjectDirective<HTMLElement, NumberInputLabel> = {
  mounted: applyLabel,
  updated: applyLabel,
}
function applyLabel(element: HTMLElement, binding: { value: NumberInputLabel }): void {
  const input = element.querySelector('input')
  if (!input) return
  input.id = binding.value.id
  input.setAttribute('aria-label', binding.value.label)
  input.setAttribute('aria-invalid', String(binding.value.invalid === true))
  if (binding.value.describedBy) input.setAttribute('aria-describedby', binding.value.describedBy)
  else input.removeAttribute('aria-describedby')
}
