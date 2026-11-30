/** 企业/个人 IM 管理；账号映射只允许企业连接管理员写入。 */
import { get, patch, put } from '../utils/request'
import { channelFromResponse, type AgentChannel, type ChannelKind } from './enterprise-connections'
/** 新建入口按产品归属互斥；企业微信应用和智能机器人都属于企业。 */
export const PERSONAL_IM_KINDS: readonly ChannelKind[] = ['wechat', 'qq', 'telegram']
export const ENTERPRISE_IM_KINDS: readonly ChannelKind[] = ['wecom_app', 'wecom_bot', 'dingtalk', 'feishu', 'lark', 'slack', 'mattermost', 'yunzhijia']
export interface AccountBinding { user_id: string; display_name: string; external_user_id: string }
export interface AccountChoice { user_id: string; display_name: string; wecom_userid: string | null }
function object(value: unknown): Record<string, unknown> { if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('connection_response_invalid'); return value as Record<string, unknown> }
function string(value: unknown): string { if (typeof value !== 'string') throw new Error('connection_response_invalid'); return value }
function items(value: unknown): unknown[] { if (!Array.isArray(value)) throw new Error('connection_response_invalid'); return value }
function base(tenant: string) { return `/api/v1/tenants/${encodeURIComponent(tenant)}` }
/** 两个区域由服务端授权过滤，不由客户端通过所有者 ID 推断。 */
export async function listMyIMConnections(tenant: string) {
  const value = object(await get(`${base(tenant)}/me/channels`))
  return { enterprise: items(value.enterprise).map(channelFromResponse), personal: items(value.personal).map(channelFromResponse) }
}
/** 空白秘密表示保留旧值，服务端不提供读取密钥的接口。 */
export async function updateIMConnection(tenant: string, id: string, input: Record<string, unknown>) {
  const row = channelFromResponse(await patch(`${base(tenant)}/channels/${encodeURIComponent(id)}`, input))
  if (row.id !== id) throw new Error('connection_response_invalid')
  return row
}
export async function listIMAccounts(tenant: string, id: string): Promise<AccountBinding[]> {
  return items(object(await get(`${base(tenant)}/admin/channels/${encodeURIComponent(id)}/accounts`)).items).map(value => {
    const row = object(value); return { user_id: string(row.user_id), display_name: string(row.display_name), external_user_id: string(row.external_user_id) }
  })
}
export async function listIMAccountChoices(tenant: string): Promise<AccountChoice[]> {
  return items(object(await get(`${base(tenant)}/admin/channel-members`)).items).map(value => {
    const row = object(value); return { user_id: string(row.user_id), display_name: string(row.display_name), wecom_userid: row.wecom_userid == null ? null : string(row.wecom_userid) }
  })
}
export async function mapIMAccount(tenant: string, id: string, user: string, external: string | null): Promise<void> {
  await put(`${base(tenant)}/admin/channels/${encodeURIComponent(id)}/accounts`, { user_id: user, external_user_id: external })
}
