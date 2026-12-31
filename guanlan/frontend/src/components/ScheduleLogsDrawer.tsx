import { groupExecutions } from "./executionLogs";
import type { Clock } from "./ScheduleConfigDrawer";
import { useState } from "react";
import {
  Pagination,
  Checkbox,
  Alert,
  Button,
  Drawer,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { ReloadOutlined, StopOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { JobProgress, useProgress } from "./JobProgress";
import { providerName } from "../providers";
import type { DatasetProgress, Job, JobResultItem } from "../types";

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

const SKIP_LABELS: Record<string, string> = {
  suspended: "当日停牌",
  delisted: "已退市",
  not_listed: "尚未上市",
  covered: "已覆盖或无需补采",
  gap_unavailable: "当前无可补采缺口",
  no_new_bars: "没有新增日线",
  confirmed_empty: "来源已确认该区间无相关记录",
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

/** 兼容历史记录中已拼入“市场 · 指标”的标签；纯证券代码不能推断指标。 */
function datasetName(item: JobResultItem) {
  return item.dataset?.trim() || item.symbol?.split(" · ")[1]?.trim();
}

/** 两处日志共用最终失败项，换源成功的尝试只在明细展示。 */
export function JobLogStatus({ job }: { job: Job }) {
  const meta = JOB_STATE_META[job.state] ?? { text: job.state, color: "default" };
  const failed = new Set<string>();
  for (const child of job.subtasks ?? [job]) for (const item of child.result ?? []) {
    if (!item.error) continue;
    const name = datasetName(item);
    if (name) failed.add(name);
  }
  return (
    <>
      <Tag color={meta.color}>{meta.text}</Tag>
      {failed.size > 0 && (
        <div style={{ marginTop: 4, whiteSpace: "normal", overflowWrap: "anywhere" }}>
          <Typography.Text type="danger">失败指标：{[...failed].join("、")}</Typography.Text>
        </div>
      )}
    </>
  );
}

/** 排队期间也可保持展开，轮询收到首份快照后自动显示。 */
export function hasJobDetails(job: Job) {
  return Boolean(job.subtasks || job.result?.length || job.error || job.dataset_progress?.length ||
    job.state === "running" || job.state === "queued");
}

/** 汇总按任务计数，不用其中一个子任务的进度冒充整体进度。 */
export function ExecutionProgress({ job }: { job: Job }) {
  if (!job.subtasks) return <JobProgress job={job} />;
  const counts = new Map<string, number>();
  for (const child of job.subtasks) {
    counts.set(child.state, (counts.get(child.state) ?? 0) + 1);
  }
  return <span>{job.subtasks.length} 个子任务<br />
    {[...counts].map(([key, n]) => n + " " + (JOB_STATE_META[key]?.text ?? key)).join(" · ")}
  </span>;
}

const taskNames: Record<string, string> = {
  universe: "全市场行情", prices: "自选行情", boards: "板块数据",
  flows: "资金流向", reference: "基础资料",
};

/** 展开后才能对具体任务发起停止，避免误操作同批其他任务。 */
export function renderJobExpandedRow(job: Job, cancel: (id: number) => void, pending?: string) {
  if (!job.subtasks) return <ExecutionDetails job={job} />;
  return <Space direction="vertical" style={{ width: "100%" }}>
    {job.subtasks.map(child => <div key={child.id}>
      <Space wrap>
        <strong>#{child.id} {taskNames[child.schedule_code ?? ""] ?? child.schedule_code}</strong>
        <JobLogStatus job={child} />
        <span style={{ display: "inline-block", width: 130 }}><JobProgress job={child} /></span>
        {["running", "queued"].includes(child.state) &&
          <Button size="small" danger disabled={Boolean(pending)}
            onClick={() => cancel(child.id)}>停止 #{child.id}</Button>}
      </Space>
      <details>
        <summary style={{ cursor: "pointer" }}>指标进度与采集明细</summary>
        <ExecutionDetails job={child} />
      </details>
    </div>)}
  </Space>;
}

/** 复用任务级轮询，已结束和历史作业以列表快照为准。 */
function ExecutionDetails({ job }: { job: Job }) {
  const { data } = useProgress(job.id, false);
  const live = ["queued", "running"].includes(job.state) ? data : null;
  const rows = live?.dataset_progress ?? job.dataset_progress;
  const running = (live?.state ?? job.state) === "running";
  const active = running && rows?.find(row => row.current);
  const completed = active && active.success + active.skipped + active.failed;
  const processed = active && completed ? completed - (active.restored ?? 0) : 0;
  const rate = active && active.seconds > 0 ? processed / active.seconds : 0;
  const checking = running && rows?.find(row => row.checking != null);
  if (!rows?.length) {
    return job.result?.length || job.error ? <ResultItems job={job} /> : <span>等待采集进度…</span>;
  }
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      {checking && <Typography.Text strong>
        正在核对{checking.dataset}历史覆盖 · {checking.checking} / {checking.total} 只
      </Typography.Text>}
      {active && <Typography.Text strong>
        正在处理 {active.dataset} · {active.status_day
          ? <>{active.status_day} · 本日待补 {active.batch_size} 只 · 已覆盖 {active.days_done} / {active.days_total} 个交易日</>
          : active.current}
        {active.provider && " · " + providerName(active.provider)}
        {!active.status_day && rate > 0 && completed && <> · {rate.toFixed(2)} {active.unit}/秒 · 本阶段预计剩余 {Math.ceil((active.total - completed) / rate)} 秒</>}
      </Typography.Text>}
      <Table<DatasetProgress>
        size="small"
        rowKey={row => row.dataset + ":" + row.phase}
        pagination={false}
        scroll={{ x: 630 }}
        dataSource={rows}
        columns={[
          { title: "数据集", dataIndex: "dataset", render: (_, row) => <>
            {row.dataset}{row.phase === "current" ? "（当日）" : row.phase === "history" ? "（历史维护）" : ""}
            {!!row.unknown_listing && <div title="缺少上市日期的证券仍按实收检查，不据此跳过">
              上市日期缺失 {row.unknown_listing}</div>}
          </> },
          { title: "状态", render: (_, row) => {
            const done = row.success + row.skipped + row.failed;
            if (done === row.total) return row.failed ? <Tag color="warning">有失败</Tag> : "已完成";
            if (row.checking != null && running) return "核对中";
            if (active === row) return <Tag color="processing">运行中</Tag>;
            return running ? "等待中" : "未完成";
          }},
          { title: "已处理 / 总数", render: (_, row) =>
            (row.success + row.skipped + row.failed) + " / " + row.total + " " + row.unit },
          { title: "成功", dataIndex: "success" },
          { title: "跳过", render: (_, row) => <>
            {row.skipped}
            {Object.entries(row.skip_reasons ?? {}).map(([key, count]) =>
              <div key={key}>{SKIP_LABELS[key]} {count}</div>)}
            {!!row.restored && <div>已覆盖 {row.restored}</div>}
          </> },
          { title: "剩余", render: (_, row) => row.total - row.success - row.skipped - row.failed },
          { title: "失败", dataIndex: "failed" },
          { title: "耗时", render: (_, row) => row.seconds < 60 ? row.seconds + "s" :
            Math.floor(row.seconds / 60) + "m " + Math.floor(row.seconds % 60) + "s" },
        ]}
        expandable={{
          rowExpandable: row => Boolean(row.issues.length),
          expandedRowRender: row => <DatasetIssues row={row} />,
        }}
      />
      {job.error && <Typography.Text type="danger">{job.error}</Typography.Text>}
      {!!job.result?.length && <details>
        <summary style={{ cursor: "pointer" }}>采集结果（{job.result.length} 项）</summary>
        <ResultItems job={job} />
      </details>}
    </Space>
  );
}

/** 同股跨来源重试只在最终失败列表中出现一次，尝试详情按需展开。 */
function DatasetIssues({ row }: { row: DatasetProgress }) {
  const failed = new Set(row.issues.flatMap(issue =>
    (issue.details ?? []).filter(detail => detail.failed).map(detail => detail.symbol)));
  return <>
    {failed.size > 0 && <div>
      <Typography.Text type="danger">最终失败 {failed.size} 只</Typography.Text>
      <div style={{ maxHeight: 120, overflow: "auto" }}>{[...failed].join("、")}</div>
    </div>}
    {row.issues.map(issue => <details key={issue.provider + ":" + issue.reason}>
      <summary style={{ cursor: "pointer" }}>
        {issue.provider && providerName(issue.provider) + " · "}
        {ITEM_ERROR_LABELS[issue.reason] ?? issue.reason} × {issue.count}
      </summary>
      <IssueDetails issue={issue} />
    </details>)}
  </>;
}

/** 运行中随摘要更新，单次只渲染一页。旧任务没有逐次明细时保留原统计。 */
function IssueDetails({ issue }: { issue: DatasetProgress["issues"][number] }) {
  const [page, setPage] = useState(1);
  const size = 20;
  const details = issue.details ?? [];
  const current = Math.min(page, Math.max(1, Math.ceil(details.length / size)));
  return (
    <div style={{ paddingBlock: 4 }}>
      {details.length > 0 ? <>
        <Pagination hideOnSinglePage showSizeChanger={false} size="small"
          current={current} pageSize={size} total={details.length} onChange={setPage} />
        {details.slice((current - 1) * size, current * size).map((d, index) => (
          <div key={index}>
            <Tag color={d.failed ? "warning" : "success"}>{d.failed ? "失败" : "已恢复"}</Tag>
            {d.symbol}{d.start && " · " + d.start}{d.end && d.end !== d.start && " 至 " + d.end}
          </div>
        ))}
      </> : "仅有汇总记录"}
    </div>
  );
}

function ResultItems({ job }: { job: Job }) {
  const [page, setPage] = useState(1);
  const [onlyFailed, setOnlyFailed] = useState(false);
  const size = 30;
  const items = job.result ?? [];
  const visible = onlyFailed ? items.filter(item => item.error) : items;
  if (job.result?.length) {
    return (
      <Space
        direction="vertical"
        size={6}
        style={{ width: "100%", padding: "4px 0" }}
      >
        {items.some(item => item.error) && (
          <Checkbox checked={onlyFailed} onChange={event => {
            setOnlyFailed(event.target.checked);
            setPage(1);
          }}>只看失败项</Checkbox>
        )}
        <Pagination hideOnSinglePage showSizeChanger={false} size="small" current={page}
          pageSize={size} total={visible.length} onChange={setPage} />
        {visible.slice((page - 1) * size, page * size).map((item, index) => {
          const name = datasetName(item);
          const label = name && !item.symbol.endsWith(" · " + name)
            ? item.symbol + " · " + name
            : item.symbol;
          const attemptsText = item.attempts?.length
            ? [
                ...new Set(
                  item.attempts.map(
                    (a) =>
                      providerName(a.provider) +
                      (a.error ? `（${ITEM_ERROR_LABELS[a.error] ?? a.error}）` : "") +
                      (a.error && a.start ? ` ${a.start} 至 ${a.end ?? a.start}` : ""),
                  ),
                ),
              ].join("、")
            : "";
          const errText = item.error
            ? (ITEM_ERROR_LABELS[item.error] ?? item.error)
            : "";
          return (
            <div key={label + ":" + index} className="gl-job-detail-row">
              <Typography.Text strong>{label}</Typography.Text>
              <span>
                {" "}
                ·{" "}
                {item.skipped
                  ? SKIP_LABELS[item.skipped] ?? "已跳过"
                  : item.mode === "collection"
                    ? "实收 " + (item.received ?? "—") + " 条"
                    : item.years + " 年日线"}
              </span>
              {!item.skipped && item.written != null && (
                <span> · 新增或修订 {item.written} 条</span>
              )}
              {!!item.retries && <span> · 重试 {item.retries} 次</span>}
              {attemptsText && (
                <Typography.Text type="secondary">
                  {" "}
                  · {attemptsText}
                </Typography.Text>
              )}
              {!!item.failed?.length && <Typography.Text type="danger">
                {" · 未获取 " + item.failed.join("、")}
              </Typography.Text>}
              {errText && (
                <Tag color="warning" style={{ marginLeft: 8 }}>
                  {errText}
                </Tag>
              )}
            </div>
          );
        })}
      </Space>
    );
  }
  return <Typography.Text type="danger">{job.error}</Typography.Text>;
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
 * 支持按计划任务拉取最近 30 次执行记录、展开逐股数据源尝试与写入明细，并直接中止在途任务。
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
      q.state.data?.some((j) =>
        !task?.active.some((a) => a.id === j.id) && ["queued", "running"].includes(j.state)
      )
        ? 2000
        : false,
  });

  return (
    <Drawer
      width="min(760px, 100vw)"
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
              {task.managed && <Tag color={task.enabled ? "success" : "default"}>
                {task.enabled ? "自动调度已启用" : "自动调度已停用"}
              </Tag>}
            </Space>
          </div>

          {error && !data ? (
            <Alert type="warning" showIcon message="历史日志读取失败" />
          ) : (
            <Table<Job>
              size="small"
              rowKey="id"
              loading={isLoading}
              scroll={{ x: 820 }}
              dataSource={groupExecutions(data ?? [])}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              locale={{ emptyText: "该计划任务尚无历史执行记录" }}
              expandable={{
                rowExpandable: hasJobDetails,
                expandedRowRender: job => renderJobExpandedRow(job, onCancelJob, pendingPath),
              }}
              columns={[
                {
                  title: "编号",
                  dataIndex: "id",
                  width: 74,
                  render: (id: number) => (
                    <span className="gl-tabular">{id}</span>
                  ),
                },
                {
                  title: "触发方式",
                  dataIndex: "trigger_type",
                  width: 96,
                  render: (t?: string) => (
                    <Tag color={t === "scheduled" ? "cyan" : "default"}>
                      {t === "scheduled" ? "定时调度" : "立即执行"}
                    </Tag>
                  ),
                },
                {
                  title: "开始时间",
                  dataIndex: "created",
                  width: 170,
                  render: (v: string) => (
                    <span className="gl-tabular">
                      {new Date(v).toLocaleString()}
                    </span>
                  ),
                },
                {
                  title: "耗时",
                  key: "duration",
                  width: 78,
                  render: (_, job) => (
                    <span className="gl-tabular">
                      {formatDuration(job.created, job.finished_at)}
                    </span>
                  ),
                },
                {
                  title: "状态",
                  dataIndex: "state",
                  width: 180,
                  render: (_, job) => <JobLogStatus job={job} />,
                },
                {
                  title: "进度",
                  dataIndex: "progress",
                  width: 115,
                  render: (_, job) => (
                    <ExecutionProgress job={job} />
                  ),
                },
                {
                  title: "操作",
                  key: "actions",
                  width: 74,
                  render: (_, job) =>
                    !job.subtasks && ["queued", "running"].includes(job.state) ? (
                      <Button
                        size="small"
                        danger
                        type="link"
                        icon={<StopOutlined />}
                        disabled={Boolean(pendingPath)}
                        loading={pendingPath === `jobs/${job.id}/cancel`}
                        onClick={() => onCancelJob(job.id)}
                      >
                        停止
                      </Button>
                    ) : null,
                },
              ]}
            />
          )}
        </Space>
      )}
    </Drawer>
  );
}
