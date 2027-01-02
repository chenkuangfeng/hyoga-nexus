import { usePlanDirectory } from "../components/useCollectionPlans";
import { datasetLabel } from "../collection";
import { QualityRuns } from "../features/quality/QualityRuns";
import { SourceAudit } from "../features/quality/SourceAudit";
import { PageFrame, FilterBar } from "../features/shared/PageFrame";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Drawer,
  Input,
  Modal,
  Progress,
  Segmented,
  Space,
  Select,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
import { DailyBarsTable } from "../Market";
import { MarketCoverage } from "../components/MarketCoverage";
import {
  Cell,
  Storage,
  Overview,
  StockQuality,
  core,
  metricMap,
  type Quality,
  type CheckRow,
  type Inspection,
} from "./QualityPanels";
import type { Bar, PriceColorScheme, StaticTabKey } from "../types";

type Navigation = { navigate: (key: StaticTabKey) => void };
interface Metric {
  storage: string;
  dataset: string;
  latest: string | null;
  modified: string | null;
  last_sync?: string;
  bytes: number;
  inserted: number;
  updated: number;
  written?: number;
  skipped?: number;
  failed?: number;
  errors?: string[];
}
const time = (s?: string | null) =>
  s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "—";
const count = (n?: number) => n?.toLocaleString() ?? "—";

