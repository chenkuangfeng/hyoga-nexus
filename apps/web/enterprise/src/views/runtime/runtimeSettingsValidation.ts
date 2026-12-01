import type { RuntimeSettings } from '@nexus-web/core/api/runtime-settings'

/** Field-local validation plus the cross-field constraints enforced by NativePolicy. */
export function invalidRuntimeFields(settings: RuntimeSettings): Set<string> {
  const errors = new Set<string>()
  for (const group of ['budgets', 'behavior'] as const) {
    for (const field of settings.fields[group]) {
      const value = settings.defaults[group][field.name]
      if (typeof value !== 'number' || !Number.isFinite(value) || value < field.min || value > field.max
        || (field.integer && !Number.isInteger(value))) errors.add(`${group}.${field.name}`)
      if (group !== 'budgets') continue
      const cap = settings.hard_limits[field.name]
      if (cap === undefined) continue
      if (!Number.isFinite(cap) || cap < Math.max(1, field.min) || cap > field.max
        || (field.integer && !Number.isInteger(cap))) errors.add(`cap.${field.name}`)
      let effective = value
      if (field.name === 'max_model_attempts' && value === 0) {
        effective = settings.defaults.budgets.max_rounds! * (settings.defaults.behavior.model_retries! + 1)
      }
      if (effective !== undefined && effective > cap) errors.add(`cap.${field.name}`)
    }
  }
  const behavior = settings.defaults.behavior
  if (behavior.compact_low_ratio! >= behavior.compact_high_ratio!) errors.add('behavior.compact_low_ratio')
  if (behavior.tool_preview_chars! > behavior.tool_output_inline_limit!) errors.add('behavior.tool_preview_chars')
  if (behavior.tool_repeat_warn_at && behavior.tool_repeat_stop_at && behavior.tool_repeat_warn_at >= behavior.tool_repeat_stop_at) {
    errors.add('behavior.tool_repeat_warn_at')
  }
  if (behavior.tool_turn_budget_chars! > 0 && behavior.tool_turn_budget_chars! < 2000) errors.add('behavior.tool_turn_budget_chars')
  return errors
}
