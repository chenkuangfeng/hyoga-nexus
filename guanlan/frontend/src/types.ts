/**
 * 观澜个人研究工作台前端共享类型定义。
 * 将服务端持久化事实与客户端本地布局、多页签、主题偏好状态严格分离。
 */

export interface JobAttempt {
  start?: string;
  end?: string;
  provider: string;
  error: string | null;
}

export interface JobResultItem {
  dataset?: string;
  mode: string;
  skipped?: string;
  symbol: string;
  years: number;
  written?: number;
  received?: number;
  retries?: number;
  attempts?: JobAttempt[];
  failed?: string[];
  error?: string;
}

export type ScheduleType = "daily" | "interval" | "cron";

export interface DailyScheduleConfig {
  time: string;
  weekdays_only: boolean;
}

export interface IntervalScheduleConfig {
  every: number;
  unit: "minutes" | "hours";
}

export interface CronScheduleConfig {
  expression: string;
}

export type ScheduleConfig =
  | DailyScheduleConfig
  | IntervalScheduleConfig
  | CronScheduleConfig;

export interface JobBrief {
  id: number;
  kind: string;
  schedule_code?: string | null;
  trigger_type?: "manual" | "scheduled";
  created: string;
  finished_at?: string | null;
  state: string;
  progress: number;
  error: string | null;
}

export interface TaskScope {
  symbols?: string[];
  years: number;
}

export interface ScheduleTask {
  outcome?: {ok: number; pending: number; failed: number; empty: number};
  requests_per_minute?: number | null;
  code: string;
  name: string;
  description: string;
  kind: "collection";
  collection?: import("./collection").Selection | null;
  network: boolean;
  enabled: boolean;
  schedule_type: ScheduleType;
  schedule_config: ScheduleConfig;
  schedule_summary: string;
  timezone: string;
  next_run_at: string | null;
  last_run_at: string | null;
  updated_at: string;
  next_runs: string[];
  active_job: JobBrief | null;
  latest_job: JobBrief | null;
}

export interface SchedulePreviewResult {
  valid: boolean;
  schedule_type: ScheduleType;
  schedule_config: ScheduleConfig;
  schedule_summary: string;
  next_runs: string[];
}

export interface Job {
  datasets?: string[];
  unit_dataset?: string | null;
  selected_origin?: "watch" | "dragon" | null;
  batch_id?: number;
  plan_codes?: string[];
  dataset_plans?: Record<string, string>;
  dataset_progress?: DatasetProgress[] | null;
  stock_symbol?: string | null;
  watchlist_refresh?: boolean;
  id: number;
  kind: string;
  schedule_code?: string | null;
  trigger_type?: "manual" | "scheduled";
  created: string;
  finished_at?: string | null;
  state: string;
  progress: number;
  result: JobResultItem[] | null;
  error: string | null;
}

export interface AuditEntry {
  at: string;
  action: string;
}

export interface WatchlistGroup {
  id: number;
  name: string;
  sort_order: number;
  count: number;
  created_at: string;
}

export interface WatchlistItem {
  alias: string;
  symbol: string;
  market: string;
  name: string;
  note: string;
  added_at: string;
  group_ids: number[];
  latest_day: string | null;
  quote_at?: string | null;
  price_source?: "snapshot" | null;
  status?: string | null;
  latest_close: number | null;
  prev_close: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  change?: number | null;
  change_pct: number | null;
  amplitude?: number | null;
  volume?: number | null;
  amount?: number | null;
  turnover?: number | null;
  currency: string;
  provider: string | null;
  checked_at: string | null;
  volume_ratio?: number | null;
  market_cap?: number | null;
  float_cap?: number | null;
  revenue?: number | null;
  net_income?: number | null;
  report_period?: string | null;
  report_currency?: string | null;
  industries?: string[];
  concepts?: string[];
  pe_ttm?: string | number | null;
  pb?: string | number | null;
}

export interface WatchlistResponse {
  groups: WatchlistGroup[];
  items: WatchlistItem[];
  markets: string[];
  refreshed_at?: string;
}

export interface SecuritySuggestion {
  symbol: string;
  market: string;
  name: string;
  in_watchlist: boolean;
}

export interface CollectedFact {
  id: number;
  market: string;
  symbol: string;
  provider: string;
  business_date: string;
  fetched_at: string;
  revision?: number;
  job_id: number;
  body: Record<string, unknown>;
}

export interface StockCoverageItem {
  dataset: string;
  group_code: string;
  count: number;
  latest_date: string | null;
  provider: string | null;
}

