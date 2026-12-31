import { useEffect } from "react";
import { queryOptions, useQuery } from "@tanstack/react-query";
import { Progress } from "antd";
import { queryClient, request } from "../api";
import type { Job, JobBrief } from "../types";

/** 计划和日志可能同时展示同一任务。轮询独立于分页及列显隐，单元格只订阅读数。 */
export function useProgress(id: number, enabled: boolean) {
  return useQuery(progressOptions(id, enabled));
}

/** 平铺日志只订阅任务轮询的共享缓存。 */
export function progressOptions(id: number, enabled: boolean) {
  return queryOptions({
    queryKey: ["collection", "job-progress", id],
    queryFn: async () => {
      const job = await request<Job>(`jobs/${id}`);
      return (
        job && {
          state: job.state,
          progress: job.progress,
          dataset_progress: job.dataset_progress,
        }
      );
    },
    enabled,
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return !state || state === "queued" || state === "running" ? 1500 : false;
    },
    gcTime: 0,
  });
}

/** 仅在排队、运行、结束之间切换时同步任务列表及结果，避免进度变化触发整页请求。 */
export function JobPoller({ job }: { job: JobBrief }) {
  const { data } = useProgress(job.id, true);
  useEffect(() => {
    if (!data || data.state === job.state) return;
    void queryClient.invalidateQueries({ queryKey: ["workspace"] });
    if (job.schedule_code) {
      void queryClient.invalidateQueries({
        queryKey: ["schedule-logs"],
      });
    }
  }, [data?.state, job.state, job.schedule_code]);
  return null;
}

/** 尚未收到单任务响应时沿用列表读数，临时请求失败不清空已显示的进度。 */
export function JobProgress({
  job,
  compact,
}: {
  job: JobBrief;
  compact?: boolean;
}) {
  const { data } = useProgress(job.id, false);
  const live = ["queued", "running"].includes(job.state) ? data : null;
  const state = live?.state ?? job.state;
  return (
    <Progress
      percent={live?.progress ?? job.progress}
      size="small"
      style={compact ? { marginTop: 2, marginBottom: 0 } : undefined}
      status={
        state === "failed"
          ? "exception"
          : state === "succeeded"
            ? "success"
            : ["queued", "running"].includes(state)
              ? "active"
              : "normal"
      }
    />
  );
}
