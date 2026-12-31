import { Dashboard } from "../features/dragon/Dashboard";
import { FactorLab, type LabSnapshot } from "./FactorLab";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Empty,
  Flex,
  Form,
  InputNumber,
  Input,
  Select,
  Space,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { useQuery, useMutation } from "@tanstack/react-query";
import { request } from "../api";
import { Grid, show } from "../review/shared";

type Row = Record<string, unknown>;
type Entry = { day: string; edition: string; settlement: Row[] | null };
type Directory = { rows: Entry[]; performance: Row[]; llm: boolean };
type PickRow = {
  symbol: string;
  scenarios: Row[];
  cases: Row[];
  drivers?: Row;
  factors: Row;
  neighbors: Row;
};
type Snapshot = {
  auction?: Record<string, { gap: number; scenario: Row }>;
  settlement?: Row[];
  payload: LabSnapshot & {
    day: string;
    market: string;
    warnings: string[];
    selected: PickRow[];
    model: {
      name: string;
      reason?: string;
      fit?: number;
      calibration?: number;
    };
    profiles: { name: string; code: string; styles: Row; n: number }[];
    seats: Row[];
    edges: Edge[];
    coverage: Record<string, Row>;
    counts: Row;
    backtest: Row[];
  };
};
type Edge = { left: string; right: string; n: number };
const measures = {
  n: "有效样本",
  win: "盈利率（%）",
  gain: "均值（%）",
  risk: "亏损≥5%（%）",
};
const settled = {
  symbol: "股票",
  status: "结算状态",
  gap: "开盘涨幅（%）",
  profit: "净收益（%）",
};
const pairs = (row: Row) =>
  Object.entries(row).map(([k, v]) => (
    <Tag key={k}>
      {k} {show(v)}
    </Tag>
  ));

/** 仅绘制最常见的六组共买，完整统计见下表。 */
function Network({ edges }: { edges: Edge[] }) {
  const top = edges.slice(0, 6);
  const nodes = [...new Set(top.flatMap((e) => [e.left, e.right]))];
  const point = (s: string) => {
    const angle = (nodes.indexOf(s) * 2 * Math.PI) / nodes.length;
    return { x: 400 + 205 * Math.cos(angle), y: 185 + 146 * Math.sin(angle) };
  };
  return (
    <>
      {top.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <svg
            viewBox="0 0 800 370"
            style={{ minWidth: 720, maxWidth: 960, width: "100%" }}
            role="img"
            aria-label="共买次数最多的六组席位，线宽代表样本数"
          >
            {top.map((e, i) => (
              <line
                key={i}
                x1={point(e.left).x}
                y1={point(e.left).y}
                x2={point(e.right).x}
                y2={point(e.right).y}
                stroke="#4385c5"
                opacity=".65"
                strokeWidth={1 + (5 * e.n) / top[0].n}
              >
                <title>{e.n} 次</title>
              </line>
            ))}
            {nodes.map((s) => (
              <g key={s} transform={`translate(${point(s).x} ${point(s).y})`}>
                <circle r="6" fill="#4385c5" />
                <text
                  y="-12"
                  fill="currentColor"
                  textAnchor="middle"
                  fontSize="12"
                >
                  {s.slice(-15)}
                  <title>{s}</title>
                </text>
              </g>
            ))}
          </svg>
        </div>
      )}
      <Grid
        rows={edges}
        fields={{ left: "席位一", right: "席位二", ...measures }}
      />
    </>
  );
}

