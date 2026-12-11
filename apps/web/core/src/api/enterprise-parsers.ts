/** 企业解析引擎目录、配置与草稿探测；目录状态可来自实际可用性探测。 */
import { get, post, put } from '../utils/request'

/** 目录条目；available 为服务端当前可用性，reason 保留未就绪说明。 */
export interface ParserEngine {
  name: string
  description: string
  file_types: string[]
  available: boolean
  reason: string
}

/** 目录与内置解析连接元数据。Nexus 的内置解析在进程内运行，transport 为 process。 */
export interface ParserCatalog {
  engines: ParserEngine[]
  docreader_addr: string
  docreader_transport: string
  connected: boolean
}

/** 服务端全量配置快照；兼容字段保留，已知密钥仅接受脱敏占位。 */
export type ParserConfig = Record<string, unknown>

export const PARSER_SECRET_KEYS = ['mineru_api_key', 'mineru_server_api_key', 'paddleocr_vl_cloud_token'] as const
export const PARSER_SECRET_MASK = '******'

/** 可编辑参数的描述；boolean 使用默认/开启/关闭三态，secret 为只写字段。 */
export interface ParserField { key: string; label: string; boolean?: boolean; secret?: boolean }
export interface ParserGroup { name: string; fields: ParserField[] }

const field = (key: string, label: string, boolean = false, secret = false): ParserField => ({ key, label, boolean, secret })

/** 与服务端 ingest.engines 与 parsers._OPTIONAL 对应；扩展字段只保留，不擅自覆盖。 */
export const PARSER_GROUPS: ParserGroup[] = [
  { name: 'MinerU', fields: [
    field('mineru_endpoint', 'settings.parser.selfHostedEndpoint'), field('mineru_server_api_key', 'API Key', false, true),
    field('mineru_tier', 'settings.parser.mineruTierLabel'), field('mineru_model', 'Backend'),
    field('mineru_vlm_server_url', 'settings.parser.serverUrl'), field('mineru_parse_method', 'settings.parser.parseMethodLabel'),
    field('mineru_enable_ocr', 'OCR', true), field('mineru_language', 'settings.parser.language'),
    field('mineru_enable_formula', 'settings.parser.formulaRecognition', true),
    field('mineru_enable_table', 'settings.parser.tableRecognition', true),
  ] },
  { name: 'MinerU Cloud', fields: [
    field('mineru_api_key', 'API Key', false, true), field('mineru_cloud_model', 'Model'),
    field('mineru_cloud_language', 'settings.parser.language'),
    field('mineru_cloud_enable_formula', 'settings.parser.formulaRecognition', true),
    field('mineru_cloud_enable_table', 'settings.parser.tableRecognition', true),
    field('mineru_cloud_enable_ocr', 'OCR', true),
  ] },
  { name: 'PaddleOCR-VL', fields: [
    field('paddleocr_vl_endpoint', 'settings.parser.selfHostedEndpoint'),
    field('paddleocr_vl_use_seal_recognition', 'settings.parser.sealRecognition', true),
    field('paddleocr_vl_use_chart_recognition', 'settings.parser.chartRecognition', true),
  ] },
  { name: 'PaddleOCR-VL Cloud', fields: [
    field('paddleocr_vl_cloud_token', 'Token', false, true), field('paddleocr_vl_cloud_model', 'Model'),
    field('paddleocr_vl_cloud_use_seal_recognition', 'settings.parser.sealRecognition', true),
    field('paddleocr_vl_cloud_use_chart_recognition', 'settings.parser.chartRecognition', true),
  ] },
]

/** 原版解析引擎默认值；页面将它们叠加到服务端快照上，密钥始终留空。 */
export const PARSER_DEFAULTS: ParserConfig = {
  mineru_model: 'pipeline', mineru_parse_method: 'auto', mineru_enable_ocr: true,
  mineru_enable_formula: true, mineru_enable_table: true, mineru_language: 'ch',
  mineru_cloud_model: 'pipeline', mineru_cloud_enable_formula: true, mineru_cloud_enable_table: true,
  mineru_cloud_enable_ocr: true, mineru_cloud_language: 'ch',
  paddleocr_vl_use_seal_recognition: true, paddleocr_vl_use_chart_recognition: false,
  paddleocr_vl_cloud_model: 'PaddleOCR-VL-1.6',
  paddleocr_vl_cloud_use_seal_recognition: true, paddleocr_vl_cloud_use_chart_recognition: false,
}

