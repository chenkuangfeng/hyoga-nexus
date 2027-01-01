import { Alert, Descriptions, Flex, Table, Tabs, theme } from "antd";
import { useState } from "react";
import { Curve, type PerformanceData } from "./Performance";

type Metric = number | null;
type Basket = {
  key: string;
  selected: number;
  count: number;
  avg: Metric;
  excess: Metric;
  win: Metric;
  payoff: Metric;
  turnover: Metric;
};
type Period = {
  key: string;
  days: number;
  ic: Metric;
  rank: Metric;
  positive: Metric;
};
type Portfolio =
  | { reason: string; blocked?: number }
  | (Omit<PerformanceData, "grid" | "trades"> & {
      gross: number;
      annual: Metric;
      benchmark: Metric;
      annual_excess: Metric;
      longest: number;
      calmar: Metric;
      turnover: number;
      blocked_rate: number;
    });
export type EvaluationData = {
  start: string;
  end: string;
  horizon: number;
  count: number;
  days: number;
  ic: Metric;
  icir: Metric;
  positive: Metric;
  rmse: Metric;
  target?: string;
  multi_brier?: Metric;
  mae_skill?: Metric;
  hit_rate?: Metric;
  hit_days?: number;
  hit_k?: number;
  auc?: Metric;
  brier?: Metric;
  calibration?: {
    key: string;
    count: number;
    predicted: number;
    observed: number;
  }[];
  baskets: Basket[];
  spreads: Metric[];
  monotonic: Metric[];
  periods: Period[];
  decay: {
    key: string;
    days: number;
    rank: Metric;
    count: number;
    mae: number;
  }[];
  portfolio: Portfolio;
};
const num = (v?: Metric) => (v == null ? "—" : v.toFixed(4));
const pct = (v?: Metric) => (v == null ? "—" : (100 * v).toFixed(2) + "%");
const column = (
  title: string,
  dataIndex: string,
  render: (v: number) => string = num,
) => ({ title, dataIndex, align: "right" as const, render });
const count = (title: string, key: string) => column(title, key, String);
function summary(items: Record<string, string | number>) {
  return (
    <Descriptions
      bordered
      size="small"
      column={{ xs: 1, md: 2, xl: 3 }}
      items={Object.entries(items).map(([label, children]) => ({
        key: label,
        label,
        children,
      }))}
    />
  );
}

function PortfolioReport({ data: p }: { data: Portfolio }) {
  return (
    <Flex vertical gap={12}>
      <span>
        目标 10 只，每日最多替换 2 只 · 次日开盘 · 本金 100 万元 · 买卖各 10
        基点 · 不另计滑点 · 期末按收盘价估值
      </span>
      {"reason" in p ? (
        <Alert
          type="warning"
          message={p.reason}
          description={
            p.blocked != null ? "受阻 " + p.blocked + " 笔" : undefined
          }
        />
      ) : (
        <>
          {summary({
            同成交加回费用收益: pct(p.gross),
            扣费收益: pct(p.net),
            同池等权收益: pct(p.benchmark),
            年化收益: pct(p.annual),
            年化超额: pct(p.annual_excess),
            最大回撤幅度: pct(p.drawdown),
            最长回撤: p.longest + " 日",
            夏普比率: num(p.sharpe),
            卡玛比率: num(p.calmar),
            年化波动: pct(p.volatility),
            "费用（元）": p.fees.toFixed(2),
            日均单边换手: pct(p.turnover),
            受阻订单: p.blocked + " · " + pct(p.blocked_rate),
          })}
          <span>
            按 252
            日年化，基准首日开盘买入，之后按前收盘同池等权计算。短区间年化可能失真。
          </span>
          <Curve rows={p.curve} field="nav" />
          <Curve rows={p.curve} field="drawdown" />
        </>
      )}
    </Flex>
  );
}

/** 研究分级只解释可复核的门槛，不代替用户启用操作。 */
function review(p: Portfolio, passed: boolean) {
  if (!passed) return ["未通过", "先复核原有启用条件、误差与排序。"];
  if ("reason" in p) return ["待补数据", "组合未完成评测，先检查行情覆盖。"];
  if (p.annual_excess == null)
    return ["待补数据", "缺少可比年化收益，建议延长样本。"];
  if (p.annual_excess <= 0)
    return ["待改进", "扣费后未跑赢同池基准，建议复核换手与成本。"];
  if (p.blocked) return ["待复核", "存在受阻订单，审核前请核对交易状态。"];
  return ["候选", "扣费后跑赢同池基准，建议继续模拟验证。"];
}