type Alias = {
  code: string;
  label: string;
  evidence: string;
  since: string;
  until_day: string;
  confidence: number;
};
function Annotation({
  code,
  day,
  alias,
  reload,
}: {
  code: string;
  day: string;
  alias?: Alias;
  reload: () => void;
}) {
  const save = useMutation({
    mutationFn: (values: Alias) =>
      request("dragon/alias", "PUT", { ...values, code }),
    onSuccess: reload,
  });
  return (
    <Form
      layout="inline"
      initialValues={
        alias
          ? {
              label: alias.label,
              since: alias.since,
              until_day: alias.until_day,
              evidence: alias.evidence,
              confidence: alias.confidence,
            }
          : { since: day, until_day: day, confidence: 50 }
      }
      onFinish={(v) => save.mutate(v)}
    >
      <Form.Item name="label" label="研究别名" rules={[{ required: true }]}>
        <Input maxLength={60} />
      </Form.Item>
      <Form.Item name="evidence" label="依据" rules={[{ required: true }]}>
        <Input maxLength={300} />
      </Form.Item>
      <Form.Item
        name="confidence"
        label="置信度（%）"
        rules={[{ required: true }]}
      >
        <InputNumber precision={0} min={0} max={100} />
      </Form.Item>
      <Form.Item name="since" label="起始" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
      <Form.Item name="until_day" label="截至" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
      <Button htmlType="submit" loading={save.isPending}>
        保存标注
      </Button>
      {save.isSuccess && <Tag color="green">已保存</Tag>}
      {save.isError && <Tag color="red">保存失败，请核对日期</Tag>}
    </Form>
  );
}

const sections: Record<string, { title: string; tabs: string[] }> = {
  selected: { title: "每日精选", tabs: ["selected"] },
  boards: {
    title: "龙虎榜总览",
    tabs: ["seats", "activity", "stocks", "themes", "quality"],
  },
  profiles: { title: "游资看板", tabs: ["profiles", "favorites", "graph"] },
  history: { title: "历史回测", tabs: ["test", "examples"] },
  lab: { title: "因子实验室", tabs: ["lab"] },
};

/** 单日榜按可核验席位净额汇总，排除区间榜和冲突记录。 */
function movements(seats: Row[], by: "name" | "symbol" | "theme") {
  const groups = new Map<
    string,
    {
      label: string;
      buy: number;
      sell: number;
      net: number;
      stocks: Set<string>;
      rows: Row[];
    }
  >();
  for (const r of seats) {
    if (
      r.window !== "单日" ||
      r.conflict ||
      r.net == null ||
      !r[by] ||
      (by === "name" && !r.code)
    )
      continue;
    const key = String(by === "name" ? r.code : r[by]);
    const g = groups.get(key) ?? {
      label: String(r[by]),
      buy: 0,
      sell: 0,
      net: 0,
      stocks: new Set<string>(),
      rows: [] as Row[],
    };
    g.buy += Number(r.buy);
    g.sell += Number(r.sell);
    g.net += Number(r.net);
    g.stocks.add(String(r.symbol));
    g.rows.push(r);
    groups.set(key, g);
  }
  return [...groups.values()]
    .sort((a, b) => b.net - a.net)
    .map((r) => ({
      ...r,
      count: r.stocks.size,
      net: Number(r.net.toFixed(2)),
    }));
}

