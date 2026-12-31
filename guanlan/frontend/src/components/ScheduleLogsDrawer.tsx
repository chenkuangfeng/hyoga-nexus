import { useLogRows } from "./executionLogs";
import type { Clock } from "./ScheduleConfigDrawer";

import { Alert, Button, Drawer, Space, Table, Tag } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";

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
  return row.issues
    .map(
      (issue) =>
        (issue.provider ? providerName(issue.provider) + " · " : "") +
        (ITEM_ERROR_LABELS[issue.reason] ?? issue.reason) +
        " × " +
        issue.count,
    )
    .join("、");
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
  const records = rows.map(({ job, metric, first }) => ({
    job,
    metric,
    key: JSON.stringify([job.id, metric?.dataset]),
    message: [
      metric && errorSummary(metric),
      first && job.error && (ITEM_ERROR_LABELS[job.error] ?? job.error),
      job.research?.detail,
    ]
      .filter(Boolean)
      .join(" · "),
  }));
  return (
    <Table
      size="small"
      loading={loading}
      scroll={{ x: names ? 1070 : 940 }}
      dataSource={records}
      pagination={{ defaultPageSize: 30, hideOnSinglePage: true }}
      locale={{ emptyText: "暂无执行日志" }}
      expandable={{
        showExpandColumn: false,
        expandedRowKeys: records.filter((r) => r.message).map((r) => r.key),
        expandedRowRender: (r) => (
          <div className={r.job.research ? "gl-log-attempts" : "gl-log-error"}>
            {r.message}
          </div>
        ),
      }}
      columns={[
        {
          title: "指标",
          render: (_, { job, metric }) =>
            metric?.dataset ??
            job.research?.market ??
            (job.kind === "daily"
              ? "日线"
              : job.kind === "preview"
                ? "历史预览"
                : job.watchlist_refresh
                  ? "自选行情刷新"
                  : ["queued", "running"].includes(job.state)
                    ? "等待指标"
                    : "无指标记录"),
        },
        {
          title: "编号",
          width: 68,
          render: (_, { job }) => (job.research ? "—" : job.id),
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
          render: (_, { job, metric }) => {
            let state = job.state;
            if (metric) {
              const done = metric.success + metric.failed + metric.skipped;
              if (metric.total && done === metric.total)
                state = !metric.failed
                  ? "succeeded"
                  : metric.failed === done
                    ? "failed"
                    : "partial";
              else if (
                state === "running" &&
                !done &&
                !metric.current &&
                metric.checking == null
              )
                state = "queued";
            }
            const meta = JOB_STATE_META[state];
            return <Tag color={meta?.color}>{meta?.text ?? state}</Tag>;
          },
        },
        ...(["success", "skipped", "failed"] as const).map((field, index) => ({
          title: ["成功", "跳过", "失败"][index],
          width: 65,
          render: (_: unknown, { metric }: { metric?: DatasetProgress }) =>
            metric?.[field] ?? "—",
        })),
        {
          title: "操作",
          width: 94,
          render: (_, { job }) =>
            ["queued", "running"].includes(job.state) && (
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
            ),
        },
      ]}
    />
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
      width="min(1080px, 100vw)"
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
        <Space direction="vertical" size={14} style={{ width: "100%" }}>
          <div className="gl-log-drawer-meta">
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
        </Space>
      )}
    </Drawer>
  );
}