/** 嵌入训练记录，保留缺值，按预测目标显示概率校准。 */
export function Evaluation({
  data: d,
  passed,
}: {
  data: EvaluationData;
  passed: boolean;
}) {
  const [tab, setTab] = useState("overview");
  const { token } = theme.useToken();
  const p = d.portfolio;
  const [rating, advice] = review(p, passed);
  const baskets = (rows: Basket[]) => (
    <Table<Basket>
      size="small"
      pagination={false}
      scroll={{ x: 730 }}
      dataSource={rows}
      locale={{ emptyText: "截面不足 5 只，无法分层" }}
      columns={[
        { title: "分组", dataIndex: "key" },
        count("入选", "selected"),
        count("已结算", "count"),
        column("平均收益", "avg", pct),
        column("同池超额", "excess", pct),
        column("胜率", "win", pct),
        column("盈亏比", "payoff"),
        ...(rows[0]?.key.startsWith("Top")
          ? [column("名单换手", "turnover", pct)]
          : []),
      ]}
    />
  );
  return (
    <Flex vertical gap={8}>
      <strong>
        样本外评测 · {d.start} 至 {d.end} · T+{d.horizon} · {d.count} 条已结算
      </strong>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: "overview",
            label: "预测能力",
            children: (
              <Flex vertical gap={12}>
                <Alert
                  message={"单版回测 · " + rating}
                  description={"回测提示 · " + advice}
                />
                {summary({
                  IC: num(d.ic),
                  ICIR: num(d.icir),
                  RMSE: num(d.rmse),
                  "Rank IC 有效日": d.days,
                  "正 Rank IC 日占比": pct(d.positive),
                  ...(d.multi_brier != null
                    ? { "三类 Brier 分数": num(d.multi_brier) }
                    : {}),
                  ...(d.mae_skill !== undefined
                    ? { 较训练中位数误差改善: pct(d.mae_skill) }
                    : {}),
                  ...(d.hit_k
                    ? {
                        ["前 " + d.hit_k + " 命中率"]: pct(d.hit_rate),
                        命中统计天数: d.hit_days ?? 0,
                      }
                    : {}),
                  ...(d.calibration
                    ? { AUC: num(d.auc), "Brier 分数": num(d.brier) }
                    : {}),
                })}
                <span>
                  {d.target === "up"
                    ? "上涨概率按实际收益检验排序。"
                    : d.multi_brier != null
                      ? "三分类排序与误差使用正负概率差，准确率使用概率最高的类别。"
                      : "按目标标签检验排序。"}
                  每天至少 3 只有效证券，常量截面不计相关性。IC 使用原值，Rank
                  IC 使用排名。IR 为对应日序列均值除以标准差。
                </span>
                {d.calibration && (
                  <Table
                    size="small"
                    pagination={false}
                    scroll={{ x: 430 }}
                    dataSource={d.calibration}
                    columns={[
                      { title: "概率区间", dataIndex: "key" },
                      count("样本", "count"),
                      column("平均预测", "predicted", pct),
                      column("实际事件比例", "observed", pct),
                    ]}
                  />
                )}
              </Flex>
            ),
          },
          {
            key: "top",
            label: "精选股票",
            children: (
              <>
                <p>
                  按评分先入选再结算，不足 K
                  只跳过当日，退出价缺失不补位。收益为未扣费的证券日均值。
                </p>
                {baskets(d.baskets.slice(0, 4))}
              </>
            ),
          },
          {
            key: "layers",
            label: "分层收益",
            children: (
              <>
                <p>
                  Q 编号越大评分越高 · 日均高低组收益差（5 层 / 10 层）{" "}
                  {d.spreads.map(pct).join(" / ")} · 相邻层收益按评分递增占比{" "}
                  {d.monotonic.map(pct).join(" / ")}
                </p>
                {baskets(d.baskets.slice(4))}
              </>
            ),
          },
          {
            key: "stability",
            label: "月度稳定性",
            children: (
              <Table<Period>
                size="small"
                scroll={{ x: 760 }}
                dataSource={d.periods}
                columns={[
                  { title: "月份", dataIndex: "key" },
                  count("排名有效日", "days"),
                  column("IC", "ic"),
                  {
                    ...column("Rank IC", "rank"),
                    onCell: (r) => ({
                      style: {
                        background:
                          r.rank == null || !r.rank
                            ? undefined
                            : r.rank > 0
                              ? token.colorSuccessBg
                              : token.colorWarningBg,
                      },
                    }),
                  },
                  column("月末近 20 个有效日 Rank IC", "rolling"),
                  column("正排名相关占比", "positive", pct),
                ]}
              />
            ),
          },
          {
            key: "decay",
            label: "折内衰减",
            children: (
              <>
                <p>
                  从每折首次样本外预测起算交易日，按组汇总。缺少折起点的旧组不参与。
                </p>
                <Table
                  size="small"
                  pagination={false}
                  scroll={{ x: 460 }}
                  dataSource={d.decay}
                  columns={[
                    { title: "交易日", dataIndex: "key" },
                    count("已结算", "count"),
                    count("排名有效日", "days"),
                    column("Rank IC", "rank"),
                    column("MAE", "mae"),
                  ]}
                />
              </>
            ),
          },
          {
            key: "portfolio",
            label: "标准回测",
            children: <PortfolioReport data={p} />,
          },
        ]}
      />
    </Flex>
  );
}
