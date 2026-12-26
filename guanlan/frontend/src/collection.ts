import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import type { TaskScope } from "./types";

export interface Selection extends TaskScope {
  datasets: string[];
  markets?: string[];
  source: string;
}

export interface Catalog {
  names: Record<string, string>;
  public: string[];
  groups: Record<string, string[]>;
  online_groups?: Record<string, string[]>;
  tables?: Record<string, string>;
  strategies?: Record<string, string>;
  options: Record<string, Record<string, string[]>>;
  verified: string[];
  fields: Record<string, Record<string, [string, string, string]>>;
}

/** 只读接口返回来源能力与验收范围，不发起外部探测。 */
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

/**
 * 判断计划配置在当前验收白名单下是否允许启用或运行。
 * 兼容旧版显式指定市场与新版自动推导市场（由「我的自选」或公共市场决定）。
 */
export function ready(
  plan?: Selection | null,
  catalog?: Catalog | null,
  watchSymbols?: string[],
): boolean {
  if (!plan || !catalog || !plan.datasets.length) return false;
  const explicitMarkets = plan.markets ?? [];
  if (explicitMarkets.length > 0) {
    return plan.datasets.every((ds) =>
      explicitMarkets.every((m) =>
        Object.entries(catalog.options[ds] ?? {}).some(
          ([p, markets]) =>
            markets.includes(m) &&
            (p === plan.source ||
              (plan.source === "auto" && !["auto", "csv"].includes(p))) &&
            (p === "csv" || catalog.verified.includes([p, ds, m].join(":"))),
        ),
      ),
    );
  }

  const watchMarkets = [
    ...new Set((watchSymbols ?? []).map((s) => s.split(".")[0]).filter(Boolean)),
  ];
  return plan.datasets.every((ds) => {
    const supported = catalog.options[ds]?.[plan.source] ?? [];
    if (!supported.length) return false;
    const isPublic = catalog.public.includes(ds);
    const checkMarkets =
      !isPublic && plan.source !== "csv" && watchMarkets.length > 0
        ? supported.filter((m) => watchMarkets.includes(m))
        : supported;
    const targetMarkets = checkMarkets.length > 0 ? checkMarkets : supported;
    return targetMarkets.some((m) =>
      Object.entries(catalog.options[ds] ?? {}).some(
        ([p, markets]) =>
          markets.includes(m) &&
          (p === plan.source ||
            (plan.source === "auto" && !["auto", "csv"].includes(p))) &&
          (p === "csv" || catalog.verified.includes([p, ds, m].join(":"))),
      ),
    );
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
    const supported = catalog.options[ds]?.[plan.source] ?? [];
    return supported.some((m) => watchMarkets.has(m));
  });
}