function Report({
  section,
  snapshot,
  replay,
  query,
  llm,
}: {
  snapshot: Snapshot;
  section: string;
  replay: boolean;
  query: string;
  llm: boolean;
}) {
  const d = snapshot.payload;
  const aliases = useQuery({
    queryKey: ["dragon", "aliases", d.day],
    queryFn: () =>
      request<Record<string, Alias>>("dragon/aliases?day=" + d.day),
  });
  const dictionary = aliases.data ?? {};
  const [search, setSearch] = useState("");
  const following = useQuery({
    queryKey: ["dragon", "following"],
    queryFn: () => request<string[]>("dragon/following"),
  });
  const favorites = following.data ?? [];
  const follow = useMutation({
    mutationFn: (code: string) =>
      request("dragon/following", "PUT", {
        code,
        enabled: !favorites.includes(code),
      }),
    onSuccess: () => void following.refetch(),
  });
  const [symbol, setSymbol] = useState("");
  const explain = useMutation({
    mutationFn: () => request<string>("dragon/explain?" + query, "POST"),
  });
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Flex wrap gap={8}>
        <Tag color={replay ? "gold" : "blue"}>
          {replay ? "历史回放 · 含后续修订" : "已发布"}
        </Tag>
        <strong>
          {d.market} · {d.day}
        </strong>
        <Tag>{d.model.name}</Tag>
        {d.model.reason}
        {d.model.fit &&
          `训练 ${d.model.fit} 条 · 校准 ${d.model.calibration} 条`}
      </Flex>
      {d.warnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message="暂停精选"
          description={d.warnings.join(" · ")}
        />
      )}
      <Tabs
        key={section}
        tabBarStyle={
          sections[section].tabs.length === 1 ? { display: "none" } : undefined
        }
        items={[
          {
            key: "selected",
            label: "每日精选",
            children: (
              <>
                <Typography.Paragraph type="secondary">
                  T+1 开盘至 T+2 收盘，假设往返成本 0.25%。
                  {d.model.fit
                    ? "盈利概率经过校准，尾部风险为模型估计。"
                    : "数值为近邻历史统计，未经概率校准。"}
                  仅供研究。
                </Typography.Paragraph>
                <Grid
                  rows={d.selected}
                  fields={{
                    symbol: "股票",
                    theme: "题材 / 行业",
                    style: "形态",
                    buyers: "净买席位",
                    "estimate.win": "盈利（%）",
                    "estimate.gain": "净收益（%）",
                    "estimate.risk": "亏损≥5%（%）",
                    score: "规则分",
                  }}
                  expand={(x) => (
                    <Space direction="vertical" style={{ width: "100%" }}>
                      <strong>因子原值 · 比例以小数表示</strong>
                      <Flex wrap gap={6}>
                        {pairs(x.factors)}
                      </Flex>
                      {x.drivers && (
                        <div>LightGBM 对数几率贡献 {pairs(x.drivers)}</div>
                      )}
                      <div>
                        近邻样本 {show(x.neighbors.n)} 条 · 盈利率{" "}
                        {show(x.neighbors.win)}%
                      </div>
                      {snapshot.auction?.[x.symbol] && (
                        <div>
                          竞价涨幅 {snapshot.auction[x.symbol].gap}% ·
                          区间历史均值{" "}
                          {show(snapshot.auction[x.symbol].scenario.gain)}%
                        </div>
                      )}
                      <Grid
                        rows={x.scenarios}
                        fields={{ label: "开盘情景", ...measures }}
                      />
                      <Grid
                        rows={x.cases}
                        fields={{
                          day: "相似日期",
                          symbol: "股票",
                          style: "形态",
                          gap: "开盘涨幅（%）",
                          profit: "净收益（%）",
                        }}
                      />
                    </Space>
                  )}
                />
                {llm && !replay && d.selected.length > 0 && (
                  <>
                    <Button
                      onClick={() => explain.mutate()}
                      loading={explain.isPending}
                    >
                      本机模型解读
                    </Button>
                    {explain.isError && (
                      <Alert type="error" message="本机模型不可用" />
                    )}
                    <p style={{ whiteSpace: "pre-wrap" }}>{explain.data}</p>
                  </>
                )}
                {snapshot.settlement && (
                  <Grid rows={snapshot.settlement} fields={settled} />
                )}
              </>
            ),
          },
          {
            key: "seats",
            label: "龙虎榜复盘",
            children: (
              <>
                <Select
                  style={{ minWidth: 200, marginBottom: 12 }}
                  allowClear
                  showSearch
                  placeholder="筛选股票"
                  value={symbol || undefined}
                  options={[
                    ...new Set(d.seats.map((r) => String(r.symbol))),
                  ].map((value) => ({ value }))}
                  onChange={(v) => setSymbol(v ?? "")}
                />
                <Grid
                  rows={d.seats.filter((r) => !symbol || r.symbol === symbol)}
                  expand={(r) => (
                    <Grid
                      rows={(r.details as Row[]) ?? []}
                      fields={{
                        event_id: "披露编号",
                        side: "方向",
                        rank: "排名",
                        provider: "来源",
                      }}
                    />
                  )}
                  fields={{
                    symbol: "股票",
                    window: "窗口",
                    name: "营业部",
                    buy: "买入",
                    sell: "卖出",
                    net: "净额",
                    reasons: "原因",
                    conflict: "金额冲突",
                  }}
                />
              </>
            ),
          },
          ...(["name", "symbol", "theme"] as const).map((by, i) => ({
            key: ["activity", "stocks", "themes"][i],
            label: ["游资动向", "个股资金博弈", "题材与资金流向"][i],
            children: (
              <>
                <Typography.Paragraph type="secondary">
                  仅汇总单日榜中金额完整且无冲突的披露席位。游资动向只统计有代码的席位，题材仅含已匹配记录。
                </Typography.Paragraph>
                <Grid
                  rows={movements(d.seats, by)}
                  fields={{
                    label: ["营业部", "股票", "题材"][i],
                    count: "股票数",
                    buy: "买入",
                    sell: "卖出",
                    net: "净额",
                  }}
                  expand={(g) => (
                    <Grid
                      rows={g.rows}
                      fields={{
                        symbol: "股票",
                        name: "席位",
                        buy: "买入",
                        sell: "卖出",
                        net: "净额",
                      }}
                    />
                  )}
                />
              </>
            ),
          })),
          {
            key: "favorites",
            label: "我的关注",
            children: (
              <Grid
                rows={favorites.map((code) => ({
                  ...d.profiles.find((r) => r.code === code),
                  code,
                }))}
                fields={{ code: "席位代码", name: "营业部", ...measures }}
                action={(r) => (
                  <Button type="link" onClick={() => follow.mutate(r.code)}>
                    取消关注
                  </Button>
                )}
              />
            ),
          },
          {
            key: "profiles",
            label: "席位档案与排名",
            children: (
              <>
                <Input.Search
                  style={{ maxWidth: 360 }}
                  placeholder="搜索营业部或席位代码"
                  allowClear
                  onChange={(e) => setSearch(e.target.value)}
                />
                <p>
                  按可核验席位统计，满 20
                  条按平均收益排序。别名为当前研究标注，不参与历史计算。展开可编辑，起始日相同会更新标注。
                </p>
                <Grid
                  rows={d.profiles
                    .filter((r) =>
                      (
                        r.name +
                        r.code +
                        (dictionary[r.code]?.label ?? "")
                      ).includes(search),
                    )
                    .map((r) => ({
                      ...r,
                      alias: dictionary[r.code]?.label,
                      rank: r.n >= 20 ? "入榜" : "观察",
                    }))}
                  fields={{
                    rank: "状态",
                    alias: "研究别名",
                    name: "营业部",
                    code: "代码",
                    ...measures,
                    "recent.win": "近20次盈利率（%）",
                  }}
                  action={(r) => (
                    <Button
                      type="link"
                      loading={follow.isPending && follow.variables === r.code}
                      onClick={() => follow.mutate(r.code)}
                    >
                      {favorites.includes(r.code) ? "取消关注" : "关注"}
                    </Button>
                  )}
                  expand={(r) => (
                    <>
                      <div>形态分布 {pairs(r.styles)}</div>
                      <Annotation
                        key={r.code}
                        code={r.code}
                        day={d.day}
                        alias={dictionary[r.code]}
                        reload={() => void aliases.refetch()}
                      />
                    </>
                  )}
                />
              </>
            ),
          },
          {
            key: "graph",
            label: "共买关系",
            children: (
              <>
                <p>连线表示共同披露净买入，不能据此推断交易协作。</p>
                <Network edges={d.edges} />
              </>
            ),
          },
          {
            key: "test",
            label: "策略回放",
            children: (
              <>
                <p>
                  逐日规则排序，最多 311 个连续交易日。受限样本不计入均值。
                  {pairs(d.counts)}
                </p>
                <Grid
                  rows={d.backtest}
                  fields={{ group: "分组", ...measures }}
                />
              </>
            ),
          },
          {
            key: "examples",
            label: "相似案例",
            children: (
              <Grid
                rows={d.selected.flatMap((r) =>
                  r.cases.map((c) => ({ ...c, target: r.symbol })),
                )}
                fields={{
                  target: "入选股票",
                  day: "相似日期",
                  symbol: "样本股票",
                  style: "形态",
                  profit: "净收益（%）",
                }}
              />
            ),
          },
          {
            key: "lab",
            label: "因子研究实验室",
            children: <FactorLab snapshot={d} />,
          },
          {
            key: "quality",
            label: "数据覆盖",
            children: (
              <Grid
                rows={Object.entries(d.coverage).map(([name, r]) => ({
                  name,
                  ...r,
                }))}
                fields={{
                  name: "数据集",
                  count: "行数",
                  from: "起始",
                  to: "截止",
                  providers: "来源",
                }}
              />
            ),
          },
        ].filter((item) => sections[section].tabs.includes(item.key))}
      />
    </Space>
  );
}

