import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import type { TaskScope } from "./types";

export interface Selection extends TaskScope {
  rules?: import("./components/PlanRules").Rules;
  all_boards?: string[];
  exchanges?: string[];
  datasets: string[];
  targets?: Record<string, string[]>;
  markets?: string[];
  source: string;
  retries?: number;
  retry_delay?: number;
}

export interface Catalog {
  layers?: Record<string,number>;
  eastmoney_routes?: Record<string, string>;
  auto_routes?: Record<string, Record<string, string[]>>;
  target_choices?: Record<string, string[]>;
  target_defaults?: Record<string, string[]>;
  target_kinds?: Record<string, string>;
  names: Record<string, string>;
  public: string[];
  event_reports?: Record<string, number>;
  groups: Record<string, string[]>;
  online_groups?: Record<string, string[]>;
  tables?: Record<string, string>;
  strategies?: Record<string, string>;
  options: Record<string, Record<string, string[]>>;
  fields: Record<string, Record<string, [string, string, string]>>;
}

/** 只读接口返回来源能力，不发起外部探测。 */
export function useCatalog(enabled = true) {
  return useQuery({
    queryKey: ["datasets"],
    queryFn: () => request<Catalog>("datasets"),
    enabled,
  });
}

/** 获取指定任务组下已实现联网接口的数据集列表（过滤仅支持本地 CSV 的占位项）。 */
export function onlineDatasetsForGroup(
  code: string | undefined,
  catalog?: Catalog | null,
): string[] {
  if (!code || !catalog) return [];
  if (catalog.online_groups?.[code]) return catalog.online_groups[code];
  const all = catalog.groups[code] ?? [];
  return all.filter((ds) =>
    Object.keys(catalog.options[ds] ?? {}).some(
      (p) => p !== "auto" && p !== "csv",
    ),
  );
}

/** 按目录检查来源和旧计划显式市场，自选股匹配由 hasExecutableTarget 处理。 */
export function ready(
  plan?: Selection | null,
  catalog?: Catalog | null,
): boolean {
  if (!plan || !catalog || !plan.datasets.length) return false;
  return plan.datasets.every((ds) => {
    const markets = catalog.options[ds]?.[plan.source] ?? [];
    const publicScope = plan.source !== "csv" && catalog.public.includes(ds);
    return markets.length > 0 && (publicScope || (plan.markets ?? []).every((m) => markets.includes(m)));
  });
}

/** 检查计划配置在当前自选股下是否存在至少一个可执行目标（公共数据始终可执行）。 */
export function hasExecutableTarget(
  plan?: Selection | null,
  catalog?: Catalog | null,
  watchSymbols?: string[],
): boolean {
  if (!plan || !catalog || !plan.datasets.length) return false;
  if ((plan.markets?.length ?? 0) > 0) return true;
  const watchMarkets = new Set(
    (watchSymbols ?? []).map((s) => s.split(".")[0]).filter(Boolean),
  );
  return plan.datasets.some((ds) => {
    if (catalog.public.includes(ds) || plan.source === "csv") return true;
    if (plan.rules?.[ds]?.scope && !["inherit","watch"].includes(plan.rules[ds].scope!)) return true;
    const supported = catalog.options[ds]?.[plan.source] ?? [];
    return supported.some((m) => watchMarkets.has(m));
  });
}

/** 保留接口数据集键，区分财务指标和本地技术指标。 */
export function datasetLabel(dataset: string): string {
  if (dataset === "指标") return "财务指标";
  return dataset.replace(/^同花顺/, "").replace(/^个股(行业|概念)$/, "$1成员（个股反查）");
}
