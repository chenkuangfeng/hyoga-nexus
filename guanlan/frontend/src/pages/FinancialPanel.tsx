import { useState, type ReactNode } from "react";
import { Tabs, Empty } from "antd";
import type { StockOverview } from "../types";
import { Fundamentals } from "./Fundamentals";
import { FactChart } from "./TrendPanel";
import { numeric } from "./trend";
import { financialRows, profitComparison } from "./financial";

const groups: Record<string, [string, string, string, boolean?][]> = {
  经营业绩: [
    ["利润表", "revenue", "营业收入（元）"],
    ["利润表", "net_income", "净利润（元）"],
    ["利润对照", "parent_profit", "归母净利润（元）"],
    ["利润对照", "adjusted_profit", "扣非归母净利润（元）"],
    ["利润对照", "profit_gap", "归母与扣非差额（元）"],
    ["指标", "adjusted_profit_yoy", "扣非归母净利润同比", true],
    ["指标", "eps", "每股收益（元）"],
    ["指标", "revenue_yoy", "营收同比", true],
    ["指标", "profit_yoy", "归母净利同比", true],
  ],
  盈利能力: [
    ["指标", "roe", "净资产收益率", true],
    ["指标", "roa", "总资产收益率", true],
    ["指标", "gross_margin", "毛利率", true],
    ["指标", "net_margin", "净利率", true],
  ],
  资产负债: [
    ["资产负债表", "assets", "总资产（元）"],
    ["资产负债表", "liabilities", "总负债（元）"],
    ["资产负债表", "equity", "总权益（元）"],
    ["指标", "bvps", "每股净资产（元）"],
  ],
  现金流: [
    ["现金流量表", "operating", "经营现金净额（元）"],
    ["现金流量表", "investing", "投资现金净额（元）"],
    ["现金流量表", "financing", "筹资现金净额（元）"],
    ["现金流量表", "net_change", "现金净增加额（元）"],
  ],
};

/** 指标组与报告周期独立切换，明细保留全部披露数据。 */
export function FinancialPanel({
  data,
  details,
  fields,
}: {
  data: StockOverview;
  details: ReactNode;
  fields: Record<string, Record<string, [string, string, string]>>;
}) {
  const [period, setPeriod] = useState("季度");
  const [group, setGroup] = useState<string>();
  const { reports, item } = data;
  const selectRows = (name: string) =>
    financialRows(
      reports[name] ?? [],
      reports["财报头"] ?? [],
      period === "年度",
      item.market,
    );
  const comparison = profitComparison(selectRows("利润表"), selectRows("指标"));
  const hasAdjusted = comparison.some(
    (r) => numeric(r.body.adjusted_profit) != null,
  );
  const charts = Object.entries(groups).map(([key, fields]) => {
    const figures = fields.flatMap(([dataset, field, title, ratio]) => {
      const rows = dataset === "利润对照" ? comparison : selectRows(dataset);
      return rows.some((r) => numeric(r.body[field]) != null)
        ? [
            <FactChart
              key={field}
              rows={rows}
              field={field}
              title={title}
              ratio={ratio}
              period={period}
            />,
          ]
        : [];
    });
    return {
      key,
      label: key,
      available: figures.length > 0,
      children: (
        <>
          {key === "经营业绩" && (
            <p className="gl-profit-note">
              {hasAdjusted
                ? "扣非归母净利润已剔除非经常性损益。差额为同一记录的归母净利润减去扣非归母净利润。"
                : "本地暂无该周期的扣非归母净利润，请核对财务指标或利润表披露情况。"}
            </p>
          )}
          {figures.length ? (
            <div className="gl-charts gl-finance">{figures}</div>
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={`暂无${period}${key}数据`}
            />
          )}
        </>
      ),
    };
  });
  const active = group ?? charts.find((c) => c.available)?.key ?? "经营业绩";
  return (
    <>
      <div className="gl-line">
        <Tabs
          size="small"
          activeKey={period}
          onChange={setPeriod}
          items={["季度", "年度", "财务明细", "历史基本面"].map((key) => ({
            key,
            label: key,
          }))}
        />
        {(period === "季度" || period === "年度") && (
          <small>
            {period === "年度"
              ? "仅显示已识别的年度报告"
              : "按报告期展示披露值，累计数据未拆成单季"}{" "}
            · 最近 6 期
          </small>
        )}
      </div>
      {period === "历史基本面" ? (
        <Fundamentals symbol={item.symbol} fields={fields} />
      ) : period === "财务明细" ? (
        details
      ) : (
        <Tabs
          size="small"
          activeKey={active}
          onChange={setGroup}
          items={charts.map(({ key, label, children }) => ({
            key,
            label,
            children,
          }))}
        />
      )}
    </>
  );
}
