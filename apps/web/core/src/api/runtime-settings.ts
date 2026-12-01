/** Platform-wide Native policy. Access is checked by the service on every request. */
import { get, put } from '@nexus-web/core/utils/request'

export interface RuntimeSettingField { name: string; min: number; max: number; integer: boolean }
export interface RuntimeSettings {
  version: number
  defaults: { budgets: Record<string, number>; behavior: Record<string, number> }
  hard_limits: Record<string, number>
  fields: { budgets: RuntimeSettingField[]; behavior: RuntimeSettingField[] }
}
export const getRuntimeSettings = () => get<RuntimeSettings>('/api/v1/platform/runtime-settings')
export const saveRuntimeSettings = (settings: RuntimeSettings) => put<RuntimeSettings>('/api/v1/platform/runtime-settings', {
  defaults: settings.defaults, hard_limits: settings.hard_limits, expected_version: settings.version,
})
