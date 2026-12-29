import {PersonalQuant} from "./PersonalQuant";
import { ValuationPanel } from "./ValuationPanel";
import { TechnicalPanel } from "./TechnicalPanel";
import { Documents } from "./Documents";
import { datasetLabel } from "../collection";
import { numeric } from "./trend";
import { FinancialPanel } from "./FinancialPanel";
import { FactChart, TrendPanel } from "./TrendPanel";
import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Drawer,
  Empty,
  Form,
  Input,
  Select,
  Space,
  Spin,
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
import { providerName } from "../providers";
import type { CollectedFact, StockOverview, WatchlistResponse } from "../types";

const MARKET_NAMES: Record<string, string> = {
  SH: "沪市",
  SZ: "深市",
  BJ: "北交所",
  HK: "港股",
};

const displayVal = (v: unknown) =>
  v == null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);

/** 各来源独立绘图。接口按日期倒序返回，取最近五条有效观测，保留逐笔和分通道口径。 */
function CapitalCharts({ flows }: { flows: StockOverview["flows"] }) {
  const charts: React.ReactElement[] = [];
  function add(rows: CollectedFact[], field: string, title: string, ratio = false) {
    const recent = rows.filter((r) => numeric(r.body[field]) != null).slice(0, 5);
    if (recent.length) {
      charts.push(
        <FactChart key={title} title={title} rows={recent} field={field} ratio={ratio} compactDate />,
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
    const suffix = channel && channel !== "SOUTH" ? " · " + String(channel) : "";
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
    <Alert type="info" showIcon message="本地资金记录缺少可绘图的数值，请核对下方明细。" />
  );
}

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
          description={`暂未抓取「${datasetLabel(dataset)}」数据`}
        >
          <Button
            size="small"
            icon={<ScheduleOutlined />}
            onClick={onGoToSchedules}
          >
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
        pagination={
          rows.length > 8 ? { pageSize: 8, showSizeChanger: false } : false
        }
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
              if (typeof raw === "string" && /^https?:\/\//i.test(raw)) {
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
  onBackToWatchlist,
  onGoToSchedules,
  onWatchlistMutated,
}: {
  symbol: string;
  stockName?: string | null;
  primaryColor?: string;
  onBackToWatchlist: () => void;
  onGoToSchedules: () => void;
  onWatchlistMutated: () => void;
}) {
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
    mutationFn: (payload: {
      name: string;
      group_ids: number[];
      note: string;
    }) =>
      request(
        `watchlist/items/${encodeURIComponent(symbol)}`,
        "PATCH",
        payload,
      ),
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
      request("watchlist/items", "POST", {
        symbols: [symbol],
        group_ids: [],
        note: "",
      }),
    onSuccess: () => {
      message.success("已加入我的自选并纳入数据采集");
      void refetch();
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      onWatchlistMutated();
    },
    onError: (e: Error) => message.error(e.message),
  });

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
          <Button
            key="back"
            icon={<ArrowLeftOutlined />}
            onClick={onBackToWatchlist}
          >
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

  const { item, daily, valuation, flows, reports, events, coverage } = data;
  const resolvedName = item.name || stockName || symbol;
  const coveredCount = coverage.filter((c) => c.count > 0).length;
  const providerNames = catalog?.names ?? {};
  const fieldsMap = catalog?.fields ?? {};

  const sources: Record<string, CollectedFact[]> = {
    ...flows,
    ...reports,
    ...events,
    估值: valuation,
  };
  function topic(label: string, names: string[], charts: string[][] = []) {
    const available = names.filter((name) => sources[name]?.length);
    return {
      key: label,
      label,
      children: (
        <>
          {label === "资金" && available.length > 0 && <CapitalCharts flows={flows} />}
          <div className="gl-charts">
            {charts.map(([dataset, field, title]) => (
              <FactChart
                key={title}
                title={title}
                rows={sources[dataset] ?? []}
                field={field}
              />
            ))}
          </div>
          {available.length ? (
            available.map((name) => (
              <FactSection
                key={name}
                title={name}
                dataset={name}
                rows={sources[name]}
                fields={fieldsMap[name] ?? {}}
                providerNames={providerNames}
                onGoToSchedules={onGoToSchedules}
              />
            ))
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={"暂无本地" + label + "数据"}
            >
              <Button onClick={onGoToSchedules}>查看计划任务</Button>
            </Empty>
          )}
        </>
      ),
    };
  }

  const openEditDrawer = () => {
    setEditName(item.name);
    setEditGroupIds(item.group_ids);
    setEditNote(item.note);
    setEditOpen(true);
  };

  return (
    <PageContainer
      title={resolvedName === symbol ? symbol : `${resolvedName}（${symbol}）`}
      subTitle={item.note ? `备注：${item.note}` : "本地行情与研究数据"}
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
            {item.archived_at ? "恢复自选" : "加入我的自选"}
          </Button>
        ),
        <Button
          key="schedules"
          icon={<ScheduleOutlined />}
          onClick={onGoToSchedules}
        >
          计划任务
        </Button>,
        <Button
          key="back"
          icon={<ArrowLeftOutlined />}
          onClick={onBackToWatchlist}
        >
          返回我的自选
        </Button>,
      ]}
    >
      {item.archived_at && (
        <Alert
          showIcon
          type="info"
          style={{ marginBottom: 16 }}
          message={`已归档 · 停止自选自动采集 · ${daily.summary.latest_day ? "本地日线截至 " + daily.summary.latest_day : "暂无本地日线"}`}
        />
      )}

      <TrendPanel key={symbol} data={data} color={primaryColor} />
      <ProCard bordered>
        <Tabs
          items={[
            {
              key: "财务",
              label: "财务",
              children: (
                <FinancialPanel
                  fields={fieldsMap}
                  data={data}
                  details={
                    topic(
                      "财务",
                      [
                        "指标",
                        "利润表",
                        "资产负债表",
                        "现金流量表",
                        "预告快报",
                        "分部经营",
                        "财报头",
                        "估值",
                      ],
                      [["估值", "pe", "市盈率（倍）"]],
                    ).children
                  }
                />
              ),
            },
            { key: "财务体检与估值", label: "财务体检与估值", children: <ValuationPanel key={symbol} symbol={symbol} /> },
            { key: "技术分析", label: "技术分析", children: <TechnicalPanel key={symbol} symbol={symbol} latest={daily.summary.latest_day} currency={daily.summary.currency} /> },
            ...(!symbol.startsWith("HK.") ? [{key:"个股量化",label:"个股量化",children:<PersonalQuant key={symbol} symbol={symbol}/>}] : []),
            topic("公告", ["事件索引", "公司行动", "风险事件"]),
            { key: "原文库", label: "原文库", children: <Documents key={symbol} symbol={symbol} /> },
            topic("新闻", ["个股新闻"]),
            topic(
              "龙虎榜",
              ["龙虎榜", "席位"],
              [["龙虎榜", "net", "上榜净买入（元）"]],
            ),
            topic("资金", ["资金分档", "两融", "南向持股", "大宗交易"]),
            topic(
              "股东情况",
              [
                "股东户数",
                "股东机构",
                "股东增减持",
                "股份解禁",
                "股份质押",
                "回购",
                "股本",
              ],
              [["股东户数", "holders", "股东户数（户）"]],
            ),
            topic("研报调研", ["研报预测", "调研"]),
          ]}
        />
      </ProCard>
      <details className="gl-stock-coverage">
        <summary>
          <span>本地数据覆盖情况</span> · {coveredCount} / {coverage.length} 项{" "}
          {daily.summary.checked_at &&
            " · 最近更新 " +
              new Date(daily.summary.checked_at).toLocaleString()}
        </summary>
        <div className="gl-chip-list">
          {coverage.map((c) => (
            <Tag
              key={datasetLabel(c.dataset)}
              color={c.count > 0 ? "success" : "default"}
              style={{ marginInlineEnd: 0 }}
            >
              {datasetLabel(c.dataset)}
              {c.count > 0 ? ` · ${c.count} 条` : " · 未抓取"}
            </Tag>
          ))}
        </div>
      </details>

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
