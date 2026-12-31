import type { FactorInfo } from "./FactorLabels";
import type { Recipe } from "./Recipes";
export type Directory = {
  factors: Record<string, FactorInfo>;
  base: string[];
  recipes?: Recipe[];
};
export type Feature = FactorInfo & {
  id: string;
  category: string;
  family: string;
  period?: number;
};
const classes: Record<string, string> = {
  动量: "ROC RANK RSV CNTP CNTN CNTD SUMP SUMN SUMD",
  趋势: "MA BETA RSQR RESI",
  波动: "STD MAX MIN QTLU QTLD IMAX IMIN IMXD",
  量价: "CORR CORD VMA VSTD WVMA VSUMP VSUMN VSUMD",
};
export const shortName = (key: string) => key.split("=")[0];
/** 仅展开目录中已实现的列，固定参数和 Alpha101 的编号不代表周期。 */
export function describeFeature(id: string, item: FactorInfo): Feature {
  const match = id.match(/^([A-Z]+)(5|10|20|30|60)$/);
  const lag = id.match(/^A360\.([A-Z]+)(\d+)$/);
  const group = Object.keys(classes).find((k) =>
    classes[k].split(" ").includes(match?.[1] ?? ""),
  );
  const category = lag
    ? "历史量价"
    : (group ??
      (item.group === "Qlib Alpha158"
        ? "K线与价格"
        : item.group.startsWith("TA-Lib")
          ? "TA-Lib"
          : item.group));
  const pair = lag ?? (group ? match : null);
  return {
    ...item,
    id,
    category,
    family: pair?.[1] ?? id,
    period: pair ? Number(pair[2]) : undefined,
  };
}
export function templates(data: Directory, items: Feature[]) {
  const pick = (fn: (x: Feature) => boolean) =>
    items.filter(fn).map((x) => x.id);
  return [
    { label: "基础 20 项", keys: data.base },
    ...["Qlib Alpha158", "Qlib Alpha360", "vn.py Alpha101"].map((label) => ({
      label,
      keys: pick((x) => x.group === label),
    })),
    {
      label: "短线动量",
      keys: pick(
        (x) =>
          ["动量", "量价", "波动"].includes(x.category) &&
          Number(x.period) <= 10,
      ),
    },
    {
      label: "中线趋势",
      keys: pick(
        (x) => ["趋势", "量价"].includes(x.category) && Number(x.period) >= 20,
      ),
    },
    { label: "价值成长", keys: pick((x) => /^(VAL|FIN)\./.test(x.id)) },
    {
      label: "资金流向",
      keys: pick(
        (x) =>
          x.id.startsWith("FLOW.") ||
          ["CORR", "CORD", "VMA"].includes(x.family),
      ),
    },
    ...(data.recipes ?? [])
      .filter((x) => x.kind === "因子组合")
      .map((x) => ({ label: x.name + " #" + x.id, keys: x.body.features })),
  ].filter((x) => x.keys.length);
}
export function mergeKeys(before: string[], keys: string[], mode: string) {
  const lookup = new Set(keys);
  if (mode === "排除") return before.filter((k) => !lookup.has(k));
  if (mode === "反选")
    return [
      ...before.filter((k) => !lookup.has(k)),
      ...keys.filter((k) => !before.includes(k)),
    ];
  return Array.from(new Set(mode === "追加" ? [...before, ...keys] : keys));
}
