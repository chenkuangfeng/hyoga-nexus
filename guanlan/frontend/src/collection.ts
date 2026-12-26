import { useQuery } from "@tanstack/react-query";
import { request } from "./api";
import type { TaskScope } from "./types";

export interface Selection extends TaskScope {
  datasets: string[];
  markets: string[];
  source: string;
}
export interface Catalog {
  names: Record<string, string>;
  public: string[];
  groups: Record<string, string[]>;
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
export function ready(plan?: Selection | null, catalog?: Catalog | null) {
  if (!plan || !catalog || !plan.markets.length || !plan.datasets.length)
    return false;
  return plan.datasets.every((ds) =>
    plan.markets.every((m) =>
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
