import { PageFrame, FilterBar } from "../features/shared/PageFrame";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  DatePicker,
  Descriptions,
  Drawer,
  Input,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
import { datasetLabel, onlineDatasetsForGroup, useCatalog } from "../collection";
import { useCollectionPlans } from "../components/useCollectionPlans";
import { CoverageDrawer } from "../components/CoverageDrawer";
import { FieldDictionary } from "../components/FieldDictionary";
import type { ScheduleTask } from "../types";

interface Fact {
  id: number;
  market: string;
  symbol: string;
  provider: string;
  business_date: string;
  fetched_at: string;
  job_id: number;
  body: Record<string, unknown>;
}
interface Page {
  total: number;
  configured: boolean;
  rows: Fact[];
}
const STRATEGY_LABELS: Record<string, string> = {
  live: "实时刷新",
  intraday: "首尾增量 · 当日刷新",
  range: "首尾增量",
  period: "报告期与披露日期",
  master: "主数据 · 每日刷新",
  whole: "整份获取 · 每日刷新",
  cycle: "按季度或年度采集",
  calendar: "按市场扩展日历首尾",
  derived: "输入或算法变化时重算",
};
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

/** 从已选业务日提交一次公共快照采集，切换日期时重置提示。 */
function SnapshotRequest({ day, dataset }: { day: string; dataset: string }) {
  const pool = dataset === "六类池";
  const label = pool ? "六类池" : "成分";
  const job = useMutation({
    mutationFn: () => request<{ id: number }>((pool ? "limit-pools/" : "members/") + day + "/run", "POST"),
  });
  return (
    <Space wrap>
      <Popconfirm
        title={day + (pool ? " · 补采沪深京六类池？" : " · 补采沪深指数和行业成分？")}
        description={pool ? "采集全市场榜单，忽略证券筛选。来源日期不符时保留原记录。" : "请求沪深 300、上证 50 和中证 500。仅保存当日观测。"}
        okText="确认补采"
        cancelText="取消"
        onConfirm={() => job.mutate()}
      >
        <Button loading={job.isPending}>补采当日{label}</Button>
      </Popconfirm>
      {job.data && <Typography.Text role="status">{label}任务 #{job.data.id} 已提交，执行后请刷新</Typography.Text>}
      {job.isError && <Typography.Text type="danger" role="alert">{job.error.message}</Typography.Text>}
    </Space>
  );
}

/** 日志入口只读展示选定数据集。查询不使用任务编号或任务中的股票、日期。 */
export function DatasetsPage({ tasks = [], preview }: {
  tasks?: ScheduleTask[];
  preview?: { dataset: string; universe: boolean };
}) {
  const { data: catalog, isError } = useCatalog();
  const { clocks, items: groups } = useCollectionPlans(tasks, !preview);
  const [group, setGroup] = useState("");
  const [dataset, setDataset] = useState("");
  const [symbol, setSymbol] = useState("");
  const [bounds, setBounds] = useState(["", ""]);
  const [effectiveOn, setEffectiveOn] = useState("");
  const [page, setPage] = useState(1);
  const [showAllFields, setShowAllFields] = useState(false);
  const [coverage, setCoverage] = useState(false);
  const [detail, setDetail] = useState<Fact>();
  const active =
    groups.find((t) => t.code === group) ??
    groups.find((t) => t.code === "close") ??
    groups[0];
  const owners = active?.clock.owners ?? {};
  const datasets = [...new Set(Object.values(owners).flat())];
  const online = new Set(Object.entries(owners).flatMap(([code, names]) => {
    const available = onlineDatasetsForGroup(code, catalog);
    return names.filter(d => available.includes(d));
  }));
  const ds = preview?.dataset ?? dataset;
  // 全市场附加项可能也属于其他计划，查找范围时必须同时匹配计划与数据集。
  function scopeFor(name: string) {
    const matches = active?.tasks.filter(t =>
      owners[t.code].includes(name) && t.collection?.datasets.includes(name)
    ) ?? [];
    return matches.find(t => ["universe", "quotes"].includes(t.code)) ??
      matches.find(t => t.code === "realtime") ?? matches[0];
  }
  const scope = scopeFor(ds) ?? (ds === "技术指标" ? scopeFor("日线") : undefined);
  const universe = preview?.universe ?? (scope?.code === "universe" || scope?.code === "quotes");
  const fields = catalog?.fields[ds] ?? {};
  const query = new URLSearchParams({
    ...(universe ? { universe: "true" } : {}),
    page: String(page),
    symbol,
  });
  if (effectiveOn && ds === "六类池") {
    query.set("lower", effectiveOn);
    query.set("upper", effectiveOn);
  } else if (effectiveOn) query.set("effective_on", effectiveOn);
  if (bounds[0]) query.set("lower", bounds[0]);
  if (bounds[1]) query.set("upper", bounds[1]);
  const result = useQuery({
    queryKey: ["collection", active?.code, ds, query.toString(), scope?.collection],
    enabled: Boolean(ds && (preview || scope)),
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
  const configured = preview ? result.data?.configured !== false : Boolean(scope);
  const refresh = <Button key="refresh" loading={result.isFetching} onClick={() => void result.refetch()} disabled={!ds || (!preview && !scope)}>刷新</Button>;
  const content = (
    <>
      {coverage && configured && <CoverageDrawer dataset={ds} filters={query.toString()} close={() => setCoverage(false)} />}
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <FilterBar label="数据浏览筛选">
            {preview ? refresh : <>
            <Select
              aria-label="采集计划"
              loading={clocks.isLoading}
              placeholder="请选择采集计划"
              style={{ width: 170 }}
              value={active?.code}
              options={groups.map((t) => ({ label: t.name, value: t.code }))}
              onChange={(v) => {
                setGroup(v);
                setDataset("");
                setEffectiveOn("");
                setPage(1);
                setSymbol("");
              }}
            />
            <Select
              aria-label="浏览数据集"
              showSearch
              style={{ width: 210 }}
              optionFilterProp="label"
              placeholder="请选择数据集"
              value={ds || undefined}
              options={datasets.map((d) => ({
                label: d === "技术指标" ? "技术指标（本地计算）" : online.has(d) ? datasetLabel(d) : `${datasetLabel(d)} · 暂不支持联网`,
                value: d,
              }))}
              onChange={(v) => {
                setDataset(v);
                setEffectiveOn("");
                setPage(1);
              }}
            />
            </>}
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
            {(ds === "证券" || ds === "历史成分" || ds === "六类池") && (
              <Space>
                <label htmlFor="effective-day">{ds === "六类池" ? "榜单日期" : "生效查询日"}</label>
                <DatePicker
                  key={ds}
                  id="effective-day"
                  disabled={Boolean(bounds[0])}
                  placeholder="选择业务日"
                  onChange={(value) => {
                    setEffectiveOn(value?.format("YYYY-MM-DD") ?? "");
                    setPage(1);
                  }}
                />
              </Space>
            )}
            {!preview && (ds === "历史成分" || ds === "六类池") && effectiveOn && configured &&
              scope?.collection?.source !== "csv" && (
                <SnapshotRequest dataset={ds} key={ds + effectiveOn} day={effectiveOn} />
              )}
            <DatePicker.RangePicker
              disabled={Boolean(effectiveOn)}
              style={{ maxWidth: "100%" }}
              onChange={(_, dates) => {
                setBounds(dates);
                setPage(1);
              }}
            />
            <Switch
              checked={showFull}
              disabled={ds === "日线"}
              onChange={setShowAllFields}
              aria-label="显示全部定义字段"
            />
            显示全部定义字段
          </FilterBar>
          {effectiveOn && ds !== "六类池" && (
            <Alert
              type="info"
              showIcon
              message={effectiveOn + " 有效记录 · 仅依据计划范围内的本地资料"}
              description="单日观测只展示当天，缺少记录不代表当日未挂牌或不属于该组。清除生效查询日后可查看全部记录和数据覆盖。"
            />
          )}
          {isError || result.isError || (!preview && clocks.isError) ? (
            <Alert type="error" message="读取失败，请重试" />
          ) : !ds ? (
            <Alert type="info" showIcon message="选择数据集后查看本地记录" />
          ) : !configured ? (
            <Alert
              showIcon
              message="尚未纳入任务范围"
              description={preview ? "当前配置未覆盖此数据集，未触发采集。" :
                <>
                  前往 <a href="#/jobs">计划任务</a> 配置「{active?.name}
                  」。此处不会触发采集。
                </>
              }
            />
          ) : null}
          {ds && <>
          <Space wrap>
            <Typography.Title level={5} style={{ margin: 0 }}>
              {datasetLabel(ds)}
            </Typography.Title>
            <Tag>{result.data?.total ?? 0} 条</Tag>
            {catalog?.tables?.[ds] && (
              <Tag className="gl-symbol-tag">{catalog.tables[ds]}</Tag>
            )}
            {catalog?.strategies?.[ds] && (
              <Tag color="cyan">
                {STRATEGY_LABELS[catalog.strategies[ds]] ?? catalog.strategies[ds]}
              </Tag>
            )}
            {Object.keys(catalog?.options[ds] ?? {}).some(
              (p) => p !== "auto" && p !== "csv",
            ) ? (
              Object.keys(catalog?.options[ds] ?? {})
                .filter((p) => p !== "auto" && p !== "csv")
                .map((p) => (
                  <Tag key={p} color="blue">
                    {catalog?.names[p]}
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
          </>}
        </Space>
      <Drawer
        title={datasetLabel(ds) + " · 记录详情"}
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
              数据表: catalog?.tables?.[ds] ?? "—",
              来源: catalog?.names[detail.provider] ?? detail.provider,
              更新时间: detail.fetched_at,
              任务: detail.job_id,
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
    </>
  );
  if (preview) return content;
  return (
    <PageFrame
      title="数据浏览"
      description="质量报告按已配置的计划统计各市场 P0 基础字段，不受当前筛选影响。"
      actions={[
        <Button key="quality" href="/api/v1/research/quality.csv">导出质量报告</Button>,
        <FieldDictionary key="fields" />,
        <Button key="coverage" disabled={!configured || Boolean(effectiveOn)} onClick={() => setCoverage(true)}>数据覆盖</Button>,
        refresh,
      ]}
    >
      {content}
    </PageFrame>
  );
}
