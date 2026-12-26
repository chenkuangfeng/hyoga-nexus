import { providerName } from "./providers";
import { useState } from "react";
import { Button, Drawer, Switch, Table, Tag, Alert } from "antd";
import { SyncOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";

type Quote = {
  provider: string | null;
  symbol: string;
  name: string | null;
  day: string | null;
  first_day: string | null;
  bars: number;
  closing: number | null;
  currency: string | null;
  checked_at: string | null;
};
type Bar = {
  provider: string;
  day: string;
  opening: number;
  closing: number;
  high: number;
  low: number;
  fetched_at: string;
};
type Props = {
  read: (path: string) => Promise<any>;
  send: (path: string, body?: unknown, method?: string) => void;
  busy: boolean;
};

function price(n: number | null, currency: string | null) {
  return n == null ? "—" : Number(n).toFixed(currency === "HKD" ? 3 : 2);
}

/** 最近实收日线，横轴按记录排序，不为空缺交易日插值。 */
function History({ quote, read }: { quote: Quote; read: Props["read"] }) {
  const { data, error } = useQuery<Bar[]>({
    queryKey: ["market", quote.symbol],
    queryFn: () => read("market/" + quote.symbol),
  });
  if (error) return <Alert message="日线读取失败，请重新打开" type="warning" />;
  if (!data?.length) return <p>{data ? "暂无记录" : "正在读取…"}</p>;
  const bars = [...data].reverse();
  const values = bars.map((b) => Number(b.closing));
  const max = Math.max(...values),
    min = Math.min(...values);
  const points = values
    .map((v, i) =>
      [
        10 + (i * 480) / Math.max(1, values.length - 1),
        max === min ? 80 : 144 - ((v - min) * 128) / (max - min),
      ].join(","),
    )
    .join(" ");
  return (
    <>
      <p>
        {[...new Set(bars.map((b) => providerName(b.provider)))].join("、")} ·{" "}
        {quote.currency} · 不复权 · 最近 {bars.length} 条收盘价
      </p>
      <svg
        viewBox="0 0 500 160"
        width="100%"
        role="img"
        aria-label="收盘价走势，详细数据见下表"
      >
        {[16, 80, 144].map((y) => (
          <path key={y} stroke="#dae6e9" d={"M10 " + y + "h480"} />
        ))}
        <polyline
          points={points}
          fill="none"
          stroke="#087c72"
          strokeWidth="2.5"
        />
      </svg>
      <header>
        <small>{bars[0].day}</small>
        <small>{quote.day}</small>
      </header>
      <Table
        size="small"
        rowKey="day"
        scroll={{ x: 560 }}
        dataSource={data}
        pagination={{ pageSize: 10, showSizeChanger: false }}
        columns={[
          { title: "日期", dataIndex: "day" },
          { title: "来源", dataIndex: "provider", render: providerName },
          ...(["opening", "high", "low", "closing"] as const).map((k, i) => ({
            title: ["开盘", "最高", "最低", "收盘"][i],
            align: "right" as const,
            dataIndex: k,
            render: (v: number) => price(v, quote.currency),
          })),
        ]}
      />
      <p>最新一条入库时间：{new Date(data[0].fetched_at).toLocaleString()}</p>
    </>
  );
}

/** 仅展示已授权清单的本地行情，切换页面不会启动外部采集。 */
export function Market({ read, send, busy }: Props) {
  const [selected, select] = useState<Quote | null>(null);
  const { data, error, isFetching, refetch } = useQuery<{
    rows: Quote[];
    automatic: boolean;
  }>({ queryKey: ["market"], queryFn: () => read("market") });
  return (
    <section>
      <header>
        <h2>清单日线</h2>
        <Button
          type="primary"
          icon={<SyncOutlined />}
          disabled={!data?.rows.length}
          loading={busy}
          onClick={() => send("daily-sync")}
        >
          同步日线
        </Button>
      </header>
      <p>
        不复权日线。仅同步清单内股票，显示实际记录范围，尚未核验交易日缺口。
      </p>
      <header>
        <label>
          每日 18:00 后自动同步　
          <Switch
            aria-label="自动同步日线"
            checked={data?.automatic ?? false}
            disabled={!data || busy}
            onChange={(v) => send("daily-sync?enabled=" + v, undefined, "PUT")}
          />
        </label>
        <Button loading={isFetching} onClick={() => refetch()}>
          刷新本地记录
        </Button>
      </header>
      {error ? (
        <Alert type="warning" message="行情读取失败" />
      ) : (
        <Table
          style={{ marginTop: 18, fontVariantNumeric: "tabular-nums" }}
          scroll={{ x: 780 }}
          rowKey="symbol"
          dataSource={data?.rows}
          locale={{ emptyText: "请先在股票清单中添加证券" }}
          columns={[
            {
              title: "证券",
              render: (_, q) => (
                <div>
                  {q.name || "未同步"}
                  <br />
                  <small>{q.symbol}</small>
                </div>
              ),
            },
            {
              title: "最近收盘",
              align: "right",
              render: (_, q) => (
                <div>
                  {price(q.closing, q.currency)}
                  <br />
                  <small>{providerName(q.provider)}</small>
                </div>
              ),
            },
            {
              title: "币种",
              render: (_, q) => (q.currency ? <Tag>{q.currency}</Tag> : "—"),
            },
            {
              title: "实收起止日",
              render: (_, q) => (q.day ? q.first_day + " 至 " + q.day : "—"),
            },
            { title: "条数", dataIndex: "bars" },
            {
              title: "最后核查",
              render: (_, q) =>
                q.checked_at ? new Date(q.checked_at).toLocaleString() : "—",
            },
            {
              title: "明细",
              render: (_, q) => (
                <Button
                  type="link"
                  disabled={!q.bars}
                  onClick={() => select(q)}
                >
                  查看日线
                </Button>
              ),
            },
          ]}
        />
      )}
      <Drawer
        width={640}
        open={!!selected}
        title={selected?.symbol + " · " + selected?.name}
        onClose={() => select(null)}
      >
        {selected && <History quote={selected} read={read} />}
      </Drawer>
    </section>
  );
}
