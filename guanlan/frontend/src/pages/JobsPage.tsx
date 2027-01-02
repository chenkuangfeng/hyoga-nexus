import { QualityPlan } from "../components/QualityPlan";
import { PageFrame, FilterBar } from "../features/shared/PageFrame";
import { TaskSummary } from "../features/shared/TaskSummary";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import type { Clock } from "../components/ScheduleConfigDrawer";
import { UnifiedPlans } from "../components/UnifiedPlans";
import { ScheduleDiagnostics } from "../components/ScheduleDiagnostics";

import { JobPoller } from "../components/JobProgress";
import { SourceManager } from "../components/SourceManager";
import { useCatalog } from "../collection";
import { useState } from "react";
import { Button, Drawer, Select } from "antd";
import {
  IndicatorLogs,
  ScheduleLogsDrawer,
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

  // 最近日志只保留 30 次执行，长任务还可能仅出现在计划的 active_job 中。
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
  const options = (clocks ?? []).map((c) => ({ value: c.code, label: c.name }));
  const names = new Map(options.map((o) => [o.value, o.label]));
  // 按计划查库再截取最近记录，避免低频计划被其他计划的日志挤出。
  const byPlan = useQuery({
    queryKey: ["schedule-logs", logFilter],
    queryFn: () => request<Job[]>(`plans/${logFilter}/logs`),
    enabled: logsOnly && !!clocks?.some((c) => c.code === logFilter),
    refetchInterval: 10000,
  });
  const filteredJobs = logFilter === "all" ? jobs : (byPlan.data ?? []);

  return (
    <PageFrame
      title={logsOnly ? "任务中心" : "计划任务"}
      actions={
        logsOnly
          ? undefined
          : [
              <QualityPlan key="quality" />,
              <Button key="sources" onClick={() => setSourcesOpen(true)}>
                来源管理
              </Button>,
            ]
      }
    >
      <TaskSummary logs={logsOnly} />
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
        <div>
          <FilterBar label="执行日志筛选" onReset={() => setLogFilter("all")}>
            <strong>最近执行日志</strong>
            <Select
              key="filter"
              aria-label="按计划任务筛选日志"
              style={{ width: 170 }}
              value={logFilter}
              onChange={setLogFilter}
              options={[{ label: "全部计划任务", value: "all" }, ...options]}
            />
            <Button
              onClick={() => {
                onRefresh();

                if (clocks?.some((c) => c.code === logFilter))
                  void byPlan.refetch();
              }}
            >
              刷新日志
            </Button>
          </FilterBar>
          <div style={{ marginTop: 12 }}>
            <IndicatorLogs
              key={logFilter}
              names={names}
              jobs={filteredJobs}
              loading={byPlan.isLoading}
              busy={busy}
              pendingPath={pendingPath}
              onCancelJob={onCancelJob}
            />
          </div>
        </div>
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
    </PageFrame>
  );
}
