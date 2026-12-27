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
  Statistic,
  Table,
  Tag,
  Typography,
} from "antd";
import { PageContainer } from "@ant-design/pro-components";
import { request } from "../api";
import { DailyBarsTable } from "../Market";
import { MarketCoverage } from "../components/MarketCoverage";
import type { Bar, PriceColorScheme, StaticTabKey } from "../types";

type Navigation = { navigate: (key: StaticTabKey) => void };
interface Metric {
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
export function MonitorPage({ navigate }: Navigation) {
  const [text, search] = useState("");
  const [before, cutoff] = useState("");
  const [filter, choose] = useState("全部");
  const stats = useQuery({
    queryKey: ["collection", "monitor"],
    queryFn: () => request<Metric[]>("monitor"),
  });
  const rows = stats.data ?? [];
  const issues = rows.filter((r) => r.failed);
  const visible = rows.filter(
    (r) =>
      (!before || (r.latest && r.latest < before)) &&
      r.dataset.includes(text.trim()) &&
      (filter === "全部" || (filter === "采集失败" ? r.failed : !r.latest)),
  );
  return (
    <PageContainer
      title="数据监控"
      extra={[
        <Button key="daily" onClick={() => navigate("/daily")}>
          检查日线缺口
        </Button>,
        <Button key="tasks" onClick={() => navigate("/tasks")}>
          任务日志
        </Button>,
        <Button key="jobs" onClick={() => navigate("/jobs")}>
          计划与重新同步
        </Button>,
        <Button
          key="refresh"
          type="primary"
          loading={stats.isFetching}
          onClick={() => stats.refetch()}
        >
          刷新统计
        </Button>,
      ]}
    >
      <MarketCoverage />
      {stats.error && <Alert type="error" message={stats.error.message} />}
      <Card style={{ marginBottom: 16 }}>
        <Space wrap size={40}>
          {[
            ["有记录的数据集", rows.filter((r) => r.latest).length],
            ["暂无记录", rows.filter((r) => !r.latest).length],
            ["近期写入行数", rows.reduce((n, r) => n + (r.written ?? 0), 0)],
            ["跳过子项", rows.reduce((n, r) => n + (r.skipped ?? 0), 0)],
            ["失败子项", issues.reduce((n, r) => n + (r.failed ?? 0), 0)],
          ].map(([title, value]) => (
            <Statistic
              key={title}
              title={title}
              value={value}
              loading={stats.isLoading}
            />
          ))}
        </Space>
      </Card>
      <Card title="数据集状态">
        <Space wrap style={{ marginBottom: 12 }}>
          <Input
            allowClear
            aria-label="搜索数据集"
            placeholder="搜索数据集"
            onChange={(e) => search(e.target.value)}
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
              fixed: "left",
              width: 125,
            },
            {
              title: "最新日期",
              dataIndex: "latest",
              render: (v) => v ?? "暂无记录",
              sorter: (a, b) => (a.latest ?? "").localeCompare(b.latest ?? ""),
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
                sorter: (a: Metric, b: Metric) => (a[key] ?? 0) - (b[key] ?? 0),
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
    </PageContainer>
  );
}

interface Row {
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
export function DailyPage({
  navigate,
  colorScheme,
}: Navigation & { colorScheme: PriceColorScheme }) {
  const [wide, scope] = useState(false);
  const [keyword, search] = useState("");
  const [dates, range] = useState<string[]>([]);
  const [page, go] = useState(1);
  const [selected, select] = useState<string[]>([]);
  const [detail, open] = useState<Row>();
  const [pending, confirm] = useState<Gap[]>([]);
  const params = new URLSearchParams({
    universe: String(wide),
    keyword,
    page: String(page),
  });
  if (dates[0]) params.set("lower", dates[0]);
  if (dates[1]) params.set("upper", dates[1]);
  const url = "daily-data?" + params;
  const summary = useQuery({
    queryKey: ["collection", url],
    queryFn: () => request<Summary>(url),
  });
  const data = summary.data;
  const bars = useQuery({
    queryKey: ["collection", url, detail?.symbol],
    enabled: !!detail,
    queryFn: () =>
      request<{ bars: Bar[] }>(
        url + "&symbol=" + encodeURIComponent(detail!.symbol),
      ),
  });
  const repair = useMutation({
    mutationFn: (items: Gap[]) =>
      request<{ id: number }>("daily-data/repair/run", "POST", {
        universe: wide,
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
    <PageContainer
      title="日线数据"
      extra={[
        <Button key="monitor" onClick={() => navigate("/monitor")}>
          数据监控
        </Button>,
        <Button key="tasks" onClick={() => navigate("/tasks")}>
          任务中心
        </Button>,
        <Button
          key="reload"
          loading={summary.isFetching}
          onClick={() => {
            reset(page);
            summary.refetch();
          }}
        >
          刷新数据
        </Button>,
      ]}
    >
      <Card>
        <Space wrap style={{ marginBottom: 16 }}>
          <Segmented
            value={wide ? "全市场 A 股" : "我的自选"}
            options={["我的自选", "全市场 A 股"]}
            onChange={(v) => {
              scope(v === "全市场 A 股");
              reset();
            }}
          />
          <Input.Search
            allowClear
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
            message={
              "请先在「" +
              (wide ? "全市场行情" : "行情与交易") +
              "」计划中配置日线。"
            }
            action={<Button onClick={() => navigate("/jobs")}>配置计划</Button>}
          />
        ) : (
          <>
            <Typography.Paragraph type="secondary">
              {data?.lo} 至 {data?.hi} ·
              完整率仅核对已知开市日，排除已知停牌。日历未知时可能存在未识别缺口。
              {data && !data.repairable && " CSV 来源请通过文件导入补齐。"}
            </Typography.Paragraph>
            <Table<Row>
              rowKey="symbol"
              size="small"
              loading={summary.isFetching}
              scroll={{ x: 1080 }}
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
                  title: "完整率",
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
        title={detail?.name + " " + detail?.symbol + " · 不复权日线"}
        open={!!detail}
        onClose={() => open(undefined)}
      >
        {detail && (
          <>
            <Typography.Title level={5}>
              疑似缺口 · {detail.missing.length} 天
            </Typography.Title>
            <div style={{ maxHeight: 160, overflow: "auto", marginBottom: 20 }}>
              {detail.missing.map((day) => (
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
    </PageContainer>
  );
}
