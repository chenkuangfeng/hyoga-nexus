import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { PageContainer, ProCard } from "@ant-design/pro-components";
import {
  Alert,
  Button,
  DatePicker,
  Descriptions,
  Drawer,
  Input,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
import { onlineDatasetsForGroup, useCatalog } from "../collection";
import { FieldDictionary } from "../components/FieldDictionary";
import type { ScheduleTask } from "../types";

interface Fact {
  id: number;
  market: string;
  symbol: string;
  provider: string;
  business_date: string;
  fetched_at: string;
  revision: number;
  job_id: number;
  body: Record<string, unknown>;
}
interface Page {
  total: number;
  configured: boolean;
  rows: Fact[];
}
const display = (v: unknown) =>
  v == null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);

/** 导出当前可见页的原始值，防止表格程序执行公式。 */
function download(ds: string, rows: Fact[]) {
  const data = rows.map(({ body, ...meta }) => ({ ...body, ...meta }));
  const columns = [...new Set(data.flatMap((row) => Object.keys(row)))];
  const quote = (v: unknown) => {
    const s = display(v);
    const safe =
      /^\s*[=+@-]/.test(s) && !Number.isFinite(Number(s)) ? "'" + s : s;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  const csv = [
    columns,
    ...data.map((row: Record<string, unknown>) =>
      columns.map((k) => row[k] ?? ""),
    ),
  ]
    .map((r) => r.map(quote).join(","))
    .join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }),
  );
  link.download = ds + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

