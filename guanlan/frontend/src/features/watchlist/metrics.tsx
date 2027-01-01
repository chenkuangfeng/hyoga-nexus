import type { ProColumns } from "@ant-design/pro-components";
import { Tooltip } from "antd";
import { formatCompactNumber } from "../../Market";
import type { WatchlistItem } from "../../types";

type Metric =
  | "volume_ratio"
  | "market_cap"
  | "float_cap"
  | "pe_ttm"
  | "pb"
  | "revenue"
  | "net_income";

/** 财务金额保留报表币种，不能直接套用股票交易币种。 */
function metric(key: Metric, title: string): ProColumns<WatchlistItem> {
  const report = key === "revenue" || key === "net_income";
  const amount = report || key === "market_cap" || key === "float_cap";
  return {
    title,
    dataIndex: key,
    align: "right",
    width: amount ? 90 : key === "pe_ttm" ? 88 : 70,
    tooltip: key === "pe_ttm" ? "滚动市盈率（TTM）" : undefined,
    sorter: (a, b) => Number(a[key] ?? -Infinity) - Number(b[key] ?? -Infinity),
    render: (_, item) => {
      const raw = item[key];
      if (raw == null || !Number.isFinite(Number(raw))) return "—";
      const value = Number(raw);
      if (!amount) return value.toFixed(2);
      const currency = report ? item.report_currency : item.currency;
      const period = report ? [item.report_period || "报告期未知"] : [];
      const detail = [
        ...period,
        value.toLocaleString(),
        currency === "CNY" ? "人民币" : currency || "币种未知",
      ].join(" · ");
      return (
        <Tooltip title={detail}>
          <span>
            {formatCompactNumber(value)}
            {report && currency && currency !== "CNY" ? " " + currency : ""}
          </span>
        </Tooltip>
      );
    },
  };
}

/** 保持单行，多个板块可悬停或点按查看完整名单。 */
function boards(
  key: "industries" | "concepts",
  title: string,
): ProColumns<WatchlistItem> {
  return {
    title,
    key,
    width: 108,
    render: (_, item) => {
      const names = item[key] ?? [];
      if (!names.length) return "—";
      return (
        <Tooltip title={names.join("、")} trigger={["hover", "click", "focus"]}>
          <span className="gl-watchlist-board" tabIndex={0}>
            {names[0]}
            {names.length > 1 && " +" + (names.length - 1)}
          </span>
        </Tooltip>
      );
    },
  };
}

export const volumeRatio = metric("volume_ratio", "量比");
export const researchColumns = [
  metric("market_cap", "总市值"),
  metric("float_cap", "流通市值"),
  metric("pe_ttm", "市盈率"),
  metric("pb", "市净率"),
  metric("revenue", "营收"),
  metric("net_income", "净利润"),
  boards("industries", "行业板块"),
  boards("concepts", "概念板块"),
];
