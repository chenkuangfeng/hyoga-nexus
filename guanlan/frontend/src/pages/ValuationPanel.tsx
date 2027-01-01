import { ViewChoice } from "../features/stock/Sections";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Spin,
  Table,
  Tag,
} from "antd";
import { request } from "../api";
import { formatRatioPct as pct } from "../Market";

type Annual = {
  day: string;
  currency: string;
  standard: string;
  provider: string;
  values: Record<string, number>;
  sources: Record<string, { filing_date: string; id: number }>;
};
type Params = { as_of: string; peers: string[]; manufacturing: boolean };
type Peer = {
  symbol: string;
  provider: string | null;
  metrics: Record<string, number>;
};
type Cash = {
  year: number;
  growth: number;
  cash: string;
  factor: string;
  pv: string;
};
type Grid = {
  wacc: number;
  cells: { terminal: number; per_share: string | null }[];
};
type Scenario = {
  fcff: number;
  net_debt: number;
  minority: number;
  shares: number;
  growth: number;
  terminal: number;
  wacc?: number;
  capital?: Record<string, number>;
};
type Analysis = {
  id?: number;
  currency: string;
  annuals: Annual[];
  inputs: Params & { scenario?: Scenario };
  market_day: string | null;
  market_cap: number | null;
  market_provider: string | null;
  shares: number | null;
  shares_day: string | null;
  pledges: { day: string; holder: string; shares: number; provider: string }[];
  health: {
    dupont: Record<string, number | null>;
    cash_ratio: number | null;
    goodwill_ratio: number | null;
    z: number | null;
    z_missing: string[];
    tests: Record<string, boolean | null>;
    f: number | null;
    risks: string[];
  };
  comparison: {
    day: string | null;
    basis: string | null;
    rows: Peer[];
    stats: Record<
      string,
      { median: number; n: number; percentile: number | null }
    >;
  };
  dcf?: {
    model: string;
    wacc: number;
    equity_cost: number | null;
    rows: Cash[];
    grid: Grid[];
    pv: string;
    terminal_weight: number;
    pv_terminal: string;
    enterprise: string;
    equity: string;
    per_share: string;
    reference_ev: string | null;
    deviation: number | null;
    notes: string[];
  };
};
const num = (n: string | number | null | undefined) =>
  n == null
    ? "—"
    : Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 4 });
const fields: Record<string, string> = {
  assets: "总资产",
  liabilities: "总负债",
  current_assets: "流动资产",
  current_liabilities: "流动负债",
  retained_earnings: "留存收益",
  ebit: "息税前利润",
  revenue: "营业收入",
  market_cap: "同币种市值",
  equity: "权益",
  goodwill: "商誉",
  long_term_debt: "长期有息负债",
  cost: "营业成本",
  gross_profit: "毛利",
  net_income: "净利润",
  operating: "经营现金流",
  fcff: "企业自由现金流",
  equity_issued: "普通股发行额",
  minority: "少数股东权益",
  net_debt: "净债务",
  capex: "资本支出",
  cash: "货币资金",
};
const multiples: Record<string, string> = {
  pe: "PE",
  pb: "PB",
  ps: "PS",
  forward_pe: "预期 PE",
  peg: "PEG",
  ev_ebitda: "EV/EBITDA",
};
const group = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,180px),1fr))",
  gap: 12,
};
const card = {
  border: "1px solid var(--gl-border)",
  borderRadius: 8,
  padding: 14,
  minWidth: 0,
};

