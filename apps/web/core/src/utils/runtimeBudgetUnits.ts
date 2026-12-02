/** UI duration uses minutes; persisted/API budgets retain seconds, including existing explicit values. */
/** Convert persisted seconds to UI minutes only for max_seconds; absent/nonfinite values become undefined. */
export function runtimeDisplayValue(name: string, value: number | null | undefined): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value / (name === 'max_seconds' ? 60 : 1) : undefined
}
/** Convert edited minutes to seconds; other fields retain their units and cleared values remain absent. */
export function runtimeStoredValue(name: string, value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.round(value * (name === 'max_seconds' ? 60 : 1) * 1000000) / 1000000 : undefined
}
