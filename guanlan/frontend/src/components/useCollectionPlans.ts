import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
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

/** 计划内直接按数据集名称获取选择与授权。 */
export function useCollectionPlans(enabled = true) {
  const clocks = usePlanDirectory(enabled);
  const items: Item[] = (clocks.data ?? []).map(clock => ({
    code: clock.code,
    name: clock.name,
    clock,
    selected: clock.datasets.filter(ds => clock.configured[ds]),
  }));
  return { clocks, items };
}
