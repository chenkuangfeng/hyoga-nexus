import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";

export type Experiment = {
  id: number;
  kind: string;
  bj: boolean;
  through: string;
  passed: boolean;
  factor: string;
  periods: (number | null)[] | null;
};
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
    minimum: number;
    validation: number | null;
    publish: boolean;
    factors: Record<string, { id: number }>;
  };
};
type Directory = {
  screens: { id: number; name: string }[];
  experiments: Experiment[];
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
    experiments: list.data?.experiments ?? [],
    options:
      list.data?.runs.map((x) => ({
        value: x.id,
        label: x.day + " · #" + x.id + " " + states[x.state],
      })) ?? [],
  };
}
export function factors(rows: Experiment[]) {
  return rows
    .filter(
      (x) =>
        x.kind === "factor" &&
        x.periods?.length === 3 &&
        (x.periods.every((n) => n != null && n > 0) ||
          x.periods.every((n) => n != null && n < 0)),
    )
    .map((x) => ({
      value: x.id,
      label:
        x.factor +
        " · " +
        (x.bj ? "沪深京" : "沪深") +
        " #" +
        x.id +
        " · " +
        x.through,
    }));
}
