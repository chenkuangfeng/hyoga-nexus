import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import type { ScheduleTask } from "../types";
import type { Clock, Item } from "./ScheduleConfigDrawer";

/** 计划配置、浏览与监控共用服务端计划目录及活动任务。 */
export function usePlanDirectory(enabled = true) {
  return useQuery({
    enabled,
    queryKey: ["collection", "plans"],
    queryFn: () => request<Clock[]>("plans"),
    refetchInterval: (q) =>
      q.state.data?.some((c) => c.active.length) ? 3500 : 30000,
  });
}

/** 仅返回本计划负责的已选数据集，供配置和浏览使用。 */
export function useCollectionPlans(tasks: ScheduleTask[], enabled = true) {
  const clocks = usePlanDirectory(enabled);
  const items: Item[] = (clocks.data ?? []).map((clock) => {
    const matching = tasks.filter((t) => clock.owners[t.code]);
    const selected = matching.flatMap(
      (t) =>
        t.collection?.datasets.filter((d) =>
          clock.owners[t.code].includes(d),
        ) ?? [],
    );
    return {
      code: clock.code,
      name: clock.name,
      clock,
      tasks: matching,
      selected: [...new Set(selected)],
    };
  });
  return { clocks, items };
}
