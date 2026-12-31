import type { RecordSeat } from "../overview/data";
/** 仅在当前工作台内传递点击来源，席位与金额始终重新读取。 */
export type Origin = {
  market: string;
  code: string | null;
  day: string;
  end: string;
  window: number;
  search: string;
  mode: string;
  side: string;
};
export const origins = new Map<string, Origin>();
export function visitStock(
  row: RecordSeat,
  filters: Omit<Origin, "day" | "code">,
) {
  origins.set(row.symbol, { ...filters, day: row.day, code: row.code });
  location.hash = "/market/" + row.symbol;
}
export let returning: Origin | undefined;
export function visitProfile(source: Origin) {
  returning = source;
  location.hash = "/hot-money/profiles";
}
export function clearReturn() {
  returning = undefined;
}