/** 分开显示 PostgreSQL 的累计变更与近期任务子项，避免将覆盖写入误作新增。 */
export function MonitorPage({
  navigate,
  colorScheme,
}: Navigation & { colorScheme: PriceColorScheme }) {
  const [tab, change] = useState("概览"),
    [market, setMarket] = useState(""),
    [watch, setWatch] = useState(false);
  const [sector, setSector] = useState("");
  const [target, setTarget] = useState({
    issue: "",
    symbol: "",
    day: "",
    id: 0,
  });
  const params = new URLSearchParams({
    market,
    sector,
    watch: String(watch),
  }).toString();
  const snapshot = useQuery({
    queryKey: ["collection", "quality", params],
    queryFn: () => request<Quality>("monitor/quality?" + params),
    refetchInterval: (q) => (q.state.data?.running ? 3000 : 30000),
  });
  const q = snapshot.data;
  const jump = (issue = "", symbol = "", day = "") => {
    setTarget((t) => ({ issue, symbol, day, id: t.id + 1 }));
    change("个股完整度");
  };
  const [storage, setStorage] = useState(""),
    [group, setGroup] = useState("");
  const [text, search] = useState("");
  const [before, cutoff] = useState("");
  const [filter, choose] = useState("全部");
  const stats = useQuery({
    enabled: tab === "数据集状态",
    queryKey: ["collection", "monitor"],
    queryFn: () => request<Metric[]>("monitor"),
  });
  const rows = stats.data ?? [];
  const plans = usePlanDirectory(tab === "数据集状态" || (tab === "概览" && !!q?.tasks?.length));
  const selectedPlan = plans.data?.find(plan => plan.code === group);
  const members = new Set(Object.values(selectedPlan?.owners ?? {}).flat());

  const visible = rows.filter(
    (r) =>
      (!before || (r.latest && r.latest < before)) &&
      (!storage || storage === r.storage) &&
      (!group || members.has(r.dataset)) &&
      (r.dataset.includes(text.trim()) || datasetLabel(r.dataset).includes(text.trim())) &&
      (filter === "全部" || (filter === "采集失败" ? r.failed : !r.latest)),
  );
  return (
    <PageFrame
      title="数据监控"
      actions={[
        <Button key="browse" onClick={() => navigate("/datasets")}>
          数据浏览
        </Button>,
        <Button key="tasks" onClick={() => navigate("/tasks")}>
          任务日志
        </Button>,
        <Button key="jobs" onClick={() => navigate("/jobs")}>
          计划与重新同步
        </Button>,
      ]}
      tabs={{
        activeKey: tab,
        onChange: (k) => (k === "个股完整度" ? jump() : change(k)),
        items: ["概览", "个股完整度", "来源检查", "检查报告", "数据集状态"].map(
          (k) => ({
            key: k,
            label: k === "概览" ? "监控概览" : k,
          }),
        ),
      }}
    >
      {snapshot.error && (
        <Alert type="error" message={snapshot.error.message} />
      )}
      {tab === "数据集状态" && (market || watch || sector) && (
        <Alert
          type="info"
          message="存储统计为全库口径。请清除概览筛选后查看全市场历史趋势。"
          action={
            <Button
              onClick={() => {
                setMarket("");
                setSector("");
                setWatch(false);
              }}
            >
              清除筛选
            </Button>
          }
        />
      )}
      {tab === "来源检查" && <SourceAudit />}
      {tab === "检查报告" && <QualityRuns jump={jump} />}
      {(tab === "概览" || tab === "个股完整度") && (
        <FilterBar
          label="监控范围"
          onReset={() => {
            setMarket("");
            setSector("");
            setWatch(false);
          }}
        >
          <Segmented
            value={market}
            onChange={(v) => {
              setMarket(v);
              setSector("");
            }}
            options={["", "SH", "SZ", "BJ"].map((value, i) => ({
              value,
              label: ["全市场 A 股", "上海", "深圳", "北京"][i],
            }))}
          />
          <Select
            allowClear
            showSearch
            placeholder="行业 / 板块"
            aria-label="行业或板块"
            style={{ width: 162 }}
            value={sector || undefined}
            options={q?.sectors.map((value) => ({ value }))}
            onChange={(v) => setSector(v || "")}
          />
          <Switch
            aria-label="仅看自选"
            checked={watch}
            onChange={(v) => {
              setWatch(v);
              setSector("");
            }}
          />
          仅看自选{" "}
          <Typography.Text type="secondary">
            {q?.lo} 至 {q?.hi} · 最近核查 {time(q?.updated)}
          </Typography.Text>
        </FilterBar>
      )}
      {tab === "概览" && (
        <div className="qm">
          {q ? (
            <Overview
              q={q}
              plans={plans.data ?? []}
              jump={jump}
              datasets={() => change("数据集状态")}
              tasks={() => navigate("/tasks")}
            />
          ) : (
            <Card loading={snapshot.isLoading}>暂无统计</Card>
          )}
          {!market && !watch && !sector && <MarketCoverage />}
        </div>
      )}
      {tab === "个股完整度" && (
        <Stocks
          key={params + target.id}
          navigate={navigate}
          colorScheme={colorScheme}
          scope={params}
          initial={target}
        />
      )}
      {tab === "数据集状态" && (
        <div className="qm">
          {stats.error && <Alert type="error" message={stats.error.message} />}
          {plans.error && <Alert type="error" message={plans.error.message} />}
          <Storage data={rows} history={q?.history ?? []} />
          <Card
            title={`数据集 · ${rows.length} 项`}
            extra={
              <Button
                loading={stats.isFetching}
                onClick={() => stats.refetch()}
              >
                刷新统计
              </Button>
            }
          >
            <Space
              className="gl-list-filters"
              wrap
              style={{ marginBottom: 12 }}
            >
              <Input
                allowClear
                aria-label="搜索数据集"
                placeholder="搜索数据集"
                onChange={(e) => search(e.target.value)}
              />
              <Select
                aria-label="存储方式"
                value={storage}
                onChange={setStorage}
                options={["", "Parquet", "PostgreSQL"].map((value) => ({
                  value,
                  label: value || "全部存储",
                }))}
              />
              <Select
                aria-label="采集计划"
                value={group}
                onChange={setGroup}
                loading={plans.isLoading}
                style={{ width: 180 }}
                options={[
                  { value: "", label: "全部计划" },
                  ...(plans.data ?? []).map(p => ({ value: p.code, label: p.name })),
                ]}
              />
              <DatePicker
                placeholder="最新日期早于"
                onChange={(d) => cutoff(d?.format("YYYY-MM-DD") ?? "")}
              />
              <Segmented
                options={["全部", "采集失败", "暂无记录"]}
                value={filter}
                onChange={choose}
              />
            </Space>
            <Typography.Paragraph type="secondary">
              近期统计取最近 30
              个已结束任务。累计新增和更新来自数据库统计，重置后重新计数。最新日期按业务日期或报告期显示，可按日期筛出过期数据。最近同步取成功水位和写入时间的较晚值。
            </Typography.Paragraph>
            <Table<Metric>
              rowKey="dataset"
              size="small"
              scroll={{ x: 1260 }}
              loading={stats.isLoading}
              dataSource={visible}
              pagination={{ defaultPageSize: 15, showTotal: (n) => n + " 项" }}
              columns={[
                {
                  title: "数据集",
                  dataIndex: "dataset",
                  render: datasetLabel,
                  fixed: "left",
                  width: 125,
                },
                {
                  title: "存储",
                  dataIndex: "storage",
                  render: (v) => (
                    <Tag color={v === "Parquet" ? "cyan" : "blue"}>{v}</Tag>
                  ),
                },
                {
                  title: "核心字段",
                  render: (_, r) => {
                    const m = metricMap[r.dataset];
                    return m ? (
                      <Button type="text" onClick={() => jump(m)}>
                        {m} <Cell v={q?.fields[m]} />
                      </Button>
                    ) : (
                      "—"
                    );
                  },
                },
                {
                  title: "最新日期",
                  dataIndex: "latest",
                  render: (v) => v ?? "暂无记录",
                  sorter: (a, b) =>
                    (a.latest ?? "").localeCompare(b.latest ?? ""),
                },
                { title: "最近变更", dataIndex: "modified", render: time },
                { title: "最近同步", dataIndex: "last_sync", render: time },
                {
                  title: "容量",
                  dataIndex: "bytes",
                  sorter: (a, b) => a.bytes - b.bytes,
                  render: (n) =>
                    n >= 1048576
                      ? (n / 1048576).toFixed(1) + " MB"
                      : Math.ceil(n / 1024) + " KB",
                },
                ...(["inserted", "updated", "written", "skipped"] as const).map(
                  (key, i) => ({
                    title: ["累计新增", "累计更新", "近期写入", "跳过"][i],
                    dataIndex: key,
                    render: count,
                    sorter: (a: Metric, b: Metric) =>
                      (a[key] ?? 0) - (b[key] ?? 0),
                  }),
                ),
                {
                  title: "失败及原因",
                  render: (_, r) =>
                    r.failed ? (
                      <Tag color="error">
                        {r.failed} · {r.errors?.join("、")}
                      </Tag>
                    ) : (
                      count(r.failed)
                    ),
                },
              ]}
            />
          </Card>
        </div>
      )}
    </PageFrame>
  );
}

