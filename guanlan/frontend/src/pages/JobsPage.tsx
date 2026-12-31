import {TaskSummary} from "../features/shared/TaskSummary";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import type { Clock, Research } from "../components/ScheduleConfigDrawer";
import { UnifiedPlans, studyName } from "../components/UnifiedPlans";
import { ScheduleDiagnostics } from "../components/ScheduleDiagnostics";

import { groupExecutions } from "../components/executionLogs";
import { JobPoller } from "../components/JobProgress";
import { SourceManager } from "../components/SourceManager";
import { useCatalog } from "../collection";
import { useState } from "react";
import { Button, Drawer, Select, Tag } from "antd";
import { StopOutlined } from "@ant-design/icons";
import {
  PageContainer,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import {
  ExecutionProgress,
  JobLogStatus,
  ScheduleLogsDrawer,
  formatDuration,
  hasJobDetails,
  renderJobExpandedRow,
} from "../components/ScheduleLogsDrawer";
import type { Job, JobBrief, ScheduleTask } from "../types";

interface JobsPageProps {
  logsOnly: boolean;
  schedules: ScheduleTask[];
  jobs: Job[];
  busy: boolean;
  pendingPath?: string;
  read: <T = unknown>(path: string) => Promise<T | null>;
  onRefresh: () => void;
  onCancelJob: (jobId: number) => void;
}

/** 计划任务与任务中心共用进度轮询，每个页签只呈现对应表格。 */
export function JobsPage({
  logsOnly,
  schedules,
  jobs,
  busy,
  pendingPath,
  read,
  onRefresh,
  onCancelJob,
}: JobsPageProps) {
  const { data: catalog } = useCatalog(
    schedules.some((s) => s.kind === "collection"),
  );
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [inspecting, setInspecting] = useState<Clock>();
  const [logTask, setLogTask] = useState<Clock | null>(null);
  const [logFilter, setLogFilter] = useState<string>("all");

  // 最近日志只有 30 条，长任务还可能仅出现在计划的 active_job 中。
  const active = new Map<number, JobBrief>();
  for (const task of schedules) {
    if (task.active_job) active.set(task.active_job.id, task.active_job);
  }
  for (const job of jobs) {
    if (["queued", "running"].includes(job.state)) active.set(job.id, job);
  }
  const { data: clocks = [] } = useQuery({
    queryKey: ["collection", "plans"],
    queryFn: () => request<Clock[]>("plans"),
    enabled: logsOnly,
  });
  const studies = useQuery({
    queryKey: ["dragon", "plans"],
    queryFn: () => request<Research>("dragon/plans"),
    enabled: logsOnly,
    refetchInterval: 30000,
  });
  const options = [
    ...(clocks ?? []).map((c) => ({ value: c.code, label: c.name })),
    ...(studies.data?.plans ?? []).map((s) => ({
      value: s.code,
      label: studyName(s.code),
    })),
  ];
  const names = new Map(options.map((o) => [o.value, o.label]));
  // 按计划查库再截取最近记录，避免低频计划被其他计划的日志挤出。
  const byPlan = useQuery({
    queryKey: ["schedule-logs", logFilter],
    queryFn: () => request<Job[]>(`plans/${logFilter}/logs`),
    enabled: logsOnly && !!clocks?.some((c) => c.code === logFilter),
    refetchInterval: 10000,
  });
  const research: Job[] = (studies.data?.logs ?? []).map((log, i) => ({
    id: -1 - i,
    kind: "research",
    plan_codes: [log.code],
    research: log,
    created: log.updated_at,
    finished_at: log.updated_at,
    trigger_type: log.slot.includes("手动") ? "manual" : "scheduled",
    state: log.state === "完成" ? "succeeded" : "failed",
    progress: 100,
    error: null,
    result: null,
  }));
  const filteredJobs =
    logFilter === "all"
      ? [...groupExecutions(jobs), ...research]
          .sort((a, b) => Date.parse(b.created) - Date.parse(a.created))
          .slice(0, 30)
      : clocks?.some((c) => c.code === logFilter)
        ? groupExecutions(byPlan.data ?? [])
        : research.filter((j) => j.plan_codes?.includes(logFilter));

  const logColumns: ProColumns<Job>[] = [
    {
      title: "编号 / 市场",
      dataIndex: "id",
      width: 82,
      render: (_, job) => (
        <span className="gl-tabular">{job.research?.market ?? job.id}</span>
      ),
    },
    {
      title: "所属计划",
      key: "schedule_code",
      width: 160,
      render: (_, job) => {
        if (job.watchlist_refresh) return "自选行情刷新";
        if (job.stock_symbol) {
          const plans = job.plan_codes?.map(code => names.get(code)).filter(Boolean).join("、");
          return `${plans || "单股采集"} · ${job.stock_symbol}`;
        }
        return (
          job.plan_codes
            ?.map((code) => names.get(code))
            .filter(Boolean)
            .join("、") ||
          (job.kind === "daily"
            ? "历史日线"
            : job.kind === "preview"
              ? "历史预览"
              : "独立任务")
        );
      },
    },
    {
      title: "触发方式",
      dataIndex: "trigger_type",
      width: 102,
      render: (_, job) => (
        <Tag color={job.trigger_type === "scheduled" ? "cyan" : "default"}>
          {job.trigger_type === "scheduled" ? "定时调度" : "立即执行"}
        </Tag>
      ),
    },
    {
      title: "记录时间",
      dataIndex: "created",
      width: 185,
      render: (_, job) => (
        <span className="gl-tabular">
          {new Date(job.created).toLocaleString()}
        </span>
      ),
    },
    {
      title: "耗时",
      key: "duration",
      width: 80,
      render: (_, job) => (
        <span className="gl-tabular">
          {job.research ? "—" : formatDuration(job.created, job.finished_at)}
        </span>
      ),
    },
    {
      title: "状态",
      dataIndex: "state",
      width: 200,
      render: (_, job) =>
        job.research ? (
          <Tag color={job.state === "succeeded" ? "success" : "error"}>
            {job.state === "succeeded" ? "完成" : "失败"}
          </Tag>
        ) : (
          <JobLogStatus job={job} />
        ),
    },
    {
      title: "进度",
      dataIndex: "progress",
      width: 145,
      render: (_, job) => job.research?.detail ?? <ExecutionProgress job={job} />,
    },
    {
      title: "操作",
      key: "actions",
      width: 90,
      align: "right",
      render: (_, job) =>
        !job.subtasks && ["queued", "running"].includes(job.state) ? (
          <Button
            size="small"
            danger
            icon={<StopOutlined />}
            disabled={busy}
            loading={pendingPath === `jobs/${job.id}/cancel`}
            onClick={() => onCancelJob(job.id)}
          >
            取消
          </Button>
        ) : null,
    },
  ];

  return (
    <PageContainer
      title={logsOnly ? "任务中心" : "计划任务"}
      extra={
        logsOnly
          ? undefined
          : [
              <Button key="sources" onClick={() => setSourcesOpen(true)}>
                来源管理
              </Button>,
            ]
      }
    >
      <TaskSummary logs={logsOnly}/>
      {Array.from(active.values(), (job) => (
        <JobPoller key={job.id} job={job} />
      ))}
      <Drawer
        title="来源管理"
        width="min(680px, 100vw)"
        open={sourcesOpen}
        onClose={() => setSourcesOpen(false)}
      >
        {sourcesOpen && <SourceManager names={catalog?.names} />}
      </Drawer>
      {!logsOnly ? (
        <UnifiedPlans
          tasks={schedules}
          catalog={catalog}
          refresh={onRefresh}
          inspect={setInspecting}
          history={setLogTask}
        />
      ) : (
        <ProTable<Job>
          headerTitle="最近执行日志"
          rowKey={(job) =>
            job.research
              ? [
                  job.plan_codes?.[0],
                  job.research.market,
                  job.research.slot,
                ].join("/")
              : job.id
          }
          loading={byPlan.isFetching && !byPlan.data}
          search={false}
          dataSource={filteredJobs}
          columns={logColumns}
          scroll={{ x: 960 }}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          toolBarRender={() => [
            <Select
              key="filter"
              aria-label="按计划任务筛选日志"
              size="small"
              style={{ width: 170 }}
              value={logFilter}
              onChange={setLogFilter}
              options={[{ label: "全部计划任务", value: "all" }, ...options]}
            />,
          ]}
          options={{
            reload: () => {
              onRefresh();
              void studies.refetch();
              if (clocks?.some((c) => c.code === logFilter))
                void byPlan.refetch();
            },
            density: true,
            setting: true,
          }}
          expandable={{
            rowExpandable: hasJobDetails,
            expandedRowRender: job => renderJobExpandedRow(job, onCancelJob, pendingPath),
          }}
          locale={{ emptyText: "暂无执行日志" }}
        />
      )}

      {inspecting && (
        <ScheduleDiagnostics
          key={inspecting.code}
          task={inspecting}
          names={catalog?.names ?? {}}
          onRefresh={onRefresh}
          onClose={() => setInspecting(undefined)}
        />
      )}
      <ScheduleLogsDrawer
        task={clocks?.find((c) => c.code === logTask?.code) ?? logTask}
        pendingPath={pendingPath}
        read={read}
        onClose={() => setLogTask(null)}
        onCancelJob={onCancelJob}
      />
    </PageContainer>
  );
}