/** 六类任务共用浏览器。切换分组时只访问本地版本，详情展示未映射原始字段。 */
export function DatasetsPage({ tasks, daily }: { tasks: ScheduleTask[]; daily: React.ReactNode }) {
  const { data: catalog, isError } = useCatalog();
  const groups = tasks.filter((t) => t.kind === "collection");
  const [group, setGroup] = useState("");
  const [dataset, setDataset] = useState("");
  const [symbol, setSymbol] = useState("");
  const [bounds, setBounds] = useState(["", ""]);
  const [page, setPage] = useState(1);
  const [history, setHistory] = useState(false);
  const [showAllFields, setShowAllFields] = useState(false);
  const [detail, setDetail] = useState<Fact>();
  const active =
    groups.find((t) => t.code === group) ??
    groups.find((t) => t.collection?.datasets.includes("日线")) ??
    groups.find((t) => t.collection) ??
    groups[0];
  const online = onlineDatasetsForGroup(active?.code, catalog);
  const allGroupDatasets = catalog?.groups[active?.code] ?? [];
  const datasets = [
    ...online,
    ...allGroupDatasets.filter((d) => !online.includes(d)),
  ];
  const ds = dataset || active?.collection?.datasets[0] || datasets[0];
  const fields = catalog?.fields[ds] ?? {};
  const query = new URLSearchParams({
    page: String(page),
    history: String(history),
    symbol,
  });
  if (bounds[0]) query.set("lower", bounds[0]);
  if (bounds[1]) query.set("upper", bounds[1]);
  const result = useQuery({
    queryKey: ["collection", ds, query.toString(), active?.collection],
    enabled: Boolean(ds),
    queryFn: () =>
      request<Page>("datasets/" + encodeURIComponent(ds) + "?" + query),
  });
  const rows = result.data?.rows ?? [];
  const allDefinedKeys = Object.keys(fields).filter(
    (k) => k !== "security_id" && k !== "trade_date",
  );
  const showFull = showAllFields || ds === "日线";
  const names = showFull
    ? allDefinedKeys
    : allDefinedKeys.filter((k) => rows.some((r) => r.body[k] != null));
  const configured = active?.collection?.datasets.includes(ds);
  return (
    <PageContainer
      title="数据浏览"
      subTitle="按任务分组查询本地数据，保留各来源的修订历史。"
      extra={[
        <FieldDictionary key="fields" />,
        <Button
          key="refresh"
          loading={result.isFetching}
          onClick={() => void result.refetch()}
          disabled={!ds}
        >
          刷新
        </Button>,
      ]}
    >
      <ProCard>
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Space wrap>
            <Select
              aria-label="任务分组"
              style={{ width: 170 }}
              value={active?.code}
              options={groups.map((t) => ({ label: t.name, value: t.code }))}
              onChange={(v) => {
                setGroup(v);
                setDataset("");
                setPage(1);
                setSymbol("");
              }}
            />
            <Select
              aria-label="浏览数据集"
              showSearch
              style={{ width: 210 }}
              value={ds}
              options={datasets.map((d) => ({
                label: online.includes(d) ? d : `${d} · 暂不支持联网`,
                value: d,
              }))}
              onChange={(v) => {
                setDataset(v);
                setPage(1);
              }}
            />
            <Input
              allowClear
              placeholder="证券代码，如 SH.600519"
              aria-label="证券代码"
              style={{ width: 210 }}
              value={symbol}
              onChange={(e) => {
                setSymbol(e.target.value);
                setPage(1);
              }}
            />
            <DatePicker.RangePicker
              style={{ maxWidth: "100%" }}
              onChange={(_, dates) => {
                setBounds(dates);
                setPage(1);
              }}
            />
            <Switch
              checked={history}
              onChange={(v) => {
                setHistory(v);
                setPage(1);
              }}
              aria-label="全部修订"
            />
            全部修订
            <Switch
              checked={showFull}
              disabled={ds === "日线"}
              onChange={setShowAllFields}
              aria-label="显示全部定义字段"
            />
            显示全部定义字段
          </Space>
          {isError || result.isError ? (
            <Alert type="error" message="读取失败，请重试" />
          ) : !configured ? (
            <Alert
              showIcon
              message="尚未纳入任务范围"
              description={
                <>
                  前往 <a href="#/jobs">计划任务</a> 配置「{active?.name}
                  」。此处不会触发采集。
                </>
              }
            />
          ) : null}
          <Space wrap>
            <Typography.Title level={5} style={{ margin: 0 }}>
              {ds}
            </Typography.Title>
            <Tag>{result.data?.total ?? 0} 条</Tag>
            {Object.keys(catalog?.options[ds] ?? {}).some(
              (p) => p !== "auto" && p !== "csv",
            ) ? (
              Object.keys(catalog?.options[ds] ?? {})
                .filter((p) => p !== "auto" && p !== "csv")
                .map((p) => (
                  <Tag key={p} color="blue">
                    {catalog?.names[p]}
                    {!catalog?.verified.some((v) =>
                      v.startsWith(p + ":" + ds + ":"),
                    )
                      ? " · 待验"
                      : ""}
                  </Tag>
                ))
            ) : (
              <Tag color="default">暂不支持联网</Tag>
            )}
            <Button disabled={!rows.length} onClick={() => download(ds, rows)}>
              导出本页 CSV
            </Button>
          </Space>
          <Table<Fact>
            rowKey="id"
            size="small"
            dataSource={rows}
            loading={result.isFetching}
            scroll={{ x: "max-content" }}
            locale={{
              emptyText: configured ? "当前条件没有已入库的记录" : "未配置",
            }}
            pagination={{
              current: page,
              total: result.data?.total ?? 0,
              pageSize: 50,
              showSizeChanger: false,
              onChange: setPage,
            }}
            columns={[
              { title: "业务日期", dataIndex: "business_date" },
              { title: "证券 / 市场", render: (_, r) => r.symbol || r.market },
              ...names.map((k) => ({
                title: fields[k][0],
                key: k,
                render: (_: unknown, r: Fact) => {
                  const raw = r.body[k];
                  const unit = fields[k][1];
                  const formatted =
                    raw != null && unit === "小数比" && Number.isFinite(Number(raw))
                      ? `${(Number(raw) * 100).toFixed(2)}%`
                      : display(raw);
                  return (
                    <Typography.Text
                      ellipsis={{ tooltip: true }}
                      style={{ maxWidth: 180 }}
                      className="gl-tabular"
                    >
                      {formatted}
                    </Typography.Text>
                  );
                },
              })),
              {
                title: "来源",
                render: (_, r) => catalog?.names[r.provider] ?? r.provider,
              },
              { title: "修订", dataIndex: "revision" },
              {
                title: "操作",
                fixed: "right",
                render: (_, r) => (
                  <Button type="link" onClick={() => setDetail(r)}>
                    详情
                  </Button>
                ),
              },
            ]}
          />
        </Space>
      </ProCard>
      {ds === "日线" && configured && ["tencent", "auto"].includes(active.collection?.source ?? "") && daily}
      <Drawer
        title={ds + " · 记录详情"}
        open={Boolean(detail)}
        onClose={() => setDetail(undefined)}
        width="min(560px, 100vw)"
      >
        {detail && (
          <Descriptions
            column={1}
            bordered
            size="small"
            items={Object.entries({
              ...detail.body,
              来源: catalog?.names[detail.provider],
              入库时间: detail.fetched_at,
              任务: detail.job_id,
              修订: detail.revision,
            }).map(([k, v]) => ({
              key: k,
              label: fields[k]?.[0] ?? k,
              children: (
                <Typography.Text style={{ wordBreak: "break-all" }}>
                  {display(v)}
                </Typography.Text>
              ),
            }))}
          />
        )}
      </Drawer>
    </PageContainer>
  );
}