function Health({ data }: { data: Analysis }) {
  const { health: h, annuals } = data;
  const d = h.dupont;
  return (
    <>
      {!annuals.length ? (
        <Empty description="缺少截止日已入库且披露日期可核验的年度报表" />
      ) : (
        <>
          <p>
            {annuals[0].day} · {annuals[0].provider} ·{" "}
            {annuals[0].currency || "币种未知"} ·{" "}
            {annuals[0].standard || "准则未知"} · {annuals.length} 期可用年报
          </p>
          {annuals.length < 3 && (
            <Alert
              type="info"
              message="部分指标需要连续两至三年同来源、同币种和同准则的年报，缺失项保留为空。"
            />
          )}
          {h.risks.map((r) => (
            <Alert key={r} type="warning" message={r} />
          ))}
          <div className="gl-charts" style={{ marginTop: 12 }}>
            <section style={card}>
              <strong>杜邦分解 · ROE {pct(d.roe)}</strong>
              <p>
                净利率 {pct(d.margin)} × 资产周转率 {num(d.turnover)} × 权益乘数{" "}
                {num(d.multiplier)}
              </p>
              <p>
                净现比 {num(h.cash_ratio)}　商誉 / 权益 {pct(h.goodwill_ratio)}
              </p>
              <strong>Altman Z　{num(h.z)}</strong>
              <p>
                {!data.inputs.manufacturing
                  ? "原始 Z 模型仅适用于上市制造企业，请先确认适用性。"
                  : h.z_missing.length
                    ? "缺少或无效：" +
                      h.z_missing.map((k) => fields[k]).join("、")
                    : "使用最近可见市值和年报数据，不能单独作为违约判断。"}
              </p>
              <small>
                市值 {num(data.market_cap)} {data.currency} ·{" "}
                {data.market_day ?? "暂无行情"} {data.market_provider}
              </small>
            </section>
            <section style={card}>
              <strong>
                Piotroski F　{h.f == null ? "数据不足" : h.f + " / 9"}
              </strong>
              {Object.entries(h.tests).map(([name, flag]) => (
                <div className="gl-line" style={{ marginTop: 5 }} key={name}>
                  {name}
                  <Tag
                    color={
                      flag == null ? "default" : flag ? "success" : "warning"
                    }
                  >
                    {flag == null ? "缺数据" : flag ? "通过" : "未通过"}
                  </Tag>
                </div>
              ))}
            </section>
          </div>
          <details>
            <summary>查看年报输入与披露来源</summary>
            {annuals.map((a) => (
              <section key={a.day}>
                <h4>
                  {a.day} · {a.currency}
                </h4>
                {Object.entries(a.sources).map(([k, v]) => (
                  <p key={k}>
                    {k} #{v.id} · {a.provider} · 披露 {v.filing_date ?? "—"}
                  </p>
                ))}
                <div style={group}>
                  {Object.entries(a.values).map(([k, v]) => (
                    <span key={k}>
                      {fields[k] ?? k} {num(v)}
                    </span>
                  ))}
                </div>
              </section>
            ))}
          </details>
        </>
      )}
      <h4>近期股份质押记录</h4>
      {data.pledges.length ? (
        data.pledges.map((p, i) => (
          <p key={i}>
            {p.day}　{p.holder}　{num(p.shares)} 股 · {p.provider}
          </p>
        ))
      ) : (
        <small>未查到可见记录，无法据此排除质押风险。</small>
      )}
    </>
  );
}
function Comparison({ data }: { data: Analysis }) {
  const c = data.comparison;
  return (
    <>
      <p>
        基准日 {c.day ?? "—"} · {c.basis ?? "口径未知"}
        。仅统计指定同行同日、同口径的正倍数，分位表示不高于目标股的同行占比。
      </p>
      <Table<Peer>
        size="small"
        pagination={false}
        rowKey="symbol"
        dataSource={c.rows}
        scroll={{ x: 800 }}
        columns={[
          { title: "标的", dataIndex: "symbol" },
          { title: "来源", render: (_, r) => r.provider ?? "无匹配" },
          ...Object.entries(multiples).map(([k, label]) => ({
            title: label,
            render: (_: unknown, r: Peer) => num(r.metrics[k]),
          })),
        ]}
      />
      {Object.keys(c.stats).length ? (
        <div style={{ ...group, marginTop: 16 }}>
          {Object.entries(c.stats).map(([k, s]) => (
            <section style={card} key={k}>
              <strong>
                {multiples[k]} · {s.n} 家
              </strong>
              <p>中位数 {num(s.median)}</p>目标分位 {pct(s.percentile)}
            </section>
          ))}
        </div>
      ) : (
        <Empty description="没有可比较样本，请指定同行并检查估值日期及口径" />
      )}
    </>
  );
}

