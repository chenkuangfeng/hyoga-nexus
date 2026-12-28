import { Alert, Button, Drawer, Table } from "antd";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../api";
import type { Result, Screen } from "./model";

type Risk = {
  samples: number;
  intervals: number;
  start?: string;
  end?: string;
  sectors?: Record<string, number>;
  volatility?: number;
  var?: number;
  cvar?: number;
  drawdown?: number | null;
  contributions?: number[] | null;
  correlations?: (number | null)[][];
};
const pct = (n?: number | null) =>
  n == null ? "—" : (100 * n).toFixed(2) + "%";

/** 快照使用已执行条件，风险窗口固定在原筛选结果的最近市场日期。 */
export function BasketTools({
  symbols,
  data,
  spec,
}: {
  symbols: string[];
  data: Result;
  spec: Screen;
}) {
  const [open, setOpen] = useState(false);
  const as_of = Object.values(data.dates).filter(Boolean).sort().at(-1);
  const body = { symbols, as_of };
  const {
    data: r,
    error,
    isFetching,
  } = useQuery({
    queryKey: ["screening/risk", body],
    queryFn: () => request<Risk>("screening/risk", "POST", body),
    enabled: open,
    retry: false,
  });
  function download() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify({ version: 1, spec, data })], {
        type: "application/json",
      }),
    );
    a.download = "选股快照-" + (as_of ?? "无日线") + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  return (
    <>
      <Button onClick={download}>导出快照</Button>
      <Button
        disabled={!as_of || symbols.length < 2 || symbols.length > 20}
        onClick={() => setOpen(true)}
      >
        组合风险（勾选 2–20 只）
      </Button>
      <Drawer
        width={720}
        title="等权组合风险"
        open={open}
        onClose={() => setOpen(false)}
      >
        <p>
          人民币 100% · 每日等权 · 每只 {pct(1 / symbols.length)} · 最多 120
          个本地交易区间
        </p>
        <p>{symbols.join("、")}</p>
        <Alert
          type="info"
          message="按不复权收盘价计算，除权除息可能放大波动。缺价跳过相邻收益，有缺口时不计算最大回撤。"
        />
        {isFetching && <p role="status">正在读取本地日线…</p>}
        {error && <Alert type="error" message={error.message} />}
        {r && (
          <>
            <p>
              {r.start} 至 {r.end} · 有效区间 {r.samples}/{r.intervals}
            </p>
            <p>
              行业敞口　
              {Object.entries(r.sectors ?? {})
                .map(([k, v]) => k + " " + pct(v / symbols.length))
                .join("　")}
            </p>
            {r.samples < 20 ? (
              <Alert
                type="warning"
                message="共同收益不足 20 期，无法估算风险"
              />
            ) : (
              <>
                <p>
                  日波动率 {pct(r.volatility)}　最大回撤 {pct(r.drawdown)}
                </p>
                <p>
                  单日损失 VaR（95%） {pct(r.var)}　CVaR {pct(r.cvar)}
                </p>
                <h4>风险贡献与收益相关性</h4>
                <Table
                  size="small"
                  pagination={false}
                  scroll={{ x: "max-content" }}
                  rowKey="symbol"
                  dataSource={symbols.map((symbol, i) => ({ symbol, i }))}
                  columns={[
                    { title: "证券", dataIndex: "symbol", fixed: "left" },
                    {
                      title: "方差贡献",
                      render: (_, row) => pct(r.contributions?.[row.i]),
                    },
                    ...symbols.map((title, j) => ({
                      title,
                      key: title,
                      render: (_: unknown, row: { i: number }) =>
                        r.correlations?.[row.i][j]?.toFixed(3) ?? "—",
                    })),
                  ]}
                />
                <p>
                  损失取收益的相反数，VaR 为第 95 百分位，CVaR
                  为达到或超过该值的平均损失。无波动时相关性未定义。
                </p>
              </>
            )}
          </>
        )}
      </Drawer>
    </>
  );
}