/** 选择已发布版本或按日期只读回放。 */
export function DragonPage({
  active,
  section,
}: {
  active: boolean;
  section: string;
}) {
  const [market, setMarket] = useState("SH");
  return (
    <Card
      title={sections[section]?.title ?? "游资分析"}
      extra={
        <Select
          value={market}
          onChange={setMarket}
          options={["SH", "SZ", "BJ"].map((value, i) => ({
            value,
            label: ["沪市", "深市", "北交所"][i],
          }))}
        />
      }
    >
      <MarketView
        key={market}
        active={active}
        market={market}
        section={sections[section] ? section : "selected"}
      />
    </Card>
  );
}
function MarketView({
  market,
  active,
  section,
}: {
  market: string;
  active: boolean;
  section: string;
}) {
  const [choice, setChoice] = useState("");
  const directory = useQuery({
    queryKey: ["dragon", market],
    enabled: active,
    queryFn: () => request<Directory>("dragon?market=" + market),
  });
  const rows = directory.data?.rows ?? [];
  const key = (r: Entry) => r.day + " " + r.edition;
  const value = choice || (rows[0] ? key(rows[0]) : "");
  const [day, edition] = value.split(" ");
  const query = new URLSearchParams({ market, day, edition }).toString();
  const result = useQuery({
    queryKey: ["dragon", query],
    enabled: active && !!value,
    queryFn: () => request<Snapshot>("dragon/report?" + query),
    retry: false,
  });
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Flex gap={10} wrap>
        <Select
          style={{ minWidth: 224 }}
          placeholder="选择已发布报告"
          value={edition === "replay" ? undefined : value || undefined}
          options={rows.map((r) => ({ value: key(r), label: key(r) }))}
          onChange={setChoice}
        />
        <DatePicker
          placeholder="选择日期回放"
          value={null}
          onChange={(_, value) => value && setChoice(value + " replay")}
        />
        <Button
          loading={directory.isFetching || result.isFetching}
          onClick={() => {
            void directory.refetch();
            if (value) void result.refetch();
          }}
        >
          刷新
        </Button>
      </Flex>
      {["boards","profiles"].includes(section)&&<Dashboard market={market} day={choice?day:""} profile={section==="profiles"} onDay={d=>setChoice(d+" replay")}/> }
      {(result.error || directory.error) && (
        <Alert
          type="error"
          message="读取失败，请检查迁移、服务和日期是否已到 18 点"
        />
      )}
      {!value && !directory.isFetching && (
        <Empty description="尚无报告。请在计划任务配置日历、龙虎榜、席位、六类池和日线，或选择历史日期回放。" />
      )}
      {result.data && (
        <Report
          key={query}
          section={section}
          snapshot={result.data}
          replay={edition === "replay"}
          query={query}
          llm={!!directory.data?.llm}
        />
      )}
      {["selected", "history"].includes(section) && rows.length > 0 && (
        <>
          <Typography.Title level={5}>发布记录与验证</Typography.Title>
          <Grid
            rows={directory.data?.performance ?? []}
            fields={{
              group: "版本与方法",
              ...measures,
              excluded: "排除数",
              brier: "Brier 分数",
            }}
          />
          <Grid
            rows={rows}
            fields={{
              day: "交易日",
              edition: "版本",
              model: "方法",
              n: "入选",
              warnings: "缺口",
            }}
            action={(r) => (
              <Button type="link" onClick={() => setChoice(key(r))}>
                查看
              </Button>
            )}
            expand={(r) =>
              r.settlement ? (
                <Grid rows={r.settlement} fields={settled} />
              ) : (
                "无结算记录"
              )
            }
          />
        </>
      )}
    </Space>
  );
}