const capFields: Record<string, string> = {
  risk_free: "无风险利率 (%)",
  premium: "市场风险溢价 (%)",
  beta: "Beta",
  debt_cost: "税前债务成本 (%)",
  debt_weight: "债务市值权重 (%)",
  tax: "所得税率 (%)",
};
function Discount({ data }: { data: Analysis }) {
  const d = data.dcf!,
    s = data.inputs.scenario!;
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <strong>
        估值快照 #{data.id} · 截止 {data.inputs.as_of} · {data.currency} ·{" "}
        {d.model}
      </strong>
      <div style={group}>
        {[
          ["每股估算", d.per_share],
          ["企业价值", d.enterprise],
          ["股权价值", d.equity],
          ["终值现值", d.pv_terminal],
        ].map(([k, v]) => (
          <section key={k} style={card}>
            {k}
            <div
              style={{
                fontSize: 20,
                fontWeight: 600,
                overflowWrap: "anywhere",
              }}
            >
              {num(v)}
            </div>
          </section>
        ))}
      </div>
      <small>
        基期 FCFF {num(s.fcff)} · 股数 {num(s.shares)} · 净债务{" "}
        {num(s.net_debt)} · 少数股东权益 {num(s.minority)} · 首年增长{" "}
        {pct(s.growth)} · 永续增长 {pct(s.terminal)} · WACC {pct(d.wacc)}
      </small>
      {s.capital && (
        <small>
          {Object.entries(s.capital)
            .map(
              ([k, v]) => capFields[k] + " " + num(k === "beta" ? v : v * 100),
            )
            .join(" · ")}{" "}
          · 股权成本 {pct(d.equity_cost)}
        </small>
      )}
      <span>
        终值占比 {pct(d.terminal_weight)} · 参考企业价值 {num(d.reference_ev)} ·
        偏离 {pct(d.deviation, true)} · 市值日期 {data.market_day ?? "—"}
      </span>
      {d.notes.map((n) => (
        <Alert type="warning" message={n} key={n} />
      ))}
      <Table<Cash>
        size="small"
        rowKey="year"
        dataSource={d.rows}
        pagination={false}
        scroll={{ x: 540 }}
        columns={[
          { title: "预测年", dataIndex: "year" },
          { title: "增长率", dataIndex: "growth", render: (v) => pct(v) },
          { title: "FCFF", dataIndex: "cash", render: num },
          { title: "折现系数", dataIndex: "factor" },
          { title: "现值", dataIndex: "pv", render: num },
        ]}
      />
      <strong>每股估算敏感性 · 行为 WACC，列为永续增长率</strong>
      <Table<Grid>
        rowKey="wacc"
        pagination={false}
        dataSource={d.grid}
        size="small"
        scroll={{ x: 420 }}
        columns={[
          { title: "WACC", dataIndex: "wacc", render: (v) => pct(v) },
          ...d.grid[1].cells.map((cell, i) => ({
            title: pct(cell.terminal),
            render: (_: unknown, r: Grid, j: number) =>
              i === 1 && j === 1 ? (
                <Tag color="processing">{num(r.cells[i].per_share)}</Tag>
              ) : (
                num(r.cells[i].per_share)
              ),
          })),
        ]}
      />
      <small>
        两项假设分别上下浮动 1 个百分点。折现率非正或不高于永续增长率的组合显示
        —。
      </small>
    </Space>
  );
}

/** 显式提交估值才保存快照，回看只读，避免把新行情混入旧情景。 */
function Calculator({
  base,
  data,
  params,
  onSaved,
}: {
  base: string;
  data: Analysis;
  params: Params;
  onSaved: (id: number) => void;
}) {
  const [cap, setCap] = useState(false);
  const [form] = Form.useForm();
  const current = data.annuals[0];
  const usable = current?.currency === data.currency ? current.values : {};
  const mutation = useMutation({
    mutationFn: (scenario: Scenario) =>
      request<Analysis>(base, "POST", { ...params, scenario }),
    onSuccess: (r) => {
      if (r?.id) onSaved(r.id);
    },
  });
  function submit(v: Record<string, number>) {
    const scenario: Scenario = {
      fcff: v.fcff,
      shares: v.shares,
      net_debt: v.net_debt,
      minority: v.minority,
      growth: v.growth / 100,
      terminal: v.terminal / 100,
    };
    if (cap)
      scenario.capital = Object.fromEntries(
        Object.keys(capFields).map((k) => [
          k,
          k === "beta" ? v[k] : v[k] / 100,
        ]),
      );
    else scenario.wacc = v.wacc / 100;
    mutation.mutate(scenario);
  }
  function input(k: string, label: string, min = -1e20, max = 1e20) {
    return (
      <Form.Item
        key={k}
        label={label}
        name={k}
        rules={[{ required: true, message: "请填写该项" }]}
      >
        <InputNumber min={min} max={max} style={{ width: "100%" }} />
      </Form.Item>
    );
  }
  return (
    <>
      <p>
        按 {data.currency}{" "}
        元、股填写。基期为年度企业自由现金流，增长率在五年内线性过渡到永续增长率。所有输入均需自行核对。
      </p>
      <p>
        同币种年报 {current?.currency === data.currency ? current.day : "—"} ·
        经营现金流 {num(usable.operating)} · 资本支出 {num(usable.capex)} ·
        总股本日期 {data.shares_day ?? "—"}
      </p>
      <Form
        form={form}
        layout="vertical"
        disabled={mutation.isPending}
        initialValues={{
          shares: data.shares,
          fcff: usable.fcff,
          net_debt: usable.net_debt,
          minority: usable.minority,
        }}
        onFinish={submit}
      >
        <div style={group}>
          {input("fcff", "基期 FCFF", 0.000001)}
          {input("shares", "总股本（股）", 1)}
          {input("net_debt", "净债务")}
          {input("minority", "少数股东权益", 0)}
          {input("growth", "首年增长率 (%)", -50, 100)}
          {input("terminal", "永续增长率 (%)", -50, 100)}
        </div>
        <Form.Item>
          <Checkbox checked={cap} onChange={(e) => setCap(e.target.checked)}>
            通过 CAPM 和资本结构计算 WACC
          </Checkbox>
        </Form.Item>
        <div style={group}>
          {cap
            ? Object.entries(capFields).map(([k, label]) =>
                input(k, label, k === "beta" ? -5 : 0, k === "beta" ? 5 : 100),
              )
            : input("wacc", "WACC (%)", 0.000001, 100)}
        </div>
        {mutation.error && (
          <Alert type="error" message={mutation.error.message} />
        )}
        <Button type="primary" htmlType="submit" loading={mutation.isPending}>
          计算并保存情景
        </Button>
      </Form>
    </>
  );
}

