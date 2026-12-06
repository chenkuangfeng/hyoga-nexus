import type { SpaceRuntimeSettings } from '@nexus-web/core/api/runtime-settings'

/** Validate the six independently owned space values against their field bounds. */
export function invalidRuntimeFields(settings: SpaceRuntimeSettings): Set<string> {
  const errors = new Set<string>()
  for (const group of ['budgets', 'behavior'] as const) {
    for (const field of settings.fields[group]) {
      const value = settings.defaults[group][field.name]
      if (typeof value !== 'number' || !Number.isFinite(value) || value < field.min || value > field.max
        || (field.integer && !Number.isInteger(value))) errors.add(`${group}.${field.name}`)
    }
  }
  return errors
}
