/** Independent settings owned by the currently authorized space. */
import { get, put } from '@nexus-web/core/utils/request'
export interface RuntimeSettingField { name: string; min: number; max: number; integer: boolean }
export interface RuntimeDefaults { budgets: Record<string, number>; behavior: Record<string, number> }
export interface SpaceRuntimeSettings {
  version: number
  defaults: RuntimeDefaults
  fields: { budgets: RuntimeSettingField[]; behavior: RuntimeSettingField[] }
}
export const getSpaceRuntimeSettings = (tenantId: string) => get<SpaceRuntimeSettings>(`/api/v1/tenants/${tenantId}/runtime-settings`)
export const saveSpaceRuntimeSettings = (tenantId: string, defaults: RuntimeDefaults, expectedVersion: number) =>
  put<SpaceRuntimeSettings>(`/api/v1/tenants/${tenantId}/runtime-settings`, { defaults, expected_version: expectedVersion })
