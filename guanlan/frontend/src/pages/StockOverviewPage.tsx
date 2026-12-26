import { useId, useMemo, useState } from "react";
import {
  Alert,
  App,
  Button,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import {
  ArrowLeftOutlined,
  EditOutlined,
  LinkOutlined,
  PlusOutlined,
  ReloadOutlined,
  ScheduleOutlined,
} from "@ant-design/icons";
import { PageContainer, ProCard } from "@ant-design/pro-components";
import { useMutation, useQuery } from "@tanstack/react-query";
import { queryClient, request } from "../api";
import { useCatalog } from "../collection";
import { formatPrice } from "../Market";
import { providerName } from "../providers";
import type {
  Bar,
  CollectedFact,
  PriceColorScheme,
  StockOverview,
  WatchlistResponse,
} from "../types";

const MARKET_NAMES: Record<string, string> = {
  SH: "沪市",
  SZ: "深市",
  BJ: "北交所",
  HK: "港股",
};

const displayVal = (v: unknown) =>
  v == null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);

function FactSection({
  title,
  dataset,
  rows,
  fields,
  providerNames,
  onGoToSchedules,
}: {
  title: string;
  dataset: string;
  rows: CollectedFact[];
  fields: Record<string, [string, string, string]>;
  providerNames: Record<string, string>;
  onGoToSchedules: () => void;
}) {
  if (!rows.length) {
    return (
      <ProCard title={title} bordered size="small">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={`暂未抓取「${dataset}」数据`}
        >
          <Button size="small" icon={<ScheduleOutlined />} onClick={onGoToSchedules}>
            前往计划任务开启采集
          </Button>
        </Empty>
      </ProCard>
    );
  }

  const fieldKeys = Object.keys(fields).filter(
    (k) =>
      k !== "security_id" &&
      k !== "exchange" &&
      rows.some((r) => r.body[k] != null),
  );
  const visibleKeys =
    fieldKeys.length > 0
      ? fieldKeys.slice(0, 8)
      : Object.keys(rows[0].body)
          .filter((k) => k !== "security_id" && k !== "exchange")
          .slice(0, 8);

  return (
    <ProCard
      title={
        <Space size={8}>
          <span>{title}</span>
          <Tag>{rows.length} 条</Tag>
        </Space>
      }
      bordered
      size="small"
    >
      <Table<CollectedFact>
        size="small"
        rowKey="id"
        dataSource={rows}
        scroll={{ x: "max-content" }}
        pagination={rows.length > 8 ? { pageSize: 8, showSizeChanger: false } : false}
        columns={[
          {
            title: "业务日期",
            dataIndex: "business_date",
            width: 112,
            render: (v: string) => <span className="gl-tabular">{v}</span>,
          },
          ...visibleKeys.map((k) => ({
            title: fields[k]?.[0] ?? k,
            key: k,
            render: (_: unknown, r: CollectedFact) => {
              const raw = r.body[k];
              if (
                typeof raw === "string" &&
                /^https?:\/\//i.test(raw)
              ) {
                return (
                  <a href={raw} target="_blank" rel="noreferrer">
                    <LinkOutlined /> 查看原文
                  </a>
                );
              }
              return (
                <Typography.Text
                  ellipsis={{ tooltip: true }}
                  style={{ maxWidth: 220 }}
                  className="gl-tabular"
                >
                  {displayVal(raw)}
                </Typography.Text>
              );
            },
          })),
          {
            title: "来源",
            width: 96,
            render: (_: unknown, r: CollectedFact) =>
              providerNames[r.provider] ?? providerName(r.provider),
          },
        ]}
      />
    </ProCard>
  );
}

/**
 * 个股综合总览页（「我的分析」点击个股打开的独立可关闭页签）。
 * 基于本地已抓取的全部数据集动态汇聚展示行情走势、快照估值、资金榜单、财报摘要与股东事件，不填充演示数据。
 */
