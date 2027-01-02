/** 单股单日披露，空金额表示无法确认。 */
export type Seat = {
  code: string | null;
  name: string;
  alias: string;
  window: string;
  buy: number | null;
  sell: number | null;
  net: number | null;
  details: { side: string; rank: number }[];
};
export type Listing = {
  day: string;
  symbol: string;
  name: string | null;
  concepts?: string[];
  industry: string;
  reasons: string[];
  window: string;
  change: number | null;
  turnover: number | null;
  amount: number | null;
  net: number | null;
  buy: number | null;
  sell: number | null;
  hits: number;
  repeat: string[];
  watch: boolean;
  follow: boolean;
  kinds: string[];
  seats: Seat[];
  gains: (number | null)[];
};
export type Radar = {
  day: string;
  days?: string[];
  coverage: Record<string, { days: number; count: number }>;
  rows: Listing[];
  picks: { name?: string | null; symbol: string; score: number | null; edition: string }[];
};
export const money = (n: number | null) =>
  n == null
    ? "—"
    : Math.abs(n) >= 1e8
      ? (n / 1e8).toFixed(2) + "亿"
      : (n / 1e4).toFixed(1) + "万";
export const pct = (n: number | null) =>
  n == null ? "—" : (n * 100).toFixed(2) + "%";
export const label = (r: Listing) =>
  [r.name || "名称缺失", r.symbol].filter(Boolean).join(" ");
/** 仅对明确披露的单日净额求和。 */
export function net(rows: Listing[]) {
  const known = rows.filter((r) => r.net != null);
  return known.length ? known.reduce((s, r) => s + r.net!, 0) : null;
}
