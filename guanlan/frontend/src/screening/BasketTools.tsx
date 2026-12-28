import {
  Alert,
  Button,
  Drawer,
  Form,
  InputNumber,
  Select,
  Space,
  Table,
} from "antd";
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
  comparison?: Comparison;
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
                <Models symbols={symbols} asOf={as_of!} />
              </>
            )}
          </>
        )}
      </Drawer>
    </>
  );
}

type Comparison = {
  errors: string[];
  shrinkage?: number;
  sectors?: string[];
  rows?: { name: string; weights: number[]; volatility: number }[];
};
type Params = {
  single: number;
  sector: number;
  exposure: number;
  aversion: number;
  symbol?: string;
  excess?: number;
};

/** 仅提交已确认参数。编辑假设后移除旧结果，避免混用两组限制。 */
function Models({ symbols, asOf }: { symbols: string[]; asOf: string }) {
  const [params, submit] = useState<Params>();
  const [form] = Form.useForm<Params>();
  const view = Form.useWatch("symbol", form);
  const body = {
    symbols,
    as_of: asOf,
    limits: params && {
      single: params.single / 100,
      sector: params.sector / 100,
      exposure: params.exposure / 100,
      aversion: params.aversion,
      view: params.symbol
        ? { symbol: params.symbol, excess: params.excess! / 100 }
        : null,
    },
  };
  const { data, error, isFetching } = useQuery({
    queryKey: ["screening/risk", body],
    queryFn: () => request<Risk>("screening/risk", "POST", body),
    enabled: !!params,
    retry: false,
  });
  const c = params ? data?.comparison : undefined;
  return (
    <>
      <h4>受限组合模型比较</h4>
      <p>
        纯多头，未配置部分为零收益现金。上限按全部净值计。风险平价与 HRP
        先求目标，再调整到约束范围，调整后贡献可能不相等。
      </p>
      <Form
        form={form}
        layout="vertical"
        initialValues={{ single: 100, sector: 100, exposure: 100, aversion: 3 }}
        onValuesChange={() => submit(undefined)}
        onFinish={submit}
      >
        <Space wrap align="start">
          {Object.entries({
            single: "单股上限 (%)",
            sector: "行业上限 (%)",
            exposure: "股票总敞口 (%)",
            aversion: "风险厌恶系数",
          }).map(([k, label]) => (
            <Form.Item
              key={k}
              name={k}
              label={label}
              rules={[{ required: true, message: "请填写参数" }]}
            >
              <InputNumber min={k === "aversion" ? 0.1 : 1} max={100} />
            </Form.Item>
          ))}
        </Space>
        <Space wrap align="start">
          <Form.Item name="symbol" label="Black-Litterman 观点（选填）">
            <Select
              allowClear
              placeholder="选择证券"
              style={{ width: 200 }}
              options={symbols.map((value) => ({ value }))}
            />
          </Form.Item>
          {view && (
            <Form.Item
              name="excess"
              preserve={false}
              label="单日超额收益假设 (%)"
              rules={[{ required: true, message: "请填写观点" }]}
            >
              <InputNumber min={-100} max={100} />
            </Form.Item>
          )}
        </Space>
        <div>
          <Button htmlType="submit" loading={isFetching}>
            比较模型
          </Button>
        </div>
      </Form>
      {error && params && <Alert type="error" message={error.message} />}
      {params && data && !c && (
        <Alert type="warning" message="共同样本已变化，请重新打开组合风险" />
      )}
      {c?.errors.map((e) => (
        <Alert type="warning" key={e} message={e} />
      ))}
      {c?.rows && (
        <>
          <p>
            Ledoit-Wolf 收缩强度 {pct(c.shrinkage)} ·
            权重和日波动率均按样本估算。观点采用等权均衡先验，观点误差方差与对应先验方差相同。
          </p>
          <Table
            size="small"
            rowKey="name"
            pagination={false}
            scroll={{ x: "max-content" }}
            dataSource={c.rows}
            columns={[
              { title: "模型", dataIndex: "name", fixed: "left" },
              { title: "日波动率", render: (_, row) => pct(row.volatility) },
              ...symbols.map((s, i) => ({
                title: s + " · " + c.sectors?.[i],
                key: s,
                render: (_: unknown, row: { weights: number[] }) =>
                  pct(row.weights[i]),
              })),
            ]}
          />
        </>
      )}
    </>
  );
}
