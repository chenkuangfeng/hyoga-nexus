import { measureTrend } from "./trend";
import { Progress, Typography } from "antd";
import type { StockOverview } from "../types";
import "./trend.css";

/** 分数衡量方向一致性，收益幅度与回撤单列，避免微涨被解读成高收益。 */
export function TrendPanel({
  bars,
  color,
}: {
  bars: StockOverview["daily"]["bars"];
  color: string;
}) {
  const trend = measureTrend(bars.map((b) => Number(b.closing)));
  return (
    <div className="gl-trend">
      <strong>价格趋势分 · 近 20 期</strong>
      {trend ? (
        <>
          <div className="gl-trend-head">
            <Progress
              type="circle"
              size={88}
              percent={trend.score}
              strokeColor={color}
              format={() => <b>{trend.score}</b>}
            />
            <div>
              <strong>
                {trend.score > 50
                  ? "上涨占优"
                  : trend.score < 50
                    ? "下跌占优"
                    : "涨跌均衡"}
              </strong>
              <div>
                {trend.rises} 涨 · {trend.falls} 跌 ·{" "}
                {20 - trend.rises - trend.falls} 平
              </div>
              <Typography.Text type="secondary">
                {bars[20].day} 至 {bars[0].day}
              </Typography.Text>
            </div>
          </div>
          <div className="gl-trend-metrics">
            <div>
              区间涨跌
              <strong>
                {trend.change > 0 ? "+" : ""}
                {(trend.change * 100).toFixed(2)}%
              </strong>
            </div>
            <div>
              最大回撤<strong>{(trend.drawdown * 100).toFixed(2)}%</strong>
            </div>
          </div>
          <details>
            <summary>评分怎么算？</summary>50 + 50 × 首尾收盘价差 ÷
            逐期价差绝对值之和，四舍五入。全平记 50
            分。回撤按收盘价从此前高点到后续低点的最大跌幅计算。
          </details>
        </>
      ) : (
        <div>
          <strong>暂不评分</strong>
          <p>
            {bars.length < 21
              ? `需要 21 条日线，当前有 ${bars.length} 条。`
              : "最近 21 条日线含无效收盘价。"}
          </p>
        </div>
      )}
      <Typography.Text type="secondary">
        仅衡量不复权收盘价的方向一致性，除权除息可能影响结果。分数不代表公司质量或未来涨幅。
      </Typography.Text>
    </div>
  );
}