export function ValuationPanel({ symbol }: { symbol: string }) {
  const base = "research/valuation/" + encodeURIComponent(symbol);
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const [day, setDay] = useState(today);
  const [peers, setPeers] = useState<string[]>([]);
  const [manufacturing, setManufacturing] = useState(false);
  const [saved, setSaved] = useState<number>();
  const [tab, setTab] = useState("health");
  const params = { as_of: day, peers, manufacturing };
  const key = ["market", "valuation", symbol];
  const history = useQuery({
    queryKey: [...key, "history"],
    queryFn: () =>
      request<{ id: number; as_of: string; per_share: string }[]>(base),
  });
  const valid = !!day && day <= today;
  const { data, isError, error, isFetching } = useQuery({
    queryKey: [...key, saved ?? params],
    enabled: valid || !!saved,
    queryFn: () =>
      saved
        ? request<Analysis>(base + "/" + saved)
        : request<Analysis>(base, "POST", params),
  });
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Space wrap>
        <Select
          allowClear
          aria-label="估值快照"
          placeholder="当前数据 · 选择历史快照"
          style={{ width: 245 }}
          value={saved}
          onChange={(id) => {
            setSaved(id);
            if (id) setTab("dcf");
          }}
          options={history.data?.map((r) => ({
            value: r.id,
            label: `#${r.id} · ${r.as_of} · 每股 ${num(r.per_share)}`,
          }))}
        />
        {saved ? (
          <Button onClick={() => setSaved(undefined)}>返回当前数据</Button>
        ) : (
          <>
            <label>
              体检截止日{" "}
              <Input
                type="date"
                max={today}
                style={{ width: 160 }}
                value={day}
                onChange={(e) => setDay(e.target.value)}
              />
            </label>
            <Checkbox
              checked={manufacturing}
              onChange={(e) => setManufacturing(e.target.checked)}
            >
              确认属于上市制造业
            </Checkbox>
          </>
        )}
      </Space>
      {!saved && (
        <Select
          mode="tags"
          aria-label="指定同行"
          placeholder="指定同行代码，回车确认，如 SH.600000、HK.00700"
          maxCount={10}
          tokenSeparators={[",", "，", " "]}
          style={{ width: "100%" }}
          open={false}
          value={peers}
          onChange={(codes) => setPeers(codes.map((s) => s.toUpperCase()))}
        />
      )}
      {!valid && !saved ? (
        <Alert type="warning" message="请选择有效截止日" />
      ) : isError ? (
        <Alert type="error" message={error.message} />
      ) : isFetching || !data ? (
        <Spin />
      ) : (
        <ViewChoice
          label="估值工具"
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "health",
              label: "年度体检",
              children: <Health data={data} />,
            },
            {
              key: "peers",
              label: "同行对比",
              children: <Comparison data={data} />,
            },
            {
              key: "dcf",
              label: "DCF 估值",
              children: data.dcf ? (
                <Discount data={data} />
              ) : (
                <Calculator
                  key={day}
                  data={data}
                  params={params}
                  base={base}
                  onSaved={(id) => {
                    setSaved(id);
                    history.refetch();
                  }}
                />
              ),
            },
          ]}
        />
      )}
    </Space>
  );
}