interface Row extends CheckRow {
  score: number | null;
  symbol: string;
  name: string;
  records: number;
  first?: string;
  last?: string;
  unknown: number;
  expected: number;
  missing: string[];
}
interface Summary {
  configured: boolean;
  total: number;
  rows: Row[];
  lo: string;
  hi: string;
  repairable: boolean;
}
type Gap = { symbol: string; day: string };

/** 只提交用户确认的缺口，选择限当前页，执行前由后端复核。 */
function Stocks({
  navigate,
  colorScheme,
  scope,
  initial,
}: Navigation & {
  colorScheme: PriceColorScheme;
  scope: string;
  initial: { issue: string; symbol: string; day: string };
}) {
  const [keyword, search] = useState(initial.symbol);
  const [issue, setIssue] = useState(initial.issue),
    [worst, setWorst] = useState(false);
  const [hit, setHit] = useState(initial.day);
  const [dates, range] = useState<string[]>([]);
  const [page, go] = useState(1);
  const [selected, select] = useState<string[]>([]);
  const [detail, open] = useState<Row>();
  const [pending, confirm] = useState<Gap[]>([]);
  const params = new URLSearchParams({
    keyword,
    page: String(page),
  });
  if (hit) params.set("hit", hit);
  if (dates[0]) params.set("lower", dates[0]);
  if (dates[1]) params.set("upper", dates[1]);
  if (!dates[0]) {
    params.set("issue", issue);
    params.set("worst", String(worst));
  }
  const url = "daily-data?" + scope + "&" + params;
  const summary = useQuery({
    queryKey: ["collection", url],
    queryFn: () => request<Summary>(url),
  });
  const data = summary.data;
  const bars = useQuery({
    queryKey: ["collection", url, detail?.symbol],
    enabled: !!detail,
    queryFn: () =>
      request<{ bars: Bar[]; quality: Inspection; watched: boolean }>(
        url + "&symbol=" + encodeURIComponent(detail!.symbol),
      ),
  });
  const repair = useMutation({
    mutationFn: (items: Gap[]) =>
      request<{ id: number }>("daily-data/repair/run", "POST", {
        items,
      }),
    onSuccess: () => {
      confirm([]);
      select([]);
      open(undefined);
    },
  });
  function reset(n = 1) {
    go(n);
    select([]);
    open(undefined);
    repair.reset();
  }
  function prepare(rows: Row[]) {
    repair.reset();
    confirm(
      rows
        .flatMap((r) => r.missing.map((day) => ({ symbol: r.symbol, day })))
        .slice(0, 100),
    );
  }
  const chosen = data?.rows.filter((r) => selected.includes(r.symbol)) ?? [];
  return (
    <>
      <Card>
        <Space className="gl-list-filters" wrap style={{ marginBottom: 16 }}>
          <Button
            loading={summary.isFetching}
            onClick={() => {
              reset(page);
              summary.refetch();
            }}
          >
            刷新数据
          </Button>
          {hit && (
            <Tag
              closable
              onClose={() => {
                setHit("");
                reset();
              }}
            >
              {hit}
            </Tag>
          )}
          <Select
            aria-label="缺项筛选"
            style={{ width: 150 }}
            disabled={!!dates[0]}
            value={issue}
            options={[
              "",
              "异常",
              "待核实",
              "日历未知",
              "最新日线未到",
              "低于80%",
              "80%至95%",
              "95%以上",
              ...core,
            ].map((value) => ({
              value,
              label:
                value && core.includes(value)
                  ? "缺 " + value
                  : value || "全部状态",
            }))}
            onChange={(v) => {
              setHit("");
              setIssue(v);
              reset();
            }}
          />
          <Switch
            disabled={!!dates[0]}
            checked={worst}
            onChange={(v) => {
              setWorst(v);
              reset();
            }}
          />
          完整度升序
          <Input.Search
            allowClear
            defaultValue={initial.symbol}
            aria-label="股票代码或名称"
            placeholder="股票代码或名称"
            onSearch={(v) => {
              search(v);
              reset();
            }}
            style={{ width: 220 }}
          />
          <DatePicker.RangePicker
            onChange={(_, values) => {
              setHit("");
              setIssue("");
              setWorst(false);
              range(values);
              reset();
            }}
          />
          <Button
            type="primary"
            disabled={!chosen.length}
            onClick={() => prepare(chosen)}
          >
            批量补采{chosen.length ? " · " + chosen.length + " 只" : ""}
          </Button>
        </Space>
        {summary.error && (
          <Alert type="error" message={summary.error.message} />
        )}
        {repair.data && (
          <Alert
            type="success"
            message={
              "已提交补采任务 #" + repair.data.id + "，完成后请刷新数据。"
            }
          />
        )}
        {data && !data.configured ? (
          <Alert
            type="info"
            message="请先在「收盘行情」中配置全市场日线。"
            action={<Button onClick={() => navigate("/jobs")}>配置计划</Button>}
          />
        ) : (
          <>
            <Typography.Paragraph type="secondary">
              缺项筛选与排序使用最近一次计划范围核查结果，表中数值实时读取。自选日期后按区间核对。综合完整度为合格字段股日数占应有字段股日数的比例。
              <br />
              {data?.lo} 至 {data?.hi} ·
              完整率仅核对已知开市日，排除已知停牌。日历未知时可能存在未识别缺口。
              {data && !data.repairable && " CSV 来源请通过文件导入补齐。"}
            </Typography.Paragraph>
            <Table<Row>
              rowKey="symbol"
              size="small"
              loading={summary.isFetching}
              scroll={{ x: 2350 }}
              dataSource={data?.rows ?? []}
              rowSelection={{
                selectedRowKeys: selected,
                onChange: (keys) => select(keys.map(String)),
                getCheckboxProps: (r) => ({
                  disabled: !data?.repairable || !r.missing.length,
                }),
              }}
              pagination={{
                current: page,
                pageSize: 20,
                total: data?.total,
                showSizeChanger: false,
                onChange: reset,
                showTotal: (n) => "共 " + n + " 只",
              }}
              columns={[
                {
                  title: "证券",
                  width: 170,
                  fixed: "left",
                  render: (_, r) => (
                    <Button type="link" onClick={() => open(r)}>
                      {r.name} {r.symbol}
                    </Button>
                  ),
                },
                {
                  title: "综合完整度",
                  width: 125,
                  render: (_, r) =>
                    r.score == null ? (
                      "—"
                    ) : (
                      <Progress percent={r.score} size="small" />
                    ),
                },
                ...[
                  "成交额",
                  "换手率",
                  "PE",
                  "PB",
                  "MA20",
                  "MACD",
                  "复权因子",
                  "主力净额",
                  "主力占比",
                  "资金五档",
                  "主力分档一致性",
                  "可比价依据",
                  "交易状态",
                  "可见财报",
                ].map((k) => ({
                  title: k,
                  width: 93,
                  render: (_: unknown, r: Row) => <Cell v={r.metrics[k]} />,
                })),
                { title: "首条日线", render: (_, r) => r.first ?? "—" },
                { title: "最新日线", render: (_, r) => r.last ?? "—" },
                { title: "实收条数", dataIndex: "records" },
                { title: "应有交易日", dataIndex: "expected" },
                {
                  title: "缺失日",
                  render: (_, r) => (
                    <Tag color={r.missing.length ? "warning" : "default"}>
                      {r.missing.length}
                    </Tag>
                  ),
                },
                { title: "未知日历", dataIndex: "unknown" },
                {
                  title: "日线完整率",
                  width: 145,
                  render: (_, r) =>
                    r.expected ? (
                      <Progress
                        size="small"
                        percent={
                          Math.floor(
                            1000 * (1 - r.missing.length / r.expected),
                          ) / 10
                        }
                      />
                    ) : (
                      "—"
                    ),
                },
                {
                  title: "操作",
                  fixed: "right",
                  width: 150,
                  render: (_, r) => (
                    <Space>
                      <Button type="link" onClick={() => open(r)}>
                        明细
                      </Button>
                      <Button
                        size="small"
                        disabled={!data?.repairable || !r.missing.length}
                        onClick={() => prepare([r])}
                      >
                        补采
                      </Button>
                    </Space>
                  ),
                },
              ]}
            />
          </>
        )}
      </Card>
      <Drawer
        width="85%"
        title={detail?.name + " " + detail?.symbol + " · 完整度检查"}
        open={!!detail}
        onClose={() => open(undefined)}
      >
        {bars.data?.quality && detail && (
          <StockQuality
            key={detail.symbol}
            data={bars.data.quality}
            symbol={detail.symbol}
            watched={bars.data.watched}
            configure={() => navigate("/jobs")}
          />
        )}
        {detail && (
          <>
            <Typography.Title level={5}>
              不复权日线 · 疑似缺口{" "}
              {(bars.data?.quality ?? detail).missing.length} 天
            </Typography.Title>
            <div style={{ maxHeight: 160, overflow: "auto", marginBottom: 20 }}>
              {(bars.data?.quality ?? detail).missing.map((day) => (
                <Button
                  key={day}
                  type="link"
                  disabled={!data?.repairable}
                  title="补采该日"
                  onClick={() => {
                    repair.reset();
                    confirm([{ symbol: detail.symbol, day }]);
                  }}
                >
                  {day}
                </Button>
              ))}
            </div>
          </>
        )}
        {bars.error ? (
          <Alert type="error" message={bars.error.message} />
        ) : bars.isLoading ? (
          "正在读取日线…"
        ) : (
          <DailyBarsTable
            bars={bars.data?.bars ?? []}
            colorScheme={colorScheme}
            currency={bars.data?.bars[0]?.currency}
          />
        )}
      </Drawer>
      <Modal
        title="确认补采日线"
        open={!!pending.length}
        okText="提交补采"
        confirmLoading={repair.isPending}
        onCancel={() => confirm([])}
        onOk={() => repair.mutate(pending)}
      >
        <p>
          本次提交 {pending.length} 个缺口。每批最多 100
          个，按列表顺序优先补最近日期，剩余缺口请在完成后刷新查看。
        </p>
        <div style={{ maxHeight: 210, overflow: "auto" }}>
          {pending.map((g) => (
            <div key={g.symbol + g.day}>
              {g.symbol} · {g.day}
            </div>
          ))}
        </div>
        {repair.error && <Alert type="error" message={repair.error.message} />}
      </Modal>
    </>
  );
}
