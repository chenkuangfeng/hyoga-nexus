import { DatasetsPage } from "../pages/DatasetsPage";
import { useLogRows } from "./executionLogs";
import type { Clock } from "./ScheduleConfigDrawer";

import { useState } from "react";
import { queryClient, request } from "../api";
import { Alert, App, Segmented, Button, Drawer, Space, Table, Tag } from "antd";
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

export const ITEM_ERROR_LABELS: Record<string, string> = {
  circuit_open: "连续网络故障，入口暂时停用",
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
      action,
      row.provider && providerName(row.provider),
      row.status_day ?? row.current,
    ]
      .filter(Boolean)
      .join(" · ");
  }
  if (row?.written) return "新增或修订 " + row.written.toLocaleString() + " 条";
  if (state === "cancelled") return "已停止";
  if (row?.failed) return "失败 " + row.failed + " " + row.unit;
  if (row?.skipped && row.skipped === row.total) return "全部跳过";
  return row?.written === 0
    ? "无新增或修订"
    : (JOB_STATE_META[state]?.text ?? "—");
}

/** 两处日志共用同一张扁平表。停止操作始终作用于整个后台任务。 */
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
      <Table
        key={filter}
        size="small"
        loading={loading}
        scroll={{ x: names ? 1520 : 1360 }}
        dataSource={records}
        pagination={{ defaultPageSize: 30, hideOnSinglePage: true }}
        locale={{ emptyText: "暂无执行日志" }}
        expandable={{
          showExpandColumn: false,
          expandedRowKeys: records.filter((r) => r.message).map((r) => r.key),
          expandedRowRender: (r) => (
            <div className="gl-log-error">{r.message}</div>
          ),
        }}
        columns={[
          {
            title: "指标",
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
                  {metric.dataset}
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
            title: "触发方式",
            width: 90,
            render: (_, { job }) =>
              job.trigger_type === "scheduled" ? "定时调度" : "立即执行",
          },
          {
            title: "开始时间",
            width: 178,
            render: (_, { job }) => new Date(job.created).toLocaleString(),
          },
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
            render: (_, { metric }) =>
              metric
                ? [
                    metric.success + metric.failed + metric.skipped,
                    metric.total,
                  ].join(" / ") +
                  " " +
                  metric.unit
                : "—",
          },
          ...(["success", "skipped", "failed"] as const).map(
            (field, index) => ({
              title: ["成功", "跳过", "失败"][index],
              width: 65,
              render: (_: unknown, { metric }: { metric?: DatasetProgress }) =>
                metric?.[field] ?? "—",
            }),
          ),
          {
            title: "操作",
            width: 94,
            render: (_, { job, metric, state }) => {
              const code = job.plan_codes?.[0];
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
                    title={"停止任务 #" + job.id + " 下的所有指标"}
                    disabled={busy || Boolean(pendingPath)}
                    loading={pendingPath === "jobs/" + job.id + "/cancel"}
                    onClick={() => onCancelJob(job.id)}
                  >
                    停止任务
                  </Button>
                )
              );
            },
          },
        ]}
      />
      <Drawer
        title={preview?.dataset + " · 全部本地数据"}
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
