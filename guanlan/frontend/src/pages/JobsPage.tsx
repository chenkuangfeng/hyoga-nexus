import { UnifiedPlans } from "../components/UnifiedPlans";
import { ScheduleDiagnostics } from "../components/ScheduleDiagnostics";

import { JobPoller, JobProgress } from "../components/JobProgress";
import { SourceManager } from "../components/SourceManager";
import { useCatalog } from "../collection";
import { useMemo, useState } from "react";
import { Button, Drawer, Select, Space, Tag } from "antd";
import { StopOutlined } from "@ant-design/icons";
import {
  PageContainer,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import {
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
  const [inspecting, setInspecting] = useState("");
  const [logTask, setLogTask] = useState<ScheduleTask | null>(null);
  const [logFilter, setLogFilter] = useState<string>("all");

  // 最近日志只有 30 条，长任务还可能仅出现在计划的 active_job 中。
  const active = new Map<number, JobBrief>();
  for (const task of schedules) {
    if (task.active_job) active.set(task.active_job.id, task.active_job);
  }
  for (const job of jobs) {
    if (["queued", "running"].includes(job.state)) active.set(job.id, job);
  }
  const scheduleNameMap = useMemo(
    () =>
      Object.fromEntries(schedules.map((s) => [s.code, s.name])) as Record<
        string,
        string
      >,
    [schedules],
  );

  const filteredJobs = useMemo(
    () =>
      logFilter === "all"
        ? jobs
        : jobs.filter((j) => j.schedule_code === logFilter),
    [jobs, logFilter],
  );

  const logColumns: ProColumns<Job>[] = [
    {
      title: "编号",
      dataIndex: "id",
      width: 82,
      render: (_, job) => <span className="gl-tabular">{job.id}</span>,
    },
    {
      title: "所属计划",
      key: "schedule_code",
      width: 160,
      render: (_, job) => {
        if (job.watchlist_refresh) return "自选行情刷新";
        if (job.stock_symbol) return `单股采集 · ${job.stock_symbol}`;
        const code = job.schedule_code ?? "";
        return (
          <Space size={6}>
            <span>
              {job.kind === "daily"
                ? "历史日线"
                : job.kind === "preview"
                  ? "历史预览"
                  : (scheduleNameMap[code] ?? code)}
            </span>
          </Space>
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
      title: "提交时间",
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
          {formatDuration(job.created, job.finished_at)}
        </span>
      ),
    },
    {
      title: "状态",
      dataIndex: "state",
      width: 200,
      render: (_, job) => <JobLogStatus job={job} />,
    },
    {
      title: "进度",
      dataIndex: "progress",
      width: 145,
      render: (_, job) => <JobProgress job={job} />,
    },
    {
      title: "操作",
      key: "actions",
      width: 90,
      align: "right",
      render: (_, job) =>
        ["queued", "running"].includes(job.state) ? (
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
          rowKey="id"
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
              options={[
                { label: "全部计划任务", value: "all" },
                ...schedules.map((s) => ({ label: s.name, value: s.code })),
              ]}
            />,
          ]}
          options={{
            reload: onRefresh,
            density: true,
            setting: true,
          }}
          expandable={{
            rowExpandable: hasJobDetails,
            expandedRowRender: renderJobExpandedRow,
          }}
          locale={{ emptyText: "暂无执行日志" }}
        />
      )}

      {inspecting && (
        <ScheduleDiagnostics
          key={inspecting}
          task={schedules.find((t) => t.code === inspecting)}
          names={catalog?.names ?? {}}
          onRefresh={onRefresh}
          onClose={() => setInspecting("")}
        />
      )}
      <ScheduleLogsDrawer
        task={schedules.find((task) => task.code === logTask?.code) ?? null}
        pendingPath={pendingPath}
        read={read}
        onClose={() => setLogTask(null)}
        onCancelJob={onCancelJob}
      />
    </PageContainer>
  );
}
