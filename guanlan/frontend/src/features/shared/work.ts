import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";

export type Run = {
  id: number;
  state: string;
  day: string;
  problem: string | null;
  scheduled: number | null;
  stage: string;
};
export type Plan = {
  id: number;
  active: boolean;
  spec: {
    at: string;
    mode: string;
    publish: boolean;
    verify?: boolean;
  };
};
type Directory = {
  screens: { id: number; name: string }[];
  plans: Plan[];
  runs: Run[];
};
export const states: Record<string, string> = {
  queued: "待执行",
  running: "计算中",
  done: "已完成",
  cancelled: "已取消",
  error: "失败",
};
/** 仅运行中轮询，历史结果按任务号隔离。 */
export function useWork<T>(kind: "score" | "pick", id?: number) {
  const list = useQuery({
    queryKey: ["workbench", kind],
    queryFn: () => request<Directory>("workbench/" + kind),
    refetchInterval: (q) =>
      q.state.data?.runs.some((x) => ["queued", "running"].includes(x.state))
        ? 2500
        : 30000,
  });
  const run = list.data?.runs.find((x) => x.id === id) ?? list.data?.runs[0];
  const details = useQuery({
    queryKey: ["workbench", kind, run?.id, run?.state],
    enabled: !!run,
    queryFn: () =>
      request<Run & { result: T | null; spec: Record<string, unknown> }>(
        "workbench/runs/" + run?.id,
      ),
  });
  return {
    list,
    run,
    details,
    options:
      list.data?.runs.map((x) => ({
        value: x.id,
        label: x.day + " · #" + x.id + " " + states[x.state],
      })) ?? [],
  };
}