export function StockOverviewPage({
  symbol,
  stockName,
  primaryColor = "#087c72",
  colorScheme = "cn",
  onBackToWatchlist,
  onGoToSchedules,
  onWatchlistMutated,
}: {
  symbol: string;
  stockName?: string | null;
  primaryColor?: string;
  colorScheme?: PriceColorScheme;
  onBackToWatchlist: () => void;
  onGoToSchedules: () => void;
  onWatchlistMutated: () => void;
}) {
  const gradientId = useId();
  const { message } = App.useApp();
  const [editOpen, setEditOpen] = useState(false);
  const [editName, setEditName] = useState("");
  const [editGroupIds, setEditGroupIds] = useState<number[]>([]);
  const [editNote, setEditNote] = useState("");

  const { data: catalog } = useCatalog(true);
  const { data: watchlist } = useQuery<WatchlistResponse | null>({
    queryKey: ["watchlist"],
    queryFn: () => request<WatchlistResponse>("watchlist"),
  });
  const { data, isPending, isFetching, error, refetch } =
    useQuery<StockOverview | null>({
      queryKey: ["stock-overview", symbol],
      queryFn: () =>
        request<StockOverview>(`analysis/stocks/${encodeURIComponent(symbol)}`),
    });

  const saveMetaMutation = useMutation({
    mutationFn: (payload: { name: string; group_ids: number[]; note: string }) =>
      request(`watchlist/items/${encodeURIComponent(symbol)}`, "PATCH", payload),
    onSuccess: () => {
      message.success("已更新自选分组与备注");
      setEditOpen(false);
      void refetch();
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      onWatchlistMutated();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const addWatchlistMutation = useMutation({
    mutationFn: () =>
      request("watchlist/items", "POST", { symbols: [symbol], group_ids: [], note: "" }),
    onSuccess: () => {
      message.success("已加入我的自选并纳入数据采集");
      void refetch();
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      onWatchlistMutated();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const upColor = colorScheme === "cn" ? "#cf1322" : "#13855f";
  const downColor = colorScheme === "cn" ? "#13855f" : "#cf1322";

  const chartData = useMemo(() => {
    const bars = data?.daily.bars ?? [];
    if (!bars.length) return null;
    const ordered = [...bars].reverse();
    const values = ordered.map((b) => Number(b.closing));
    const max = Math.max(...values);
    const min = Math.min(...values);
    const diff = values[values.length - 1] - values[0];
    const pct = values[0] > 0 ? (diff / values[0]) * 100 : 0;
    const trendColor = diff > 0 ? upColor : diff < 0 ? downColor : primaryColor;
    const coords = values.map((v, i) => [
      10 + (i * 480) / Math.max(1, values.length - 1),
      max === min ? 80 : 144 - ((v - min) * 128) / (max - min),
    ]);
    const points = coords.map((pt) => pt.join(",")).join(" ");
    const areaPath =
      coords.length > 1
        ? `M ${coords[0][0]},148 L ` +
          coords.map((pt) => `${pt[0]},${pt[1]}`).join(" L ") +
          ` L ${coords[coords.length - 1][0]},148 Z`
        : "";
    return { ordered, max, min, diff, pct, trendColor, points, areaPath };
  }, [data, upColor, downColor, primaryColor]);

  if (isPending) {
    return (
      <PageContainer title={stockName ? `${stockName}（${symbol}）` : symbol}>
        <div style={{ padding: 48, textAlign: "center" }}>
          <Spin size="large" />
        </div>
      </PageContainer>
    );
  }

  if (error || !data) {
    return (
      <PageContainer
        title={stockName ? `${stockName}（${symbol}）` : symbol}
        extra={[
          <Button key="back" icon={<ArrowLeftOutlined />} onClick={onBackToWatchlist}>
            返回我的自选
          </Button>,
        ]}
      >
        <Alert
          type="warning"
          showIcon
          message="无法读取该股票总览数据"
          description="请确认该股票已加入「我的自选」，或点击重试。"
          action={
            <Space>
              <Button size="small" onClick={() => void refetch()}>
                重试
              </Button>
              <Button
                size="small"
                type="primary"
                loading={addWatchlistMutation.isPending}
                onClick={() => addWatchlistMutation.mutate()}
              >
                加入我的自选
              </Button>
            </Space>
          }
        />
      </PageContainer>
    );
  }

  const { item, daily, snapshot, valuation, flows, reports, events, coverage } = data;
  const resolvedName = item.name || stockName || symbol;
  const coveredCount = coverage.filter((c) => c.count > 0).length;
  const latestVal = valuation[0]?.body;
  const pct = daily.summary.change_pct;
  const pctColor =
    pct == null ? undefined : pct > 0 ? upColor : pct < 0 ? downColor : undefined;
  const providerNames = catalog?.names ?? {};
  const fieldsMap = catalog?.fields ?? {};

  const openEditDrawer = () => {
    setEditName(item.name);
    setEditGroupIds(item.group_ids);
    setEditNote(item.note);
    setEditOpen(true);
  };

  return (
    <PageContainer
      title={resolvedName === symbol ? symbol : `${resolvedName}（${symbol}）`}
      subTitle={
        item.note
          ? `备注：${item.note}`
          : "基于已抓取本地数据的个股综合情况（行情、估值、资金榜单、财报与事件）。"
      }
      tags={
        <Space size={6} wrap>
          <Tag color="blue">{MARKET_NAMES[item.market] ?? item.market}</Tag>
          <Tag>{daily.summary.currency}</Tag>
          {item.groups.map((g) => (
            <Tag key={g.id} color="geekblue">
              {g.name}
            </Tag>
          ))}
        </Space>
      }
      extra={[
        <Button
          key="refresh"
          icon={<ReloadOutlined spin={isFetching} />}
          onClick={() => void refetch()}
        >
          刷新
        </Button>,
        item.in_watchlist ? (
          <Button key="edit" icon={<EditOutlined />} onClick={openEditDrawer}>
            分组与备注
          </Button>
        ) : (
          <Button
            key="add"
            type="primary"
            icon={<PlusOutlined />}
            loading={addWatchlistMutation.isPending}
            onClick={() => addWatchlistMutation.mutate()}
          >
            加入我的自选
          </Button>
        ),
        <Button key="schedules" icon={<ScheduleOutlined />} onClick={onGoToSchedules}>
          计划任务
        </Button>,
        <Button key="back" icon={<ArrowLeftOutlined />} onClick={onBackToWatchlist}>
          返回我的自选
        </Button>,
      ]}
    >
      <div className="gl-stats-grid">
        <ProCard bordered>
          <Statistic
            title="最新收盘价"
            value={
              daily.summary.latest_close != null
                ? formatPrice(daily.summary.latest_close, daily.summary.currency)
                : "—"
            }
            suffix={
              pct != null ? (
                <span style={{ fontSize: 13, fontWeight: 600, color: pctColor }}>
                  {pct > 0 ? "+" : ""}
                  {pct.toFixed(2)}%
                </span>
              ) : undefined
            }
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {daily.summary.latest_day
              ? `交易日 ${daily.summary.latest_day}`
              : "尚未抓取日线"}
          </Typography.Text>
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="近 90 条最高 / 最低"
            value={
              daily.summary.high_90 != null
                ? `${formatPrice(daily.summary.high_90, daily.summary.currency)} / ${formatPrice(daily.summary.low_90, daily.summary.currency)}`
                : "—"
            }
            valueStyle={{ fontSize: 18, fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            实收日线 {daily.summary.bars_count} 条
            {daily.summary.first_day ? `（自 ${daily.summary.first_day}）` : ""}
          </Typography.Text>
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="最新估值（PE-TTM / PB）"
            value={
              latestVal
                ? `${displayVal(latestVal.pe_ttm)} / ${displayVal(latestVal.pb)}`
                : "—"
            }
            valueStyle={{ fontSize: 18, fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {valuation[0]?.business_date
              ? `估值日期 ${valuation[0].business_date}`
              : "未抓取估值数据"}
          </Typography.Text>
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="已抓取数据维度"
            value={coveredCount}
            suffix={`/ ${coverage.length} 项`}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {daily.summary.checked_at
              ? `最近更新 ${new Date(daily.summary.checked_at).toLocaleString()}`
              : "可在计划任务按需开启"}
          </Typography.Text>
        </ProCard>
      </div>

      <ProCard bordered style={{ marginBottom: 16 }} size="small" title="本地数据覆盖情况">
        <div className="gl-chip-list">
          {coverage.map((c) => (
            <Tag
              key={c.dataset}
              color={c.count > 0 ? "success" : "default"}
              style={{ marginInlineEnd: 0 }}
            >
              {c.dataset}
              {c.count > 0 ? ` · ${c.count} 条` : " · 未抓取"}
            </Tag>
          ))}
        </div>
      </ProCard>

      <ProCard bordered>
        <Tabs
          defaultActiveKey="price"
          items={[
            {
              key: "price",
              label: `行情走势 (${daily.bars.length})`,
              children: (
                <Space direction="vertical" size={16} style={{ width: "100%" }}>
                  {snapshot && (
                    <ProCard title="最新行情快照" bordered size="small">
                      <Descriptions
                        size="small"
                        column={{ xs: 1, sm: 2, md: 4 }}
                        items={Object.entries(snapshot.body)
                          .filter(([k]) => k !== "security_id" && k !== "exchange")
                          .slice(0, 12)
                          .map(([k, v]) => ({
                            key: k,
                            label: fieldsMap["行情快照"]?.[k]?.[0] ?? k,
                            children: (
                              <span className="gl-tabular">{displayVal(v)}</span>
                            ),
                          }))}
                      />
                    </ProCard>
                  )}

                  {chartData ? (
                    <>
                      <div className="gl-history-summary">
                        <Typography.Text type="secondary">
                          {daily.summary.providers.map(providerName).join("、")} ·{" "}
                          {daily.summary.currency} · 不复权 · 最近{" "}
                          {chartData.ordered.length} 条收盘价
                        </Typography.Text>
                        <Typography.Text
                          strong
                          className="gl-tabular"
                          style={{ color: chartData.trendColor }}
                        >
                          区间涨跌：{chartData.diff > 0 ? "+" : ""}
                          {chartData.pct.toFixed(2)}%
                        </Typography.Text>
                      </div>
                      <div className="gl-chart-box">
                        <svg
                          viewBox="0 0 500 160"
                          width="100%"
                          role="img"
                          aria-label="收盘价走势，详细数据见下表"
                        >
                          <defs>
                            <linearGradient
                              id={gradientId}
                              x1="0"
                              y1="0"
                              x2="0"
                              y2="1"
                            >
                              <stop
                                offset="0%"
                                stopColor={chartData.trendColor}
                                stopOpacity="0.22"
                              />
                              <stop
                                offset="100%"
                                stopColor={chartData.trendColor}
                                stopOpacity="0.01"
                              />
                            </linearGradient>
                          </defs>
                          {[16, 80, 144].map((y) => (
                            <path
                              key={y}
                              className="gl-chart-grid"
                              d={"M10 " + y + "h480"}
                            />
                          ))}
                          {chartData.areaPath && (
                            <path
                              d={chartData.areaPath}
                              fill={`url(#${gradientId})`}
                            />
                          )}
                          <polyline
                            points={chartData.points}
                            fill="none"
                            stroke={chartData.trendColor}
                            strokeWidth="2.4"
                            strokeLinejoin="round"
                            strokeLinecap="round"
                          />
                        </svg>
                        <div className="gl-chart-axis">
                          <small className="gl-tabular">
                            {chartData.ordered[0].day}
                          </small>
                          <small className="gl-tabular">
                            {chartData.ordered[chartData.ordered.length - 1].day}
                          </small>
                        </div>
                      </div>
                      <Table<Bar>
                        size="small"
                        rowKey="day"
                        scroll={{ x: 540 }}
                        dataSource={daily.bars}
                        pagination={{ pageSize: 10, showSizeChanger: false }}
                        columns={[
                          {
                            title: "日期",
                            dataIndex: "day",
                            render: (v: string) => (
                              <span className="gl-tabular">{v}</span>
                            ),
                          },
                          {
                            title: "来源",
                            dataIndex: "provider",
                            render: providerName,
                          },
                          ...(["opening", "high", "low", "closing"] as const).map(
                            (k, i) => ({
                              title: ["开盘", "最高", "最低", "收盘"][i],
                              align: "right" as const,
                              dataIndex: k,
                              render: (v: number) => (
                                <span className="gl-tabular">
                                  {formatPrice(v, daily.summary.currency)}
                                </span>
                              ),
                            }),
                          ),
                        ]}
                      />
                    </>
                  ) : (
                    <Empty description="暂无该股票的本地日线记录">
                      <Button
                        type="primary"
                        icon={<ScheduleOutlined />}
                        onClick={onGoToSchedules}
                      >
                        前往计划任务同步「行情与交易」
                      </Button>
                    </Empty>
                  )}
                </Space>
              ),
            },
            {
              key: "flows",
              label: `资金与榜单 (${Object.values(flows).reduce((a, b) => a + b.length, 0)})`,
              children: (
                <Space direction="vertical" size={14} style={{ width: "100%" }}>
                  <FactSection
                    title="资金分档"
                    dataset="资金分档"
                    rows={flows["资金分档"] ?? []}
                    fields={fieldsMap["资金分档"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="龙虎榜记录"
                    dataset="龙虎榜"
                    rows={flows["龙虎榜"] ?? []}
                    fields={fieldsMap["龙虎榜"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="龙虎榜席位明细"
                    dataset="席位"
                    rows={flows["席位"] ?? []}
                    fields={fieldsMap["席位"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title={item.market === "HK" ? "南向持股" : "融资融券"}
                    dataset={item.market === "HK" ? "南向持股" : "两融"}
                    rows={flows[item.market === "HK" ? "南向持股" : "两融"] ?? []}
                    fields={fieldsMap[item.market === "HK" ? "南向持股" : "两融"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="大宗交易"
                    dataset="大宗交易"
                    rows={flows["大宗交易"] ?? []}
                    fields={fieldsMap["大宗交易"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                </Space>
              ),
            },
            {
              key: "reports",
              label: `财务与估值 (${valuation.length + Object.values(reports).reduce((a, b) => a + b.length, 0)})`,
              children: (
                <Space direction="vertical" size={14} style={{ width: "100%" }}>
                  <FactSection
                    title="估值记录"
                    dataset="估值"
                    rows={valuation}
                    fields={fieldsMap["估值"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="核心财务指标"
                    dataset="指标"
                    rows={reports["指标"] ?? []}
                    fields={fieldsMap["指标"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="业绩预告与快报"
                    dataset="预告快报"
                    rows={reports["预告快报"] ?? []}
                    fields={fieldsMap["预告快报"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="利润表"
                    dataset="利润表"
                    rows={reports["利润表"] ?? []}
                    fields={fieldsMap["利润表"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="资产负债表"
                    dataset="资产负债表"
                    rows={reports["资产负债表"] ?? []}
                    fields={fieldsMap["资产负债表"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="现金流量表"
                    dataset="现金流量表"
                    rows={reports["现金流量表"] ?? []}
                    fields={fieldsMap["现金流量表"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="主营构成（分部经营）"
                    dataset="分部经营"
                    rows={reports["分部经营"] ?? []}
                    fields={fieldsMap["分部经营"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                </Space>
              ),
            },
            {
              key: "events",
              label: `股东与事件 (${Object.values(events).reduce((a, b) => a + b.length, 0)})`,
              children: (
                <Space direction="vertical" size={14} style={{ width: "100%" }}>
                  <FactSection
                    title="券商研报与盈利预测"
                    dataset="研报预测"
                    rows={events["研报预测"] ?? []}
                    fields={fieldsMap["研报预测"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="十大股东与机构持股"
                    dataset="股东机构"
                    rows={events["股东机构"] ?? []}
                    fields={fieldsMap["股东机构"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="股东户数"
                    dataset="股东户数"
                    rows={events["股东户数"] ?? []}
                    fields={fieldsMap["股东户数"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="公告与事件索引"
                    dataset="事件索引"
                    rows={events["事件索引"] ?? []}
                    fields={fieldsMap["事件索引"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="机构调研"
                    dataset="调研"
                    rows={events["调研"] ?? []}
                    fields={fieldsMap["调研"] ?? {}}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="股份回购 / 解禁 / 质押 / 增减持"
                    dataset="回购"
                    rows={[
                      ...(events["回购"] ?? []),
                      ...(events["股份解禁"] ?? []),
                      ...(events["股份质押"] ?? []),
                      ...(events["股东增减持"] ?? []),
                    ]}
                    fields={{
                      ...(fieldsMap["回购"] ?? {}),
                      ...(fieldsMap["股份解禁"] ?? {}),
                      ...(fieldsMap["股份质押"] ?? {}),
                      ...(fieldsMap["股东增减持"] ?? {}),
                    }}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                  <FactSection
                    title="风险事件与公司行动"
                    dataset="风险事件"
                    rows={[
                      ...(events["风险事件"] ?? []),
                      ...(events["公司行动"] ?? []),
                    ]}
                    fields={{
                      ...(fieldsMap["风险事件"] ?? {}),
                      ...(fieldsMap["公司行动"] ?? {}),
                    }}
                    providerNames={providerNames}
                    onGoToSchedules={onGoToSchedules}
                  />
                </Space>
              ),
            },
          ]}
        />
      </ProCard>

      <Drawer
        title={`分组与备注 · ${resolvedName}`}
        open={editOpen}
        width="min(440px, 100vw)"
        destroyOnHidden
        onClose={() => setEditOpen(false)}
        footer={
          <Space style={{ display: "flex", justifyContent: "flex-end" }}>
            <Button onClick={() => setEditOpen(false)}>取消</Button>
            <Button
              type="primary"
              loading={saveMetaMutation.isPending}
              onClick={() =>
                saveMetaMutation.mutate({
                  name: editName,
                  group_ids: editGroupIds,
                  note: editNote,
                })
              }
            >
              保存
            </Button>
          </Space>
        }
      >
        <Form layout="vertical">
          <Form.Item label="显示名称">
            <Input
              maxLength={64}
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
            />
          </Form.Item>
          <Form.Item label="所属自定义分组">
            <Select
              mode="multiple"
              allowClear
              value={editGroupIds}
              onChange={setEditGroupIds}
              options={(watchlist?.groups ?? []).map((g) => ({
                label: g.name,
                value: g.id,
              }))}
            />
          </Form.Item>
          <Form.Item label="研究备注">
            <Input.TextArea
              rows={3}
              maxLength={256}
              value={editNote}
              onChange={(e) => setEditNote(e.target.value)}
            />
          </Form.Item>
        </Form>
      </Drawer>
    </PageContainer>
  );
}
