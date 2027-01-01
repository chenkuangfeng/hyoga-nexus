import { target } from "./targets";
import { Evaluation, type EvaluationData } from "./Evaluation";
import { GroupTable, type GroupReport } from "./ModelList";
import type { Definition } from "./ModelEditor";
import { StudyReport, type StudyData } from "./FactorStudy";
import { DiagnosticReport, type Diagnosis } from "./FeatureDiagnostics";
import { StrategyReport, type StrategyData } from "./StrategyReport";
import { Alert, Descriptions, Flex, Table, Tag, Typography } from "antd";
import { PersonalReport, type PersonalResult } from "./PersonalReport";
import { Performance, type PerformanceData } from "./Performance";
import { SignalTable, type Signal } from "./Signals";
import type { Kind } from "./Experiment";
export type Job = {
  can_delete?: boolean;
  id: number;
  state: "running" | "queued" | "done" | "cancelled" | "error";
  error: string;
  request: {
    origin?: string;
    pool?: import("./UniverseFields").Pool;
    params: {
      kind: Kind;
      recipe?: { name: string };
      recipe_id?: number;
      set_id?: number;
      account?: number;
      execution?: object;
      horizon?: number;
      preprocess?: string;
      groups?: number;
      version?: number;
      symbol?: string;
      event_factor?: string;
      event_market?: string;
      close_cost: number;
      learning: {
        algorithm?: string;
        batch?: Definition["params"]["learning"]["batch"];
        series: string;
        target: string;
        horizon: number;
        folds: number;
        segments?: object;
        train_pct: number;
      };
      end: string;
      days: number;
      factor: string;
      cost: number;
    };
    rules: { include_bj: boolean; amount: number; limit: number };
  };
};
type Metric = {
  count: number;
  win: number;
  net: number;
  mean: number;
  random95: number;
  excess: number;
  drawdown: number;
  missing: number;
  blocked: number;
  invalid_exit: boolean;
  curve: { day: string; nav: number; picked: number }[];
};
type Trial = {
  passed: boolean;
  rules: { volume_ratio: number; shrink: number };
  development: Metric;
  test?: Metric;
  stress: number;
  regimes: Record<string, number>;
};
type Fold = {
  start: string;
  end: string;
  through: string;
  rank_ic: number;
  signals: number;
  segment: string;
  market: number;
};
export type Result = Diagnosis &
  StrategyData &
  PersonalResult &
  Signal & {
    metric: PerformanceData;
    evaluation?: EvaluationData;
    groups?: GroupReport[];
    criterion?: string;
    progress?: { done: number; total: number; key: string };
    mae?: number;
    accuracy?: number;
    completed?: number;
    seconds?: number;
    horizon: number;
    passed: boolean;
    count: number;
    folds: Fold[];
    target: string;
    importance: Record<string, number>;
    days: number;
    coverage: number;
    ic: number;
    rank_ic: number;
    icir: number;
    layers: number[];
    decay?: Record<string, number>;
    positive: number;
    peer: number;
    spread: number;
    periods: number[];
    event?: string;
    single?: number[];
    best: number;
    trials: Trial[];
    test_start: string;
    prefix_checked?: boolean;
    prior_trials?: number;
    prior_runs?: number;
  };
const fmt = (x: number | null, pct = true) =>
  x == null ? "—" : pct ? (x * 100).toFixed(2) + "%" : x.toFixed(4);
