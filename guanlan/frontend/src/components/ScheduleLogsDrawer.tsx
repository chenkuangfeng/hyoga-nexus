import { datasetLabel } from "../collection";
import { DatasetsPage } from "../pages/DatasetsPage";
import { useLogRows } from "./executionLogs";
import type { Clock } from "./ScheduleConfigDrawer";

import { useState } from "react";
import { queryClient, request } from "../api";
import {
  Alert,
  App,
  Progress,
  Empty,
  Spin,
  Segmented,
  Button,
  Drawer,
  Space,
  Table,
  Tag,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { useMutation, useQuery } from "@tanstack/react-query";

import { providerName } from "../providers";
import type { Job, DatasetProgress } from "../types";

export const JOB_STATE_META: Record<
  string,
  {
    text: string;
    color: "processing" | "success" | "error" | "warning" | "default";
  }
> = {
  queued: { text: "排队中", color: "default" },
  running: { text: "运行中", color: "processing" },
  succeeded: { text: "已完成", color: "success" },
  failed: { text: "失败", color: "error" },
  partial: { text: "部分完成", color: "warning" },
  cancelled: { text: "已取消", color: "default" },
};

const skipLabels: Record<string, string> = {
  missing_daily: "缺少日线，未计算",
  no_new_bars: "日线及计算依据未变化",
  covered: "已有覆盖",
  resumed: "断点恢复",
  market_closed: "市场休市",
};

export const ITEM_ERROR_LABELS: Record<string, string> = {
  circuit_open: "连续网络故障，入口暂时停用",
  status_memory_limit: "交易状态写入内存不足",
  capacity: "仓库剩余空间不足",
  invalid_response: "来源返回格式异常",
  incomplete: "数据不完整",
  identity: "证券身份不匹配",
  recovered: "异常后恢复",
  retry: "请求重试",
  directory_unavailable: "板块目录未就绪，请检查目录采集后重新执行基础数据",
  missing_file: "缺少本地文件",
  missing_date: "缺少业务日期",
  invalid_batch: "重复业务键或超过批次上限",
  missing_field: "缺少必填字段",
  unverified_source: "当前来源暂不支持",
  credential_missing: "请在来源管理中配置平台凭据及服务端主密钥",
  credential_invalid: "无法使用凭据，请检查主密钥或更换平台凭据",
  source_rejected: "平台拒绝请求，请检查凭据、权限及额度",
  source_disabled: "来源已停用",
  unsupported_source: "当前来源暂不支持所选数据集或市场",
  rate_limited: "请求受限",
  network_error: "网络异常",
  scope_changed: "清单已变化",
  no_data: "该区间未返回数据",
  closed_day: "执行截止日休市，区间未返回数据",
};

export function formatDuration(
  created: string,
  finishedAt?: string | null,
): string {
  if (!finishedAt) return "—";
  const ms = new Date(finishedAt).getTime() - new Date(created).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return rem ? `${mins}m ${rem}s` : `${mins}m`;
}

/** 同一指标的错误直接占一整行，不显示逐股采集明细。 */
function errorSummary(row: DatasetProgress) {
  const failed = new Set(
    row.issues.flatMap((issue) =>
      (issue.details ?? []).filter((d) => d.failed).map((d) => d.symbol),
    ),
  );
  const summary = row.issues
    .map(
      (issue) =>
        (issue.provider ? providerName(issue.provider) + " · " : "") +
        (ITEM_ERROR_LABELS[issue.reason] ?? issue.reason) +
        " × " +
        issue.count,
    )
    .join("、");
  if (!failed.size) return summary;
  const examples = [...failed].slice(0, 12).join("、");
  return (
    summary +
    " · 最终失败 " +
    failed.size +
    " 只（" +
    examples +
    (failed.size > 12 ? "…" : "") +
    "）"
  );
}

function metricState(job: Job, row?: DatasetProgress) {
  if (!row) return job.state;
  const done = row.success + row.failed + row.skipped;
  if (row.total && done === row.total)
    return !row.failed
      ? "succeeded"
      : row.failed === done
        ? "failed"
        : "partial";
  if (job.state === "running" && !row.current && row.checking == null)
    return "queued";
  return job.state;
}

/** 步骤仅在运行时显示，旧快照没有写入量时不推测新增条数。 */
function stepLabel(state: string, row?: DatasetProgress) {
  if (state === "queued") return "等待执行";
  if (state === "running") {
    if (!row) return "正在初始化";
    if (row.checking != null) return "检查数据覆盖 · 已查 " + row.checking;
    const step = row.step ?? (row.provider ? "fetch" : "check");
    const action = {
      write: "写入数据",
      calculate: "本地计算",
      read: "读取本地数据",
      fallback: "切换备用源",
      retry: "第 " + row.retries + " 次重试",
      fetch: "获取数据",
      check: "检查数据覆盖",
    }[step];
    return [
      row.days_total && row.daily_covered != null
        ? `截面 ${row.days_done ?? 0}/${row.days_total} 交易日`
        : action,
      row.provider && providerName(row.provider),
      row.status_day ?? row.current,
      row.batch_done != null && row.batch_size
        ? `本批 ${row.batch_done}/${row.batch_size} 只`
        : null,
      row.status_day && row.written != null
        ? `已写入 ${row.written.toLocaleString()} 条`
        : null,
    ]
      .filter(Boolean)
      .join(" · ");
  }
  if (row?.received && row.inserted != null && row.updated != null &&
      row.inserted + row.updated === row.written) {
    return [
      row.requests != null && `请求 ${row.requests} 次`,
      `接收 ${row.received.toLocaleString()} 条`,
      `新增 ${row.inserted.toLocaleString()}`,
      `修订 ${row.updated.toLocaleString()}`,
      `未变化 ${(row.received - row.written).toLocaleString()}`,
    ].filter(Boolean).join(" · ");
  }
  if (row?.written) return "写入 " + row.written.toLocaleString() + " 条";
  if (state === "cancelled") return "已停止";
  if (row?.failed) return "失败 " + row.failed + " " + row.unit;
  if (row?.total && row.skip_reasons?.missing_daily === row.total)
    return "缺少日线，未计算";
  if (row?.skipped && row.skipped === row.total) return "全部跳过";
  return row?.written === 0
    ? "无新增或修订"
    : (JOB_STATE_META[state]?.text ?? "—");
}

/** 按执行批次展示历史，组内直接列出各指标。停止操作始终作用于整个后台任务。 */
export function IndicatorLogs({
  jobs,
  names,
  pendingPath,
  onCancelJob,
  loading,
  busy,
}: {
  jobs: Job[];
  names?: Map<string, string>;
  pendingPath?: string;
  onCancelJob: (id: number) => void;
  loading: boolean;
  busy?: boolean;
}) {
  const rows = useLogRows(jobs);
  const [preview, setPreview] = useState<{
    dataset: string;
    universe: boolean;
  }>();
  const [filter, setFilter] = useState("全部");
  const { message } = App.useApp();
  const retry = useMutation({
    mutationFn: async ({
      code,
      id,
      dataset,
    }: {
      code: string;
      id: number;
      dataset: string;
    }) => {
      const path = "plans/" + code + "/diagnostics";
      const report = await request<{ snapshot: unknown }>(path);
      if (!report) throw new Error("无法读取计划诊断");
      const query = new URLSearchParams({
        retry: "true",
        retry_job: String(id),
        retry_dataset: dataset,
      });
      return request<{ ids: number[] }>(
        path + "?" + query,
        "POST",
        report.snapshot,
      );
    },
    onSuccess: (result) => {
      if (result)
        message.success("重试任务 #" + result.ids.join("、#") + " 已提交");
      for (const queryKey of [
        ["workspace"],
        ["schedule-logs"],
        ["collection", "plans"],
      ])
        void queryClient.invalidateQueries({ queryKey });
    },
    onError: (error: Error) => message.error(error.message),
  });
  const startDataset = useMutation({
    mutationFn: ({
      code,
      dataset,
      selectedId,
    }: {
      code: string;
      dataset: string;
      selectedId?: number;
    }) =>
      request(
        selectedId
          ? "selected-stocks/" + selectedId + "/run"
          : "plans/" + code + "/run?dataset=" + encodeURIComponent(dataset),
        "POST",
      ),
    onSuccess: () => {
      message.success("数据集采集任务已提交");
      for (const queryKey of [
        ["workspace"],
        ["schedule-logs"],
        ["collection", "plans"],
      ])
        void queryClient.invalidateQueries({ queryKey });
    },
    onError: (e: Error) => message.error(e.message),
  });
  const latest = new Map<string, number>();
  for (const job of jobs)
    if (job.schedule_code)
      latest.set(
        job.schedule_code,
        Math.max(job.id, latest.get(job.schedule_code) ?? 0),
      );
  const records = rows
    .map(({ job, metric, first }) => ({
      job,
      metric,
      state: metricState(job, metric),
      key: JSON.stringify([job.id, metric?.dataset]),
      message: [
        metric && errorSummary(metric),
        first && job.error && (ITEM_ERROR_LABELS[job.error] ?? job.error),
      ]
        .filter(Boolean)
        .join(" · "),
    }))
    .filter(
      ({ state }) =>
        filter === "全部" ||
        (filter === "执行中" && ["running", "queued"].includes(state)) ||
        (filter === "异常" && ["partial", "failed"].includes(state)) ||
        (filter === "已完成" && state === "succeeded"),
    );
  // 一次触发可能拆为多项后台任务，使用服务端批次标识，避免合并同一秒内的不同执行。
  const grouped = new Map<number, typeof records>();
  for (const row of records) {
    const id = row.job.batch_id ?? row.job.id;
    const group = grouped.get(id);
    if (group) group.push(row);
    else grouped.set(id, [row]);
  }
  const batches = [...grouped].sort(([a], [b]) => b - a);
  const renderBatch = (items: typeof records) => (
    <Table
      size="small"

      scroll={{ x: names ? 1260 : 1100 }}
      dataSource={items}
      pagination={{ defaultPageSize: 30, hideOnSinglePage: true }}
      locale={{ emptyText: "暂无执行日志" }}
      expandable={{
        rowExpandable: (r) => Boolean(r.message || r.metric?.messages?.length),
        expandedRowRender: (r) => (
          <div>
            {r.message && <div className="gl-log-error">{r.message}</div>}
            {r.metric?.messages
              ?.slice()
              .reverse()
              .map((m, i) => (
                <div
                  key={i}
                  style={{ padding: "3px 0", overflowWrap: "anywhere" }}
                >
                  {new Date(m.at).toLocaleTimeString()} ·{" "}
                  {m.provider && providerName(m.provider)} {m.action}
                  {Object.entries(m.params ?? {}).map(
                    ([key, value]) => " · " + key + "=" + value,
                  )}
                  {m.received != null && " · 返回 " + m.received + " 条"}
                  {m.written != null && " · 写入 " + m.written + " 条"}
                </div>
              ))}
          </div>
        ),
      }}
      columns={[
        {
          title: "数据集",
          width: 132,
          fixed: "left",
          render: (_, { job, metric }) =>
            metric ? (
              <Button
                type="link"
                size="small"
                style={{
                  padding: 0,
                  height: "auto",
                  whiteSpace: "normal",
                  textAlign: "left",
                }}
                title={"查看" + metric.dataset + "的全部本地记录"}
                onClick={() =>
                  setPreview({
                    dataset: metric.dataset,
                    universe:
                      job.schedule_code === "universe" ||
                      job.schedule_code === "quotes",
                  })
                }
              >
                {datasetLabel(metric.dataset)}
              </Button>
            ) : job.kind === "daily" ? (
              "日线"
            ) : job.kind === "preview" ? (
              "历史预览"
            ) : job.watchlist_refresh ? (
              "自选行情刷新"
            ) : ["queued", "running"].includes(job.state) ? (
              "等待指标"
            ) : (
              "无指标记录"
            ),
        },
        {
          title: "编号",
          width: 68,
          render: (_, { job }) => job.id,
        },
        ...(names
          ? [
              {
                title: "所属计划",
                render: (_: unknown, { job }: { job: Job }) =>
                  [
                    job.plan_codes
                      ?.map((code) => names.get(code) ?? code)
                      .join("、"),
                    job.stock_symbol,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "独立任务",
              },
            ]
          : []),
        {
          title: "耗时",
          width: 75,
          render: (_, { job, metric }) =>
            metric && Number.isFinite(metric.seconds)
              ? metric.seconds + "s"
              : formatDuration(job.created, job.finished_at),
        },
        {
          title: "状态",
          width: 104,
          render: (_, { state }) => (
            <Tag color={JOB_STATE_META[state]?.color}>
              {JOB_STATE_META[state]?.text ?? state}
            </Tag>
          ),
        },
        {
          title: "当前步骤 / 结果",
          width: 252,
          render: (_, { state, metric }) => stepLabel(state, metric),
        },
        {
          title: "已处理 / 总数",
          width: 152,
          render: (_, { metric, state }) => {
            if (
              metric?.daily_covered != null &&
              (state === "running" || state === "succeeded")
            ) {
              if (metric.checking != null)
                return `已核对 ${metric.checking} / ${metric.total} 只，已覆盖 ${metric.daily_covered} 只`;
              const filled = metric.daily_filled ?? 0;
              const done = metric.daily_covered + filled;
              return (
                <div>
                  <div>
                    {done} / {metric.total} 只
                  </div>
                  <div>
                    已覆盖 {metric.daily_covered} · 补齐 {filled}
                  </div>
                  {done < metric.total && (
                    <div>剩余 {metric.total - done} 只</div>
                  )}
                </div>
              );
            }
            return metric?.status_day && metric.days_total != null
              ? `${metric.days_done ?? 0} / ${metric.days_total} 交易日`
              : metric
                ? [
                    metric.success + metric.failed + metric.skipped,
                    metric.total,
                  ].join(" / ") +
                  " " +
                  metric.unit
                : "—";
          },
        },
        ...(["success", "skipped", "failed"] as const).map((field, index) => ({
          title: ["成功", "跳过", "失败"][index],
          width: 65,
          render: (_: unknown, { metric }: { metric?: DatasetProgress }) =>
            field === "skipped" && metric?.skipped && metric.skip_reasons ? (
              <span
                title={Object.entries(metric.skip_reasons)
                  .map(([key, count]) => `${skipLabels[key] ?? key} ${count}`)
                  .join("，")}
              >
                {metric.skipped}
              </span>
            ) : (
              (metric?.[field] ?? "—")
            ),
        })),
        {
          title: "操作",
          width: 94,
          render: (_, { job, metric, state }) => {
            const code = job.plan_codes?.[0];
            if (
              job.unit_dataset &&
              metric &&
              !["queued", "running"].includes(job.state) &&
              code
            )
              return (
                <Button
                  size="small"
                  disabled={startDataset.isPending}
                  onClick={() =>
                    startDataset.mutate({
                      code,
                      dataset: metric.dataset,
                      selectedId: job.selected_origin ? job.id : undefined,
                    })
                  }
                >
                  启动采集
                </Button>
              );
            if (
              metric?.failed &&
              code &&
              job.schedule_code &&
              latest.get(job.schedule_code) === job.id &&
              ["partial", "failed"].includes(job.state)
            ) {
              return (
                <Button
                  size="small"
                  disabled={retry.isPending || busy || Boolean(pendingPath)}
                  onClick={() =>
                    retry.mutate({
                      code,
                      id: job.id,
                      dataset: metric.dataset,
                    })
                  }
                >
                  重试失败
                </Button>
              );
            }
            return (
              ["queued", "running"].includes(state) && (
                <Button
                  size="small"
                  danger
                  title={
                    job.unit_dataset
                      ? "停止当前数据集"
                      : "停止任务 #" + job.id + " 下的所有指标"
                  }
                  disabled={busy || Boolean(pendingPath)}
                  loading={pendingPath === "jobs/" + job.id + "/cancel"}
                  onClick={() => onCancelJob(job.id)}
                >
                  {job.unit_dataset ? "停止采集" : "停止任务"}
                </Button>
              )
            );
          },
        },
      ]}
    />
  );
  return (
    <>
      <Segmented
        aria-label="筛选指标状态"
        size="small"
        style={{ marginBottom: 10 }}
        options={["全部", "执行中", "异常", "已完成"]}
        value={filter}
        onChange={(v) => setFilter(String(v))}
      />
      {loading ? (
        <Spin />
      ) : !batches.length ? (
        <Empty description="暂无执行日志" />
      ) : (
        <Table
          size="small"
          rowKey="id"
          scroll={{ x: 980 }}
          pagination={{ pageSize: 15, hideOnSinglePage: true }}
          dataSource={batches.map(([id, items]) => {
            const start = items[0].job;
            const plans = [
              ...new Set(items.flatMap((r) => r.job.plan_codes ?? [])),
            ];
            const title =
              plans.map((code) => names?.get(code) ?? code).join("、") ||
              (start.watchlist_refresh ? "自选行情" : "独立采集");
            const states = new Set(items.map((r) => r.state));
            const state = states.has("running")
              ? "running"
              : states.has("queued")
                ? "queued"
                : states.size > 1
                  ? "partial"
                  : items[0].state;
            const jobs = [
              ...new Map(items.map((r) => [r.job.id, r.job])).values(),
            ];
            const percent = Math.floor(
              jobs.reduce((n, j) => n + j.progress, 0) / jobs.length,
            );
            return {
              id,
              items,
              title,
              start,
              state,
              percent,
              success: items.reduce((n, r) => n + (r.metric?.success ?? 0), 0),
              skipped: items.reduce((n, r) => n + (r.metric?.skipped ?? 0), 0),
              failed: items.reduce((n, r) => n + (r.metric?.failed ?? 0), 0),
              written: items.reduce((n, r) => n + (r.metric?.written ?? 0), 0),
            };
          })}
          expandable={{ expandedRowRender: (r) => renderBatch(r.items) }}
          columns={[
            {
              title: "采集计划",
              width: 190,
              render: (_, r) => (
                <strong>
                  {r.title}
                  {r.start.selected_origin === "dragon"
                    ? " · 龙虎榜选股"
                    : r.start.selected_origin === "watch"
                      ? " · 自选选股"
                      : ""}
                </strong>
              ),
            },
            { title: "执行批次", width: 98, render: (_, r) => "#" + r.id },
            {
              title: "开始时间",
              width: 186,
              render: (_, r) => new Date(r.start.created).toLocaleString(),
            },
            {
              title: "状态",
              width: 93,
              render: (_, r) => (
                <Tag color={JOB_STATE_META[r.state]?.color}>
                  {JOB_STATE_META[r.state]?.text}
                </Tag>
              ),
            },
            {
              title: "进度",
              width: 132,
              render: (_, r) => (
                <Progress
                  size="small"
                  percent={r.percent}
                  status={r.failed ? "exception" : undefined}
                />
              ),
            },
            { title: "数据集", render: (_, r) => r.items.length },
            { title: "成功", dataIndex: "success" },
            { title: "跳过", dataIndex: "skipped" },
            { title: "失败", dataIndex: "failed" },
            { title: "写入", dataIndex: "written" },
          ]}
        />
      )}
      <Drawer
        title={
          (preview ? datasetLabel(preview.dataset) : "") + " · 全部本地数据"
        }
        width="min(1500px, 100vw)"
        open={!!preview}
        onClose={() => setPreview(undefined)}
        destroyOnClose
      >
        {preview && <DatasetsPage key={preview.dataset} preview={preview} />}
      </Drawer>
    </>
  );
}

interface ScheduleLogsDrawerProps {
  task: Clock | null;
  pendingPath?: string;
  read: <T = unknown>(path: string) => Promise<T | null>;
  onClose: () => void;
  onCancelJob: (jobId: number) => void;
}

/**
 * 单项计划任务专属历史执行日志抽屉。
 * 支持按计划任务拉取最近 30 次执行记录，逐行展示指标，并直接中止在途任务。
 */
export function ScheduleLogsDrawer({
  task,
  pendingPath,
  read,
  onClose,
  onCancelJob,
}: ScheduleLogsDrawerProps) {
  const { data, error, isLoading, refetch } = useQuery<Job[] | null>({
    queryKey: ["schedule-logs", task?.code],
    enabled: Boolean(task),
    queryFn: () => read<Job[]>(`plans/${task!.code}/logs`),
    // 当前计划已有进度轮询。仅当日志先于工作台发现其他活动任务时补查。
    refetchInterval: (q) =>
      q.state.data?.some(
        (j) =>
          !task?.active.some((a) => a.id === j.id) &&
          ["queued", "running"].includes(j.state),
      )
        ? 2000
        : false,
  });

  return (
    <Drawer
      width="min(1600px, 100vw)"
      open={Boolean(task)}
      title={task ? `历史执行日志 · ${task.name}` : "历史执行日志"}
      onClose={onClose}
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined spin={isLoading} />}
          onClick={() => void refetch()}
        >
          刷新日志
        </Button>
      }
    >
      {task && (
        <div style={{ minWidth: 0 }}>
          <div className="gl-log-drawer-meta" style={{ marginBottom: 12 }}>
            <Space size={8} wrap>
              <Tag color="geekblue">采集计划</Tag>
              {task.managed && <Tag>{task.summary}</Tag>}
              {task.managed && (
                <Tag color={task.enabled ? "success" : "default"}>
                  {task.enabled ? "自动调度已启用" : "自动调度已停用"}
                </Tag>
              )}
            </Space>
          </div>

          {error && !data ? (
            <Alert type="warning" showIcon message="历史日志读取失败" />
          ) : (
            <IndicatorLogs
              names={new Map([[task.code, task.name]])}
              jobs={data ?? []}
              loading={isLoading}
              pendingPath={pendingPath}
              onCancelJob={onCancelJob}
            />
          )}
        </div>
      )}
    </Drawer>
  );
}
