import { useState } from "react";
import { Alert, Button, Flex, Select, Table } from "antd";
import { useQueries } from "@tanstack/react-query";
import { request } from "../../api";

import type { Job } from "./Output";
import { types } from "./Experiment";
type Report = Job & {
  result: {
    metric?: {
      net: number;
      drawdown: number;
      excess?: number;
      curve?: { day: string }[];
    };
    folds?: { rank_ic: number | null }[];
    trials?: {
      test?: { net: number; drawdown: number; excess: number };
      passed: boolean;
    }[];
    best: number;
    rank_ic?: number;
    icir?: number;
    coverage?: number;
  };
};
const scope = (r: Job) => {
  const p = r.request.params;
  return [
    p.kind,
    p.days,
    p.end,
    p.cost,
    JSON.stringify({ ...p.execution, overrides: undefined, search: undefined }),
    p.account,
    p.horizon,
    p.preprocess,
    p.groups,
    r.request.rules.amount,
    p.kind === "market" || p.kind === "portfolio"
      ? JSON.stringify([
          p.learning.target,
          p.learning.horizon,
          p.learning.segments,
          p.learning.train_pct,
          p.learning.folds,
        ])
      : "",
    p.close_cost,
    r.request.rules.include_bj,
    p.event_factor ? p.event_market : "",
  ].join("/");
};
const number = (v?: number) => (v == null ? "—" : v.toFixed(4));
/** 限定同类、同日、同市场、同成本的冻结报告，避免跨标签混排。 */
export function Compare({ jobs }: { jobs: Job[] }) {
  const [ids, setIds] = useState<number[]>([]);
  const available = jobs.filter(
    (j) =>
      j.state === "done" &&
      [
        "strategy",
        "search",
        "replay",
        "factor",
        "optimize",
        "portfolio",
        "market",
      ].includes(j.request.params.kind),
  );
  const first = available.find((x) => x.id === ids[0]);
  const rows = useQueries({
    queries: ids.map((id) => ({
      queryKey: ["quant", id, "done"],
      queryFn: () => request<Report>("quant/runs/" + id),
    })),
  });
  return (
    <Flex vertical gap={10} style={{ marginBottom: 16 }}>
      <Select
        mode="multiple"
        maxCount={4}
        value={ids}
        onChange={setIds}
        placeholder="选择最多四份同口径研究报告对比"
        options={available.map((j) => ({
          value: j.id,
          disabled: first && scope(j) !== scope(first),
          label:
            "#" +
            j.id +
            " · " +
            j.request.params.end +
            " · " +
            (j.request.params.kind === "factor"
              ? j.request.params.factor
              : (j.request.params.recipe?.name ??
                types[j.request.params.kind])),
        }))}
      />
      {rows.some((r) => r.error) && (
        <Alert type="warning" message="部分报告无法读取" />
      )}
      {ids.length > 0 && (
        <Table<Report>
          dataSource={rows.flatMap((r) => (r.data ? [r.data] : []))}
          rowKey="id"
          size="small"
          pagination={false}
          scroll={{ x: 650 }}
          columns={[
            {
              title: "报告",
              render: (_, r) =>
                "#" + r.id + " " + (r.request.params.recipe?.name ?? ""),
            },
            {
              title: "结算区间",
              render: (_, r) => {
                const rows = r.result.metric?.curve;
                return rows?.length
                  ? rows[0].day + " 至 " + rows.at(-1)?.day
                  : "—";
              },
            },
            {
              title: "Rank IC",
              render: (_, r) =>
                number(
                  r.result.folds?.length &&
                    r.result.folds.every((x) => x.rank_ic != null)
                    ? r.result.folds.reduce((a, b) => a + b.rank_ic!, 0) /
                        r.result.folds.length
                    : r.result.rank_ic,
                ),
            },
            { title: "ICIR", render: (_, r) => number(r.result.icir) },
            ...(["net", "excess", "drawdown"] as const).map((field, i) => ({
              title: ["净收益", "超额", "回撤"][i],
              render: (_: unknown, r: Report) =>
                number(
                  r.result.metric?.[field] ??
                    r.result.trials?.[r.result.best]?.test?.[field],
                ),
            })),
            {
              title: "操作",
              render: (_, r) => (
                <Button
                  onClick={() => {
                    if (
                      ["strategy", "search"].includes(r.request.params.kind)
                    ) {
                      const page =
                        r.request.params.kind === "search"
                          ? "search"
                          : "newtest";
                      sessionStorage.setItem(
                        "quant.replay." + page,
                        JSON.stringify(r.request.params),
                      );
                      location.hash = "/quant/" + page;
                      return;
                    }
                    sessionStorage.setItem(
                      "gl.quant.copy",
                      JSON.stringify(r.request.params),
                    );
                    location.hash = "/quant";
                  }}
                >
                  复制参数
                </Button>
              ),
            },
          ]}
        />
      )}
    </Flex>
  );
}
