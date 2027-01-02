import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
export type Seat = {
  name: string;
  code: string | null;
  symbol: string;
  net: number;
  buy: number;
  sell: number;
  day: string;
  label: string | null;
  reasons: string[];
  evidence?: string;
  theme?: string;
  stock_name?: string | null;
  streak?: number;
  turnover?: number;
  cap?: number;
};
export type RecordSeat = Omit<Seat, "buy" | "sell" | "net"> & {
  buy: number | null;
  sell: number | null;
  net: number | null;
};
export type SeatPerformance = {
  period: number;
  eligible: number;
  samples: number;
  positive: number | null;
  mean: number | null;
  median: number | null;
};
export type InstitutionStock = {
  symbol: string;
  name: string | null;
  active: number;
  day: string;
  buy_days: number;
  sell_days: number;
};
export type Profile = {
  automatic?: boolean;
  evidence?: string;
  recent?: { symbol: string; name: string | null; day: string; net: number | null }[];
  performance?: SeatPerformance[];
  code: string;
  name: string;
  label: string | null;
  day: string;
  active: number;
  stocks: number;
  count: number;
  known: number;
  buys: number;
  styles: string[];
  boards: number;
  direction: string;
  score: number;
};
export type Data = {
  institutions?: InstitutionStock[];
  profiles?: Profile[];
  partial?: RecordSeat[];
  days?: number;
  stocks?: {
    symbol: string;
    name: string | null;
    industry: string | null;
    change: number | null;
  }[];
  day: string;
  start: string;
  latest_trade: string;
  latest?: string;
  seats?: Seat[];
  pool_days?: number;
  rankings?: {
    code: string | null;
    event: string;
    interval: boolean;
    symbol: string;
    reason: string;
    side: "buy" | "sell";
    rank: number;
    name: string | null;
    buy: number | null;
    sell: number | null;
  }[];
  breadth?: {
    stamp: string;
    up: number;
    down: number;
    limit_up: number;
    limit_down: number;
    amount: number;
    universe_id: string;
  }[];
  hot?: {
    industry: string;
    reason: string;
    pool: string;
    security_id: string;
    streak: number;
  }[];
  boards?: { subject: string; amount: number; closing: number | null }[];
  flows?: { security_id: string; bucket: string; net: number }[];
  indexes?: {
    stamp: string;
    index_id: string;
    name: string;
    close: number;
    prev_close: number;
    amount: number;
  }[];
  funds?: {
    stamp: string;
    record_id: string;
    fund_name: string;
    delta?: number;
    since?: string;
    shares: number;
  }[];
  member_coverage?: "complete" | "partial" | "conflict" | "empty";
  members?: {
    name: string | null;
    record_id: string;
    business_date: string;
    method?: string;
    board_code?: string;
  }[];
  holders?: {
    announced: string;
    holder: string;
    security_id: string;
    shares: number;
    report_period: string;
    change: number;
  }[];
};
/** 每组图表独立缓存，保持日期、市场、窗口与对象一致。 */
export function usePanel(
  section: string,
  market: string,
  day: string,
  window: number,
  active: boolean,
  subject = "",
) {
  const params = new URLSearchParams({
    section,
    market,
    window: String(window),
    subject,
    ...(day ? { day } : {}),
  });
  return useQuery({
    queryKey: ["workbench", "overview", params.toString()],
    enabled: active,
    queryFn: () => request<Data>("overview?" + params),
    staleTime: 60000,
  });
}