export interface StockOverview {
  research?: import("./features/stock/decision").Research;
  heat?: {
    popularity: { day: string | null; rank: number | null } | null;
    theme_day: string | null;
    concepts: {
      name: string;
      member_day: string;
      closing: number | null;
      amount: number | null;
    }[];
  };
  minutes?: CollectedFact[];
  item: {
    symbol: string;
    market: string;
    name: string;
    note: string;
    added_at: string | null;
    archived_at?: string | null;
    in_watchlist: boolean;
    group_ids: number[];
    groups: { id: number; name: string }[];
  };
  daily: {
    bars: Bar[];
    summary: {
      first_day: string | null;
      latest_day: string | null;
      bars_count: number;
      latest_close: number | null;
      prev_close: number | null;
      change_pct: number | null;
      high_90: number | null;
      low_90: number | null;
      currency: string;
      providers: string[];
      checked_at: string | null;
    };
  };
  snapshot: CollectedFact | null;
  valuation: CollectedFact[];
  flows: Record<string, CollectedFact[]>;
  reports: Record<string, CollectedFact[]>;
  events: Record<string, CollectedFact[]>;
  coverage: StockCoverageItem[];
}

export interface WorkspaceData {
  watchlist_symbols?: string[];
  watchlist_markets?: string[];
  jobs: Job[];
  schedules?: ScheduleTask[];
  credentials: string[];
  audit: AuditEntry[];
}

export interface Quote {
  provider: string | null;
  symbol: string;
  name: string | null;
  day: string | null;
  first_day: string | null;
  bars: number;
  closing: number | null;
  currency: string | null;
  checked_at: string | null;
}

export interface MarketSummary {
  rows: Quote[];
  automatic: boolean;
}

export interface Bar {
  provider: string;
  day: string;
  opening: number;
  closing: number;
  high: number;
  low: number;
  previous_close?: number | null;
  raw_volume?: number | null;
  volume_unit?: string | null;
  volume?: number | null;
  amount?: number | null;
  turnover?: number | null;
  change?: number | null;
  change_pct?: number | null;
  amplitude?: number | null;
  fetched_at: string;
  currency?: string;
  adjust?: string;
}

/** 四个一级业务模块固定路由键。 */
export type StaticTabKey = `/dragon/${string}` | "/overview" | "/picks" | `/quant/${string}` | "/stocks" | "/watchlist" | "/hot-money" | "/hot-money/profiles" | "/reviews" | "/sentiment" | "/quant" | "/selection" | "/screening" | "/monitor" | "/datasets" | "/jobs" | "/global-settings" | "/tasks" | "/security";

/** 个股历史日线独立动态页签路由键，格式为 `/market/SH.600519`。 */
export type StockTabKey = `/market/${string}`;

export type TabKey = StaticTabKey | StockTabKey;

export interface WorkspaceTab {
  key: TabKey;
  title: string;
  kind: "static" | "stock";
  /** 动态个股页签对应的带市场前缀代码。 */
  symbol?: string;
  stockName?: string | null;
  currency?: string | null;
  day?: string | null;
}

export type AppearanceMode = "light" | "dark" | "system";
export type SiderThemeMode = "light" | "dark";
export type SiderMenuType = "sub" | "group";
export type AdminLayoutMode = "side" | "mix" | "top";
export type PriceColorScheme = "cn" | "intl";

export interface ThemeSettings {
  /** 外观明暗模式：浅色、深色或跟随系统。 */
  mode: AppearanceMode;
  /** 浅色外观下的导航侧边栏风格：亮色侧栏或经典深色侧栏。 */
  siderTheme: SiderThemeMode;
  /** 左侧多级菜单风格：可折叠父子菜单 `sub` 或分组标题 `group`。 */
  siderMenuType: SiderMenuType;
  /** ProLayout 导航模式：默认标准左侧菜单 `side`。 */
  layout: AdminLayoutMode;
  /** 主题品牌主色（Hex）。 */
  primaryColor: string;
  /** 是否开启 Ant Design 紧凑高密度算法。 */
  compact: boolean;
  /** 是否显示顶栏下方的可关闭多页签栏。 */
  showTabs: boolean;
  /** 走势与涨跌配色习惯：`cn` 红涨绿跌，`intl` 绿涨红跌。 */
  colorScheme: PriceColorScheme;
}

/** 已冻结的执行项按数据集和阶段分组，批次不折算成股票数量。 */
export interface DatasetProgress {
  requests?: number;
  received?: number;
  inserted?: number;
  updated?: number;
  messages?: {at: string; action: string; provider?: string; params?: Record<string,string>; received?: number; written?: number}[];
  written?: number;
  step?: "write" | "calculate" | "read" | "fallback" | "retry" | "fetch" | "check";
  retries?: number;
  unknown_listing?: number;
  skip_reasons?: Record<string, number>;
  dataset: string;
  phase: "current" | "history" | null;
  unit: string;
  total: number;
  success: number;
  failed: number;
  skipped: number;
  /** 初始化已覆盖数，包含在 skipped 内。 */
  restored?: number;
  /** 日线按证券展示已有覆盖及本轮补齐数，与逐股结算计数有重叠。 */
  daily_covered?: number;
  daily_filled?: number;
  checking?: number;
  batch_size?: number;
  batch_done?: number;
  status_day?: string;
  days_done?: number;
  days_total?: number;
  seconds: number;
  current?: string;
  provider?: string | null;
  issues: {
    provider: string | null;
    reason: string;
    count: number;
    details?: { symbol: string; failed: boolean; start?: string; end?: string }[];
  }[];
}
