/** 订阅、覆盖及证据的服务端响应模型与展示格式。 */
export type Template = {
  source: string;
  windows: Record<string, number>;
  automatic: boolean;
};
export type Rule = {
  enabled: boolean;
  priority: number;
  limit: number;
  threshold: number;
  lifetime: number;
  history: number;
  values: string[];
  template: Template;
};
export type Options = {
  disabled: string[];
  cap: number;
  rules: Record<string, Rule>;
  deep: Template;
  light: Template;
};
export type Demand = {
  tier: "deep" | "light" | "temporary";
  name: string;
  symbols: string[];
  group?: string;
  start?: string;
  end?: string;
  template?: Template;
};
export type Plan = {
  items: {
    symbol: string;
    dataset: string;
    source: string;
    start: string;
    end: string;
    bytes: number;
    blocked: string | null;
  }[];
  requests: number;
  estimated_bytes: number;
  symbols: number;
  issues: string[][];
  queued: number[];
};
export type RecordRow = {
  evidence_id: number;
  day: string;
  symbol: string;
  provider: string;
  is_degraded: boolean;
  missing: string[];
  facts: Record<string, unknown>;
};
export type Snapshot = {
  id: number;
  query: { dataset: string; mode: string; as_of: string; matched: number };
  rows: RecordRow[];
};
export type Dashboard = Plan & {
  options: Options;
  version: number;
  entries: { id: number; spec: Demand; expires_at: string | null }[];
  providers: string[];
  datasets: string[];
  public: string[];
  cache: { entries: number; protected: number; reclaimable: number };
  quota: { available: number; reserved: number; blocked: boolean };
  hits: {
    rule: string;
    symbol: string;
    day: string;
    status: string;
    elapsed: number;
    start: string | null;
  }[];
  health: Record<
    string,
    {
      attempts: number;
      failed: number;
      last: { at: string; error: string | null } | null;
      retry_at?: string;
      probe?: {
        status: string;
        dataset: string;
        at: string;
        sample_day?: string;
      };
    }
  >;
  jobs: {
    id: number;
    state: string;
    progress: number;
    target: string;
    error: string;
    result: unknown;
  }[];
  snapshots: Snapshot[];
};
export const labels: Record<string, string> = {
  deep: "精养",
  light: "轻养",
  temporary: "临时",
  active: "已纳入",
  expired: "已到期",
  disabled: "已停用",
  global_limit: "跨池超限",
  rule_limit: "规则超限",
  calendar_missing: "日历不全",
  capacity: "容量不足",
  pending: "执行中",
  batch_limit: "等待下一批",
  already_requested: "今日已请求",
  insufficient_history: "回溯日历不足",
  no_members: "缺少有效成分",
  no_historical_snapshot: "来源仅支持当日快照",
  unsupported_source: "暂无可用来源",
  queued: "排队",
  running: "执行中",
  failed: "失败",
  succeeded: "成功",
  partial: "部分成功",
  cancelled: "已取消",
};
export const opts = (a: string[]) =>
  a.map((value) => ({ label: labels[value] || value, value }));
export const mb = (bytes: number) => (bytes / 1048576).toFixed(2) + " MB";
export const dateText = (v: string) => new Date(v).toLocaleString("zh-CN");
export const layout = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fit,minmax(min(230px,100%),1fr))",
  gap: 16,
};
export const symbols = (v: string) =>
  Array.from(
    new Set(
      v
        .toUpperCase()
        .split(/[\s,，;；]+/)
        .filter(Boolean),
    ),
  );
