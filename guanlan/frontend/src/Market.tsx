import { useId, useState } from "react";
import {
  Alert,
  Button,
  Drawer,
  Space,
  Statistic,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import {
  ExportOutlined,
  LineChartOutlined,
  ReloadOutlined,
} from "@ant-design/icons";
import {
  PageContainer,
  ProCard,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import { useQuery } from "@tanstack/react-query";
import { providerName } from "./providers";
import type { Bar, MarketSummary, PriceColorScheme, Quote } from "./types";

export interface MarketProps {
  read: <T = unknown>(path: string) => Promise<T | null>;
  primaryColor?: string;
  colorScheme?: PriceColorScheme;
  onOpenStockTab?: (quote: Quote) => void;
}

export function formatPrice(n: number | null | undefined, currency: string | null | undefined): string {
  return n == null ? "—" : Number(n).toFixed(currency === "HKD" ? 3 : 2);
}

export function formatRatioPct(n: number | null | undefined, signed = false): string {
  if (n == null || !Number.isFinite(Number(n))) return "—";
  const pct = Number(n) * 100;
  return `${signed && pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
}

export function formatCompactNumber(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(Number(n))) return "—";
  const val = Number(n);
  const abs = Math.abs(val);
  if (abs >= 1e8) return `${(val / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(val / 1e4).toFixed(2)}万`;
  return val.toLocaleString();
}

/** 统一日线明细表，展示开高低收、昨收、涨跌额/幅、振幅、成交量、成交额与换手率。 */
export function DailyBarsTable({
  bars,
  currency,
  colorScheme = "cn",
}: {
  bars: Bar[];
  currency?: string | null;
  colorScheme?: PriceColorScheme;
}) {
  const upColor = colorScheme === "cn" ? "#cf1322" : "#13855f";
  const downColor = colorScheme === "cn" ? "#13855f" : "#cf1322";
  const signColor = (v: number | null | undefined) =>
    v == null ? undefined : Number(v) > 0 ? upColor : Number(v) < 0 ? downColor : undefined;

  return (
    <Table<Bar>
      size="small"
      rowKey="day"
      scroll={{ x: "max-content" }}
      dataSource={bars}
      pagination={{ pageSize: 10, showSizeChanger: false }}
      columns={[
        {
          title: "交易日",
          dataIndex: "day",
          fixed: "left",
          width: 108,
          render: (v: string) => <span className="gl-tabular">{v}</span>,
        },
        {
          title: "来源",
          dataIndex: "provider",
          width: 96,
          render: providerName,
        },
        ...(["opening", "high", "low", "closing", "previous_close"] as const).map(
          (k, i) => ({
            title: ["开盘", "最高", "最低", "收盘", "昨收"][i],
            align: "right" as const,
            dataIndex: k,
            width: 84,
            render: (v: number | null | undefined) => (
              <span className="gl-tabular">{formatPrice(v, currency)}</span>
            ),
          }),
        ),
        {
          title: "涨跌额",
          dataIndex: "change",
          align: "right",
          width: 84,
          render: (v: number | null | undefined) => (
            <span className="gl-tabular" style={{ color: signColor(v) }}>
              {v == null ? "—" : `${Number(v) > 0 ? "+" : ""}${formatPrice(v, currency)}`}
            </span>
          ),
        },
        {
          title: "涨跌幅",
          dataIndex: "change_pct",
          align: "right",
          width: 88,
          render: (v: number | null | undefined) => (
            <span className="gl-tabular" style={{ color: signColor(v), fontWeight: v != null ? 500 : undefined }}>
              {formatRatioPct(v, true)}
            </span>
          ),
        },
        {
          title: "振幅",
          dataIndex: "amplitude",
          align: "right",
          width: 80,
          render: (v: number | null | undefined) => (
            <span className="gl-tabular">{formatRatioPct(v)}</span>
          ),
        },
        {
          title: "成交量（股）",
          key: "volume",
          align: "right",
          width: 112,
          render: (_: unknown, r: Bar) => {
            const val = r.volume ?? r.raw_volume;
            return (
              <Tooltip
                title={
                  val != null
                    ? `${Number(val).toLocaleString()}${r.volume == null && r.volume_unit ? ` (${r.volume_unit})` : " 股"}`
                    : undefined
                }
              >
                <span className="gl-tabular">{formatCompactNumber(val)}</span>
              </Tooltip>
            );
          },
        },
        {
          title: "成交额",
          dataIndex: "amount",
          align: "right",
          width: 104,
          render: (v: number | null | undefined) => (
            <Tooltip title={v != null ? Number(v).toLocaleString() : undefined}>
              <span className="gl-tabular">{formatCompactNumber(v)}</span>
            </Tooltip>
          ),
        },
        {
          title: "换手率",
          dataIndex: "turnover",
          align: "right",
          width: 84,
          render: (v: number | null | undefined) => (
            <span className="gl-tabular">{formatRatioPct(v)}</span>
          ),
        },
      ]}
    />
  );
}

/**
 * 个股最近实收日线面板。
 * 横轴按实际入库记录排序，不为空缺交易日插值；既可在右侧抽屉查看，也可作为独立可关闭页签打开。
 */
export function StockHistoryPanel({
  symbol,
  currency,
  latestDay,
  read,
  primaryColor = "#087c72",
  colorScheme = "cn",
}: {
  symbol: string;
  currency?: string | null;
  latestDay?: string | null;
  read: MarketProps["read"];
  primaryColor?: string;
  colorScheme?: PriceColorScheme;
}) {
  const gradientId = useId();
  const { data, error, isFetching, refetch } = useQuery<Bar[] | null>({
    queryKey: ["market", symbol],
    queryFn: () => read<Bar[]>("market/" + symbol),
  });

  if (error) {
    return (
      <Alert
        message="日线读取失败，请重新打开或刷新"
        type="warning"
        showIcon
        action={
          <Button size="small" onClick={() => void refetch()}>
            重试
          </Button>
        }
      />
    );
  }
  if (!data?.length) {
    return (
      <Typography.Paragraph type="secondary">
        {data ? "暂无记录" : "正在读取…"}
      </Typography.Paragraph>
    );
  }

  const bars = [...data].reverse();
  const resolvedCurrency = currency ?? data[0].currency ?? null;
  const values = bars.map((b) => Number(b.closing));
  const max = Math.max(...values);
  const min = Math.min(...values);
  const firstClose = values[0];
  const lastClose = values[values.length - 1];
  const diff = lastClose - firstClose;
  const pct = firstClose > 0 ? (diff / firstClose) * 100 : 0;

  const upColor = colorScheme === "cn" ? "#cf1322" : "#13855f";
  const downColor = colorScheme === "cn" ? "#13855f" : "#cf1322";
  const trendColor =
    diff > 0 ? upColor : diff < 0 ? downColor : primaryColor;

  const coordList = values.map((v, i) => [
    10 + (i * 480) / Math.max(1, values.length - 1),
    max === min ? 80 : 144 - ((v - min) * 128) / (max - min),
  ]);
  const points = coordList.map((pt) => pt.join(",")).join(" ");
  const areaPath =
    coordList.length > 1
      ? `M ${coordList[0][0]},148 L ` +
        coordList.map((pt) => `${pt[0]},${pt[1]}`).join(" L ") +
        ` L ${coordList[coordList.length - 1][0]},148 Z`
      : "";

  return (
    <Space direction="vertical" size={14} style={{ width: "100%" }}>
      <div className="gl-history-summary">
        <Typography.Text type="secondary">
          {[...new Set(bars.map((b) => providerName(b.provider)))].join("、")} ·{" "}
          {resolvedCurrency ?? "—"} · 不复权 · 最近 {bars.length} 条收盘价
        </Typography.Text>
        <Button
          size="small"
          type="text"
          icon={<ReloadOutlined spin={isFetching} />}
          onClick={() => void refetch()}
        >
          刷新
        </Button>
      </div>

      <div className="gl-history-metrics">
        <div>
          <small>最新收盘</small>
          <strong className="gl-tabular">
            {formatPrice(lastClose, resolvedCurrency)}
          </strong>
        </div>
        <div>
          <small>窗口涨跌</small>
          <strong className="gl-tabular" style={{ color: trendColor }}>
            {diff > 0 ? "+" : ""}
            {pct.toFixed(2)}%
          </strong>
        </div>
        <div>
          <small>窗口最高 / 最低</small>
          <strong className="gl-tabular">
            {formatPrice(max, resolvedCurrency)} /{" "}
            {formatPrice(min, resolvedCurrency)}
          </strong>
        </div>
      </div>

      <div className="gl-chart-box">
        <svg
          viewBox="0 0 500 160"
          width="100%"
          role="img"
          aria-label="收盘价走势，详细数据见下表"
        >
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={trendColor} stopOpacity="0.22" />
              <stop offset="100%" stopColor={trendColor} stopOpacity="0.01" />
            </linearGradient>
          </defs>
          {[16, 80, 144].map((y) => (
            <path
              key={y}
              className="gl-chart-grid"
              d={"M10 " + y + "h480"}
            />
          ))}
          {areaPath && <path d={areaPath} fill={`url(#${gradientId})`} />}
          <polyline
            points={points}
            fill="none"
            stroke={trendColor}
            strokeWidth="2.4"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        </svg>
        <div className="gl-chart-axis">
          <small className="gl-tabular">{bars[0].day}</small>
          <small className="gl-tabular">
            {latestDay ?? bars[bars.length - 1].day}
          </small>
        </div>
      </div>

      <DailyBarsTable
        bars={data}
        currency={resolvedCurrency}
        colorScheme={colorScheme}
      />

      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        最新一条入库时间：{new Date(data[0].fetched_at).toLocaleString()}
      </Typography.Text>
    </Space>
  );
}

/** 独立可关闭的个股历史日线页签视图。 */
export function StockDetailPage({
  symbol,
  stockName,
  currency,
  latestDay,
  read,
  primaryColor,
  colorScheme,
  onBackToMarket,
}: {
  symbol: string;
  stockName?: string | null;
  currency?: string | null;
  latestDay?: string | null;
  read: MarketProps["read"];
  primaryColor?: string;
  colorScheme?: PriceColorScheme;
  onBackToMarket: () => void;
}) {
  return (
    <PageContainer
      title={stockName ? `${stockName}（${symbol}）` : symbol}
      subTitle="个股本地实收不复权日线独立视图；可在顶部多页签栏并排打开多只证券对比查看。"
      tags={currency ? <Tag>{currency}</Tag> : undefined}
      extra={[
        <Button key="back" onClick={onBackToMarket}>
          返回数据浏览
        </Button>,
      ]}
    >
      <ProCard bordered>
        <StockHistoryPanel
          symbol={symbol}
          currency={currency}
          latestDay={latestDay}
          read={read}
          primaryColor={primaryColor}
          colorScheme={colorScheme}
        />
      </ProCard>
    </PageContainer>
  );
}

/** 仅展示已授权清单的本地行情，切换页签不会启动外部联网采集。 */
export function Market({
  read,
  primaryColor = "#087c72",
  colorScheme = "cn",
  onOpenStockTab,
}: MarketProps) {
  const [selected, select] = useState<Quote | null>(null);
  const { data, error, isFetching, refetch } = useQuery<MarketSummary | null>({
    queryKey: ["market"],
    queryFn: () => read<MarketSummary>("market"),
  });

  const rows = data?.rows ?? [];
  const syncedRows = rows.filter((r) => r.bars > 0).length;
  const totalBars = rows.reduce((acc, r) => acc + r.bars, 0);

  const columns: ProColumns<Quote>[] = [
    {
      title: "证券",
      key: "security",
      width: 170,
      render: (_, q) => (
        <div>
          <Typography.Text strong>{q.name || "未同步"}</Typography.Text>
          <br />
          <Typography.Text type="secondary" className="gl-tabular">
            {q.symbol}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "最近收盘",
      key: "closing",
      align: "right",
      width: 140,
      render: (_, q) => (
        <div className="gl-tabular">
          <Typography.Text strong>
            {formatPrice(q.closing, q.currency)}
          </Typography.Text>
          <br />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {providerName(q.provider)}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "币种",
      dataIndex: "currency",
      width: 90,
      render: (_, q) => (q.currency ? <Tag>{q.currency}</Tag> : "—"),
    },
    {
      title: "实收起止日",
      key: "range",
      width: 220,
      render: (_, q) => (
        <span className="gl-tabular">
          {q.day ? `${q.first_day} 至 ${q.day}` : "—"}
        </span>
      ),
    },
    {
      title: "条数",
      dataIndex: "bars",
      align: "right",
      width: 90,
      render: (_, q) => <span className="gl-tabular">{q.bars}</span>,
    },
    {
      title: "最后核查",
      dataIndex: "checked_at",
      width: 180,
      render: (_, q) => (
        <span className="gl-tabular">
          {q.checked_at ? new Date(q.checked_at).toLocaleString() : "—"}
        </span>
      ),
    },
    {
      title: "明细",
      key: "detail",
      width: 165,
      align: "right",
      render: (_, q) => (
        <Space size={4}>
          <Button
            type="link"
            size="small"
            icon={<LineChartOutlined />}
            disabled={!q.bars}
            onClick={() => select(q)}
          >
            查看日线
          </Button>
          {onOpenStockTab && (
            <Tooltip title="在顶部多页签栏打开独立对比页签">
              <Button
                type="link"
                size="small"
                aria-label={`在新页签打开 ${q.symbol}`}
                icon={<ExportOutlined />}
                disabled={!q.bars}
                onClick={() => onOpenStockTab(q)}
              />
            </Tooltip>
          )}
        </Space>
      ),
    },
  ];

  return (
    <>
      <div className="gl-stats-grid gl-stats-grid-3">
        <ProCard bordered>
          <Statistic
            title="授权范围内标的"
            value={rows.length}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="已有本地日线标的"
            value={syncedRows}
            suffix={`/ ${rows.length}`}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic title="本地不复权日线" value={totalBars} suffix="条" />
        </ProCard>
      </div>

      {error ? (
        <Alert type="warning" showIcon message="行情读取失败" />
      ) : (
        <ProTable<Quote>
          headerTitle="日线汇总"
          rowKey="symbol"
          search={false}
          loading={isFetching}
          dataSource={rows}
          columns={columns}
          scroll={{ x: 820 }}
          pagination={
            rows.length > 15
              ? { pageSize: 15, showSizeChanger: true }
              : false
          }
          options={{
            reload: () => void refetch(),
            density: true,
            setting: true,
          }}
          locale={{ emptyText: "前往「采集管理 → 计划任务」配置日线同步范围" }}
        />
      )}

      <Drawer
        width="min(640px, 100vw)"
        open={Boolean(selected)}
        title={
          selected
            ? `${selected.symbol} · ${selected.name ?? "未命名证券"}`
            : ""
        }
        onClose={() => select(null)}
        extra={
          selected &&
          onOpenStockTab && (
            <Button
              size="small"
              icon={<ExportOutlined />}
              onClick={() => {
                const target = selected;
                select(null);
                onOpenStockTab(target);
              }}
            >
              在独立页签打开
            </Button>
          )
        }
      >
        {selected && (
          <StockHistoryPanel
            symbol={selected.symbol}
            currency={selected.currency}
            latestDay={selected.day}
            read={read}
            primaryColor={primaryColor}
            colorScheme={colorScheme}
          />
        )}
      </Drawer>
    </>
  );
}