const object = (value: unknown): Record<string, unknown> => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('parser_response_invalid')
  return value as Record<string, unknown>
}
const string = (value: unknown): string => {
  if (typeof value !== 'string') throw new Error('parser_response_invalid')
  return value
}

/** 解析 GET/PUT 的 data 配置；结构、字段类型或密钥脱敏异常时抛出 parser_response_invalid。 */
export function parserConfigFromResponse(value: unknown): ParserConfig {
  const config = object(object(value).data)
  for (const f of PARSER_GROUPS.flatMap(group => group.fields)) {
    const v = config[f.key]
    if (v == null) continue
    if (typeof v !== (f.boolean ? 'boolean' : 'string') || (f.secret && v !== '' && v !== PARSER_SECRET_MASK)) {
      throw new Error('parser_response_invalid')
    }
  }
  return { ...config }
}

/** 解析目录响应；条目、连接元数据或可用状态非法时抛出 parser_response_invalid。 */
export function parserCatalogFromResponse(value: unknown): ParserCatalog {
  const root = object(value)
  if (!Array.isArray(root.data)) throw new Error('parser_response_invalid')
  const connected = root.connected
  if (connected !== undefined && typeof connected !== 'boolean') throw new Error('parser_response_invalid')
  const engines = root.data.map(item => {
    const row = object(item)
    if (!Array.isArray(row.FileTypes) || row.FileTypes.some(type => typeof type !== 'string') || typeof row.Available !== 'boolean') {
      throw new Error('parser_response_invalid')
    }
    return {
      name: string(row.Name), description: string(row.Description), file_types: row.FileTypes as string[],
      available: row.Available, reason: typeof row.UnavailableReason === 'string' ? row.UnavailableReason : '',
    }
  })
  return {
    engines,
    docreader_addr: typeof root.docreader_addr === 'string' ? root.docreader_addr : '',
    docreader_transport: typeof root.docreader_transport === 'string' ? root.docreader_transport : 'process',
    connected: connected ?? true,
  }
}

function base(tenant: string) { return `/api/v1/tenants/${encodeURIComponent(tenant)}/admin/knowledge` }

/** 读取 tenant 对应企业的脱敏配置；网络及响应错误交由调用方呈现。 */
export async function getEnterpriseParserConfig(tenant: string): Promise<ParserConfig> {
  return parserConfigFromResponse(await get(`${base(tenant)}/parser-engine-config`))
}

/** 整体替换 tenant 的配置并返回脱敏快照；调用方须保留未编辑字段，服务端复核 owner/admin。 */
export async function saveEnterpriseParserConfig(tenant: string, config: ParserConfig): Promise<ParserConfig> {
  return parserConfigFromResponse(await put(`${base(tenant)}/parser-engine-config`, config))
}

/** 读取目录；check=true 时由服务端实际探测外部引擎，仅供管理端使用。 */
export async function getEnterpriseParserCatalog(tenant: string, check = true): Promise<ParserCatalog> {
  return parserCatalogFromResponse(await get(`${base(tenant)}/parser-engines${check ? '?check=true' : ''}`))
}

/** 轻量目录读取，不触发外部网络探测。 */
export async function listEnterpriseParserEngines(tenant: string): Promise<ParserEngine[]> {
  return (await getEnterpriseParserCatalog(tenant, false)).engines
}

/** 使用当前草稿探测引擎可用性，不保存配置；已保存密钥以六星占位传入。 */
export async function checkEnterpriseParserDraft(tenant: string, config: ParserConfig): Promise<ParserCatalog> {
  return parserCatalogFromResponse(await post(`${base(tenant)}/parser-engines/check`, config))
}

/** 替换整个配置时保留快照扩展；空密钥保持原值，只有显式清除才删除。 */
export function parserConfigPayload(snapshot: ParserConfig, draft: ParserConfig, cleared: string[]): ParserConfig {
  const result = { ...snapshot }
  for (const f of PARSER_GROUPS.flatMap(group => group.fields)) {
    const v = draft[f.key]
    if (f.secret) {
      if (cleared.includes(f.key)) delete result[f.key]
      else if (typeof v === 'string' && v.trim()) result[f.key] = v.trim()
    } else if (v === undefined || v === null || v === '') delete result[f.key]
    else result[f.key] = typeof v === 'string' ? v.trim() : v
  }
  return result
}

/** 从 API 错误对象提取可读消息，找不到时返回空串。 */
export function parserErrorMessage(error: unknown): string {
  if (!error || typeof error !== 'object') return ''
  const message = (error as { message?: unknown }).message
  return typeof message === 'string' ? message : ''
}
