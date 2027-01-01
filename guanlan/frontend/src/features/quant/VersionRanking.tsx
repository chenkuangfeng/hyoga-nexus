import { target } from "./targets";
import {
  Alert,
  Button,
  Flex,
  InputNumber,
  Popconfirm,
  Select,
  Table,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";
import type { Run } from "./ModelList";

const labels = {
  accuracy: "分类准确率",
  auc: "AUC",
  brier: "Brier 分数",
  multi_brier: "三类 Brier 分数",
  mae_skill: "误差改善",
  hit_rate: "排名命中率",
  annual_excess: "扣费年化超额",
  drawdown: "最大回撤幅度",
  sharpe: "夏普比率",
  rank_ic: "Rank IC",
  icir: "Rank ICIR",
  positive: "正 Rank IC 日占比",
  top10: "前十胜率",
  turnover: "日均单边换手",
};
type Key = keyof typeof labels;
export type Rubric = [string, number, [Key, number, number][]][];
export type Preference = {
  rubric?: Rubric;
  score: number | null;
  grade: string | null;
  rank: number | null;
  size: number;
  group_id: number;
  active_id: number | null;
  candidate: boolean;
  comparable: boolean;
  reused: boolean;
  advice: string;
  risks: string[];
  missing: Key[];
  parts: { label: string; earned: number | null; weight: number }[];
};
export type Measures = Partial<Record<Key, number | null>>;
type Ranked = Run & { preference: Preference };
const pctKeys: Key[] = [
  "accuracy",
  "mae_skill",
  "hit_rate",
  "annual_excess",
  "drawdown",
  "positive",
  "top10",
  "turnover",
];
function format(k: Key, v?: number | null, difference = false) {
  if (v == null) return "—";
  const pct = pctKeys.includes(k);
  return (
    (difference && v > 0 ? "+" : "") +
    (pct ? v * 100 : v).toFixed(pct ? 2 : 4) +
    (pct ? (difference ? " 个百分点" : "%") : "")
  );
}
export function grade(p?: Preference) {
  return p?.score == null ? "—" : p.score.toFixed(2) + " · " + p.grade;
}
function Reasons({
  row,
  baseline,
  rubric,
}: {
  row: Ranked;
  baseline?: Run;
  rubric: Rubric;
}) {
  const p = row.preference;
  const compare = baseline && !row.active && p.comparable;
  return (
    <Flex vertical gap={12}>
      {p.missing.length > 0 && (
        <Alert
          type="warning"
          message={
            "缺少 " +
            p.missing.map((k) => labels[k]).join("、") +
            "，不折算总分"
          }
        />
      )}
      {p.risks.length > 0 && (
        <Alert type="warning" message={p.risks.join("。")} />
      )}
      {baseline && !row.active && !compare && (
        <Alert
          message={
            "启用版 #" +
            baseline.id +
            " 与此版本口径不同或指标不全，不计算差值。"
          }
        />
      )}
      <Typography.Text>
        {p.parts
          .map(
            (x) =>
              x.label + " " + (x.earned?.toFixed(2) ?? "—") + "/" + x.weight,
          )
          .join("　")}
      </Typography.Text>
      <Table
        size="small"
        rowKey="key"
        scroll={{ x: 620 }}
        pagination={false}
        dataSource={(p.rubric ?? rubric).flatMap(([label, , metrics]) =>
          metrics.map(([key, low, high]) => ({ key, label, low, high })),
        )}
        columns={[
          { title: "维度", dataIndex: "label" },
          { title: "指标", render: (_, r) => labels[r.key] },
          {
            title: "零分 → 满分",
            render: (_, r) =>
              format(r.key, r.low) + " → " + format(r.key, r.high),
          },
          {
            title: "#" + row.id,
            align: "right",
            render: (_, r) => format(r.key, row[r.key]),
          },
          ...(compare
            ? [
                {
                  title: "启用版 #" + baseline.id,
                  render: (_: unknown, r: { key: Key }) =>
                    format(r.key, baseline[r.key]),
                },
                {
                  title: "本版 − 启用版",
                  render: (_: unknown, r: { key: Key }) =>
                    format(r.key, row[r.key]! - baseline[r.key]!, true),
                },
              ]
            : []),
        ]}
      />
      <Typography.Text type="secondary">
        回撤、换手和 Brier
        分数越低越好，其他指标越高越好。每个指标在两端之间线性计分，超出范围按端点计。同维度指标等权。
      </Typography.Text>
    </Flex>
  );
}

/** 选择同系列内的可比组。排名由服务端生成，切换组不改变启用状态。 */
export function VersionRanking({
  runs,
  rubric,
  limit,
  changeLimit,
  show,
  enable,
  busy,
  loading,
}: {
  runs: Run[];
  rubric: Rubric;
  limit: number;
  changeLimit: (v: number) => void;
  show: (id: number) => void;
  enable: (id: number) => void;
  busy: boolean;
  loading: boolean;
}) {
  const [selected, setSelected] = useState<number>();
  const groups = new Map<number, Ranked[]>();
  for (const r of runs) {
    if (!r.preference) continue;
    const id = r.preference.group_id;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push({ ...r, preference: r.preference });
  }
  const group =
    selected != null && groups.has(selected)
      ? selected
      : groups.keys().next().value;
  const rows = (group != null ? groups.get(group)! : []).sort(
    (a, b) =>
      (b.preference.score ?? -1) - (a.preference.score ?? -1) || b.id - a.id,
  );
  const first = rows[0]?.preference;
  const candidates = rows
    .filter((r) => r.preference.candidate)
    .map((r) => "#" + r.id);
  const base = runs.find((r) => r.id === first?.active_id);
  return (
    <Flex vertical gap={12} style={{ minWidth: 0 }}>
      <Flex gap={12} wrap align="center">
        <Select
          aria-label="可比版本组"
          style={{ width: 440, maxWidth: "100%" }}
          showSearch
          optionFilterProp="label"
          placeholder="选择模型及评测组"
          value={group}
          onChange={setSelected}
          options={Array.from(groups, ([value, list]) => {
            const p = list[0].request.params;
            return {
              value,
              label:
                p.learning.series +
                " · " +
                target(list[0].target ?? "—") +
                " · " +
                p.end +
                " · 数据集 #" +
                p.learning.batch.dataset_id +
                " · 组 #" +
                value +
                "（" +
                list.length +
                " 版）",
            };
          })}
        />
        <label>
          回撤上限{" "}
          <InputNumber
            aria-label="最大回撤上限"
            min={1}
            max={100}
            precision={0}
            value={limit}
            onChange={(v) => {
              if (v != null && v >= 1 && v <= 100) changeLimit(v);
            }}
          />{" "}
          %
        </label>
      </Flex>
      <Typography.Text type="secondary">
        仅同系列、数据集、训练方式、截止日和评测样本一致的版本参与组内排名。A ≥
        85，B ≥ 70，C ≥ 60，其余为
        D。权重与阈值为研究参考，回撤上限仅影响本次建议。
      </Typography.Text>
      {first && (
        <Alert
          type={first.reused ? "warning" : "info"}
          message={
            (first.active_id
              ? "当前启用 #" + first.active_id
              : "本系列尚无启用版") +
            " · " +
            first.size +
            " 个版本可评分 · " +
            (candidates.length
              ? "优先验证 " + candidates.join("、")
              : "暂无新的优选候选")
          }
          description={
            first.reused
              ? "同一数据集和截止日已多次评测，无法确认独立留出集。请用未参与选优的区间复核。"
              : "展开行可查看分项得分与计算依据。"
          }
        />
      )}
      <Table<Ranked>
        size="small"
        rowKey="id"
        loading={loading}
        scroll={{ x: 1040 }}
        dataSource={rows}
        locale={{ emptyText: "尚无样本外评测，请在模型列表发起训练。" }}
        expandable={{
          expandedRowRender: (r) => (
            <Reasons row={r} baseline={base} rubric={rubric} />
          ),
        }}
        columns={[
          {
            title: "排名",
            width: 60,
            render: (_, r) => r.preference.rank ?? "—",
          },
          {
            title: "版本",
            render: (_, r) => (
              <>
                #{r.id} {r.active && <Tag color="green">已启用</Tag>}{" "}
                {r.request.params.learning.algorithm}
              </>
            ),
          },
          {
            title: "得分 · 评级",
            align: "right",
            render: (_, r) => grade(r.preference),
          },
          {
            title: "较启用版",
            align: "right",
            render: (_, r) => {
              if (
                r.active ||
                !r.preference.comparable ||
                base?.preference?.score == null
              )
                return "—";
              const diff = r.preference.score! - base.preference.score;
              return (diff > 0 ? "+" : "") + diff.toFixed(2);
            },
          },
          {
            title: "审核建议",
            render: (_, r) => (
              <>
                {r.preference.advice}{" "}
                {r.preference.risks.length > 0 && (
                  <Tag color="orange">{r.preference.risks.length} 项风险</Tag>
                )}
              </>
            ),
          },
          {
            title: "操作",
            render: (_, r) => (
              <Flex gap={8}>
                <Button onClick={() => show(r.id)}>评测详情</Button>
                {r.passed && !r.active && (
                  <Popconfirm
                    title={"确认启用 #" + r.id + "？"}
                    description={
                      r.preference.advice +
                      (r.preference.active_id
                        ? "。将替换 #" +
                          r.preference.active_id +
                          "，并停用其下属模型。"
                        : "")
                    }
                    onConfirm={() => enable(r.id)}
                    okText="启用"
                    cancelText="取消"
                  >
                    <Button disabled={busy}>审核启用</Button>
                  </Popconfirm>
                )}
              </Flex>
            ),
          },
        ]}
      />
    </Flex>
  );
}
