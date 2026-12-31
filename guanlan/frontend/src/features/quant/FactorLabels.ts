import { useQueryClient } from "@tanstack/react-query";

export type FactorInfo = {
  alias?: string;
  warning?: string;
  requires?: string[];
  group: string;
  formula: string;
  description: string;
};
/** 选择器以编号提交，中文只用于显示与搜索。 */
export function useFactorLabel() {
  const factors = useQueryClient().getQueryData<{
    factors: Record<string, FactorInfo>;
  }>(["quant"])?.factors;
  const names: Record<string, string> = {
    open: "可比开盘价",
    close: "可比收盘价",
    volume: "成交股数",
    amount: "成交金额（元）",
    turnover: "换手率",
  };
  return (value: string) => {
    const text = factors?.[value]?.description ?? names[value];
    const label = text ? value + " · " + text : value;
    return { value, label, title: label };
  };
}