export const states = {
  queued: "排队",
  running: "运行中",
  done: "已完成",
  cancelled: "已取消",
  error: "未完成",
};
/** 研究结果按任务冻结，策略搜索与独立测试分栏呈现。 */
export function Output({ job }: { job: Job & { result: Result } }) {
  const r = job.result,
    p = job.request.params;
  if (job.error) return <Alert type="warning" message={job.error} />;
  if (job.state === "running" && r?.progress)
    return (
      <Alert
        message={
          "训练进度 " +
          r.progress.done +
          " / " +
          r.progress.total +
          " · " +
          r.progress.key
        }
      />
    );
  if (job.state === "running" || job.state === "queued" || !r)
    return <Alert message={states[job.state] + " · 请确认 Worker 已运行"} />;
  if (["study", "mine", "monitor"].includes(p.kind))
    return <StudyReport mode={p.kind} data={r as unknown as StudyData} />;
  if (p.kind === "diagnostic") return <DiagnosticReport data={r} />;
  if (p.kind === "pick")
    return (
      <Table
        size="small"
        title={() => r.day + " · 当日候选 " + r.picks.length + " 只"}
        rowKey="symbol"
        dataSource={r.picks}
        columns={[
          { title: "排名", render: (_, row) => r.picks.indexOf(row) + 1 },
          { title: "证券", dataIndex: "symbol" },
          { title: "行业", dataIndex: "sector" },
          { title: "评分", render: (_, r) => r.score.toFixed(4) },
        ]}
      />
    );
  if (p.kind === "strategy" || p.kind === "search")
    return <StrategyReport data={r} id={p.recipe_id!} />;
  if (p.kind === "signal") return <SignalTable data={r} />;
  if (p.kind === "portfolio")
    return <Performance data={r.metric} version={r.version} />;
  if (p.kind === "personal") return <PersonalReport data={r} />;
  if (p.kind === "market")
    return (
      <Flex vertical gap={12}>
        <Alert
          type={r.passed ? "success" : "warning"}
          message={
            r.groups
              ? r.passed
                ? "通过评估，可在训练记录审核启用"
                : "未通过评估，检查分组样本和预测表现"
              : r.passed
                ? "可在模型中心审核，启用仅替换同系列版本"
                : "未通过。各折 Rank IC 须可计算且平均为正，固定分段还要求测试段为正"
          }
          description={
            (r.criterion ? r.criterion + " · " : "") +
            (r.groups ? target(p.learning) : r.target) +
            " · " +
            r.count +
            " 个样本 · " +
            r.days +
            " 日"
          }
        />
        {r.groups ? (
          <>
            <span>
              成功 {r.completed}/{r.groups.length} · Rank IC{" "}
              {fmt(r.rank_ic, false)} · Rank ICIR {fmt(r.icir, false)} · MAE{" "}
              {fmt(r.mae ?? null, false)} · 准确率 {fmt(r.accuracy ?? null)} ·{" "}
              {r.seconds} 秒
            </span>
            {r.evaluation && (
              <Evaluation key={job.id} data={r.evaluation} passed={r.passed} />
            )}
            <GroupTable groups={r.groups} id={job.id} />
          </>
        ) : (
          <Table<Fold>
            size="small"
            rowKey="start"
            dataSource={r.folds}
            pagination={false}
            scroll={{ x: 800 }}
            columns={[
              { title: "分段", dataIndex: "segment" },
              { title: "训练至", dataIndex: "through" },
              { title: "样本外", render: (_, x) => x.start + " 至 " + x.end },
              { title: "Rank IC", render: (_, x) => fmt(x.rank_ic, false) },
              { title: "验证日数", dataIndex: "signals" },
              {
                title:
                  p.learning.target === "excess"
                    ? "前 K 名平均超额收益"
                    : "前 K 名平均实际收益",
                render: (_, x) => fmt(x.market),
              },
            ]}
          />
        )}
        <div>
          特征重要性（分裂次数或标准化系数绝对值）{" "}
          {Object.entries(r.importance)
            .sort((a, b) => b[1] - a[1])
            .map(([k, v]) => (
              <Tag key={k}>
                {k} · {v}
              </Tag>
            ))}
        </div>
      </Flex>
    );
  if (p.kind === "factor")
    return (
      <Descriptions
        column={{ xs: 1, md: 2 }}
        bordered
        size="small"
        items={[
          [
            "研究因子",
            r.event
              ? (p.event_factor ? p.factor + " + " : "") +
                r.event +
                " · 上榜样本 T+2"
              : p.factor,
          ],
          ...(r.single
            ? [
                [
                  "单因子 Rank IC（通用 / 事件）",
                  r.single.map((x) => fmt(x, false)).join(" / "),
                ],
              ]
            : []),
          ["有效日期", r.days],
          ["样本覆盖", fmt(r.coverage)],
          ["IC", fmt(r.ic, false)],
          ["Rank IC", fmt(r.rank_ic, false)],
          ["ICIR", fmt(r.icir, false)],
          ...(r.decay
            ? [
                ["正 Rank IC 占比", fmt(r.positive)],
                ["高低组收益差", fmt(r.spread)],
                ["对照因子相关性", fmt(r.peer, false)],
                [
                  "预测周期与 Rank IC",
                  Object.entries(r.decay)
                    .map(([h, v]) => "T+" + h + " " + fmt(v, false))
                    .join(" / "),
                ],
              ]
            : []),
          ["低至高分层收益", r.layers.map((x) => fmt(x)).join(" / ")],
          [
            "前中后三段 Rank IC",
            r.periods.map((x) => fmt(x, false)).join(" / "),
          ],
        ].map(([label, children]) => ({ label, children }))}
      />
    );
  const best = r.trials[r.best];
  return (
    <Flex vertical gap={12}>
      <Alert
        message={
          "测试段从 " +
          r.test_start +
          " 开始 · 仅比较基线和开发段入围参数 · 单边成本 " +
          p.cost +
          " 基点"
        }
        description="历史重建使用当前可见修订。T+5 观察收益未扣费。模拟组合每五日调仓，缺成交边界时不确认买入，无法退出时净值不可用。"
      />
      {r.prefix_checked && (
        <Alert
          type={r.prior_runs ? "warning" : "info"}
          message={
            "已核对截断未来数据后的历史信号 · 本轮 " +
            r.trials.length +
            " 组参数 · 同市场重叠测试期已有 " +
            r.prior_runs +
            " 次研究、" +
            r.prior_trials +
            " 组参数"
          }
          description={
            r.prior_runs
              ? "测试期已使用，重复比较不能视为全新样本外证据。"
              : undefined
          }
        />
      )}
      <Table<Trial>
        rowKey={(x) => String(r.trials.indexOf(x))}
        size="small"
        scroll={{ x: 960 }}
        dataSource={r.trials}
        pagination={false}
        columns={[
          {
            title: "参数",
            render: (_, x, i) => (
              <>
                {i === 0 ? "基线" : "实验 " + i}{" "}
                {i === r.best && <Tag>入围</Tag>} {x.rules.volume_ratio} /{" "}
                {x.rules.shrink}
              </>
            ),
          },
          { title: "开发段超额", render: (_, x) => fmt(x.development.excess) },
          { title: "测试样本", render: (_, x) => x.test?.count ?? "—" },
          { title: "胜率", render: (_, x) => (x.test ? fmt(x.test.win) : "—") },
          {
            title: "均收益",
            render: (_, x) => (x.test ? fmt(x.test.mean) : "—"),
          },
          {
            title: "随机对照 P95",
            render: (_, x) => (x.test ? fmt(x.test.random95) : "—"),
          },
          {
            title: "等权组合净收益",
            render: (_, x) => (x.test ? fmt(x.test.net) : "—"),
          },
          {
            title: "最大回撤",
            render: (_, x) => (x.test ? fmt(x.test.drawdown) : "—"),
          },
          { title: "双倍成本", render: (_, x) => fmt(x.stress) },
        ]}
      />
      {best.test && (
        <Typography.Text>
          测试段超额 · 上涨期 {fmt(best.regimes.上涨)} / 走弱期{" "}
          {fmt(best.regimes.走弱)} · 缺失 {best.test.missing} · 未确认买入{" "}
          {best.test.blocked} {best.test.invalid_exit && " · 无法退出"}
        </Typography.Text>
      )}
      {best.test && (
        <Table
          size="small"
          rowKey="day"
          dataSource={best.test.curve}
          columns={[
            { title: "信号日", dataIndex: "day" },
            { title: "入选数量", dataIndex: "picked" },
            { title: "期末净值", render: (_, x) => fmt(x.nav, false) },
          ]}
        />
      )}
    </Flex>
  );
}
