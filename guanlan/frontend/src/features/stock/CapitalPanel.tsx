import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
import { useState, type ReactNode } from "react";
import { Button, DatePicker, Empty, Alert, Spin } from "antd";
import type { Dayjs } from "dayjs";
import type { CollectedFact, StockOverview } from "../../types";
import { FactChart } from "../../pages/TrendPanel";
import { numeric } from "../../pages/trend";
import { Sections, ViewChoice } from "./Sections";

const groups = ["资金分档", "两融", "南向持股", "大宗交易"];
/** 截止日含当日。取同组最近 N 个不同业务日，同日交易和通道不互相挤占名额。 */
export function CapitalPanel({
  symbol,
  flows,
  details,
  onSchedule,
}: {
  symbol: string;
  flows: StockOverview["flows"];
  details: (name: string, rows: CollectedFact[]) => ReactNode;
  onSchedule: () => void;
}) {
  const [choice, setChoice] = useState<string>();
  const [windowSize, setWindowSize] = useState("5");
  const [end, setEnd] = useState<Dayjs | null>(null);
  const available = groups.filter((k) => flows[k]?.length);
  const active = choice && available.includes(choice) ? choice : available[0];
  const until = end?.format("YYYY-MM-DD");
  const query = useQuery({
    queryKey: ["stock-overview", symbol, "capital", active, windowSize, until],
    enabled: !!active,
    queryFn: () =>
      request<CollectedFact[]>(
        `analysis/stocks/${encodeURIComponent(symbol)}/capital?${new URLSearchParams({ dataset: active, days: windowSize, ...(until ? { until } : {}) })}`,
      ),
  });
  if (!active)
    return (
      <Empty description="暂无本地资金数据">
        <Button onClick={onSchedule}>查看计划任务</Button>
      </Empty>
    );
  const rows = query.data ?? [];
  const start = rows[rows.length - 1]?.business_date;
  const content = (
    <>
      <div className="stock-controls">
        <ViewChoice
          label="资金观察期"
          activeKey={windowSize}
          onChange={setWindowSize}
          items={["5", "10", "20", "60"].map((key) => ({
            key,
            label: "近 " + key + " 日",
          }))}
        />
        <DatePicker
          aria-label="资金截止日"
          placeholder="截止日 · 最新"
          value={end}
          onChange={setEnd}
        />
        {rows.length > 0 && (
          <small>
            {start} — {rows[0].business_date} · {rows.length} 条
          </small>
        )}
      </div>
      {query.isLoading ? (
        <Spin />
      ) : query.isError ? (
        <Alert
          type="error"
          message="资金记录读取失败"
          action={<Button onClick={() => query.refetch()}>重试</Button>}
        />
      ) : rows.length ? (
        <>
          <CapitalCharts flows={{ [active]: rows }} />
          {details(active, rows)}
        </>
      ) : (
        <Empty description="截止日前没有该组记录">
          <Button onClick={() => setEnd(null)}>回到最新</Button>
        </Empty>
      )}
    </>
  );
  return (
    <Sections
      label="资金分类"
      active={active}
      onChange={setChoice}
      items={available.map((key) => ({
        key,
        label:
          key === "资金分档" ? "主力与分档" : key === "两融" ? "融资融券" : key,
        children: key === active ? content : null,
      }))}
    />
  );
}

/** 已按业务日筛选并倒序排列，展示各指标有效观测，保留逐笔与通道口径。 */
function CapitalCharts({ flows }: { flows: StockOverview["flows"] }) {
  const charts: React.ReactElement[] = [];
  function add(
    rows: CollectedFact[],
    field: string,
    title: string,
    ratio = false,
  ) {
    const recent = rows.filter((r) => numeric(r.body[field]) != null);
    if (recent.length) {
      charts.push(
        <FactChart
          key={title}
          title={title}
          rows={recent}
          field={field}
          ratio={ratio}
          compactDate
        />,
      );
    }
  }
  for (const name of ["主力", "超大单", "大单", "中单", "小单"]) {
    const rows = (flows.资金分档 ?? []).filter((r) => r.body.bucket === name);
    if (rows.some((r) => numeric(r.body.net) != null)) {
      add(rows, "net", name + "净流入（元）");
    } else {
      add(rows, "net_ratio", name + "净占比", true);
    }
  }
  const margin = flows.两融 ?? [];
  add(margin, "total", "两融余额（元）");
  add(margin, "margin_balance", "融资余额（元）");
  add(margin, "margin_buy", "融资买入（元）");
  add(margin, "short_balance", "融券余量（股）");
  add(margin, "short_sale", "融券卖出（股）");
  const south = flows.南向持股 ?? [];
  for (const channel of new Set(south.map((r) => r.body.channel))) {
    const rows = south.filter((r) => r.body.channel === channel);
    const suffix =
      channel && channel !== "SOUTH" ? " · " + String(channel) : "";
    add(rows, "holding", "南向持股（股）" + suffix);
    add(rows, "ratio", "南向持股占比" + suffix, true);
  }
  const trades = flows.大宗交易 ?? [];
  add(trades, "amount", "大宗交易单笔成交额（元）");
  add(trades, "shares", "大宗交易单笔成交量（股）");
  add(trades, "price", "大宗交易成交价（元/股）");
  return charts.length ? (
    <div className="gl-charts gl-capital">{charts}</div>
  ) : (
    <Alert
      type="info"
      showIcon
      message="本地资金记录缺少可绘图的数值，请核对下方明细。"
    />
  );
}
