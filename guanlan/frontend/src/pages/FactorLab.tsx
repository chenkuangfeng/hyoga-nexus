import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Flex,
  Input,
  Progress,
  Row,
  Select,
  Space,
  Statistic,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { useMutation, useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { Grid, show } from "../review/shared";

type Item = {
  method?: string;
  training?: string;
  n?: number;
  days?: number;
  id: string;
  name: string;
  category: string;
  group: string;
  state: string;
  used?: boolean;
  bins?: (number | null)[];
  trend?: string;
  coverage?: number;
  importance?: number;
};
type Data = Record<string, unknown>;
export type LabSnapshot = {
  lab?: { size: number; factors: Item[]; pairs: Data[] };
  daily?: {
    day: string;
    events: number;
    rows: number;
    usable: number;
    bars: number;
    incomplete: number;
    conflicts: number;
    orphan: number;
  }[];
  observations?: {
    symbol: string;
    eligible: boolean;
    values: (number | null)[];
  }[];
  branches?: Data[];
  market: string;
  day: string;
};
type Run = {
  id: number;
  created_at: string;
  result: {
    omit: string;
    version: string;
    folds: Data[];
    comparison: Data[];
    reason?: string;
  };
};
const pct = (n: number | null | undefined) =>
  n == null ? "—" : n.toFixed(3) + "%";

/** 五分组以零点为中轴，同一因子内使用统一刻度。 */
function Distribution({ item }: { item: Item }) {
  const bins = item.bins ?? [];
  const scale = Math.max(0.001, ...bins.map((v) => Math.abs(v ?? 0)));
  return (
    <div style={{ maxWidth: 620, paddingBlock: 8 }}>
      <Typography.Text strong>五分组净收益 · 从低到高</Typography.Text>{" "}
      <Tag>{item.trend ?? "分组不足"}</Tag>
      {bins.map((v, i) => (
        <Flex
          key={i}
          align="center"
          gap={12}
          style={{ marginTop: 6, fontVariantNumeric: "tabular-nums" }}
        >
          <span>Q{i + 1}</span>
          <div
            style={{
              flex: 1,
              position: "relative",
              height: 14,
              background: "rgba(128,128,128,.09)",
            }}
          >
            <div
              style={{
                position: "absolute",
                left: "50%",
                height: "100%",
                borderLeft: "1px solid #8995aa",
              }}
            />
            {v != null && (
              <div
                style={{
                  position: "absolute",
                  height: "100%",
                  left: v >= 0 ? "50%" : undefined,
                  right: v < 0 ? "50%" : undefined,
                  width: (Math.abs(v) / scale) * 50 + "%",
                  background: v >= 0 ? "#287abb" : "#bd7426",
                }}
              />
            )}
          </div>
          <span style={{ width: 90, textAlign: "right" }}>{pct(v)}</span>
        </Flex>
      ))}
    </div>
  );
}

/** 在相同的测试日比较单模型、组合和指定消融。服务端只追加实验记录。 */
function Experiments({
  snapshot,
  options,
}: {
  snapshot: LabSnapshot;
  options: { label: string; value: string }[];
}) {
  const [omit, setOmit] = useState("A");
  const [id, setId] = useState<number>();
  const url =
    "dragon/experiments?market=" + snapshot.market + "&day=" + snapshot.day;
  const history = useQuery({
    queryKey: ["dragon", url],
    queryFn: () => request<Run[]>(url),
  });
  const run = useMutation({
    mutationFn: () => request<Run>(url + "&omit=" + omit, "POST"),
    onSuccess: async (data) => {
      setId(data?.id);
      await history.refetch();
    },
  });
  const rows = history.data ?? [];
  const chosen = rows.find((x) => x.id === id) ?? rows[0];
  const result = chosen?.result;
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Alert
        showIcon
        type="info"
        message="按所选市场和日期回看最多 311 个交易日，不改写已发布的预测。"
        description="先在「历史覆盖」检查席位和日线，日历缺失会截断窗口。双模型至少需要 65 个样本日和 300 条已结算记录。最近三折各取 10 个样本日，按实际退出日期隔离。每折各方法按日选前五，Brier 分数覆盖可结算的净买候选，越低越好。移除列数为零表示训练时未使用该因子。"
      />
      <Flex gap={10} align="center" wrap>
        <span>移除</span>
        <Select
          aria-label="消融对象"
          showSearch
          optionFilterProp="label"
          style={{ width: 240 }}
          options={options}
          value={omit}
          onChange={setOmit}
          disabled={run.isPending}
        />
        <Button
          type="primary"
          onClick={() => run.mutate()}
          loading={run.isPending}
        >
          运行滚动训练
        </Button>
        {rows.length > 0 && (
          <Select
            aria-label="实验记录"
            style={{ width: 290 }}
            value={chosen.id}
            options={rows.map((x) => ({
              label:
                "#" +
                x.id +
                " · " +
                x.result.omit +
                " · " +
                new Date(x.created_at).toLocaleString(),
              value: x.id,
            }))}
            onChange={setId}
          />
        )}
      </Flex>
      {(run.isError || history.isError) && (
        <Alert
          type="error"
          message="实验请求失败，请检查数据库迁移及是否已有训练正在执行。"
        />
      )}
      {result && (
        <>
          <Typography.Text strong>
            {result.version} · 移除 {result.omit}
          </Typography.Text>
          {result.reason && <Alert type="warning" message={result.reason} />}
          <Grid
            rows={result.comparison}
            fields={{
              name: "方法",
              n: "可结算数",
              excluded: "未能结算",
              win: "盈利率（%）",
              gain: "均益（%）",
              risk: "大跌率（%）",
              brier: "Brier",
            }}
          />
          <Grid
            rows={result.folds}
            fields={{
              start: "测试起始",
              end: "测试截止",
              exit: "末次退出",
              train: "历史样本",
              test: "测试样本",
              used: "入模数",
              removed: "移除列数",
              reason: "跳过原因",
            }}
          />
        </>
      )}
    </Space>
  );
}

function History({ d }: { d: LabSnapshot }) {
  const [only, setOnly] = useState(false);
  const [keyword, setKeyword] = useState("");
  const rows = d.daily ?? [];
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Flex wrap gap={10} align="center">
        <strong>
          披露覆盖 · {rows.filter((r) => r.events > 0).length} / {rows.length}{" "}
          个交易日
        </strong>
        <Button onClick={() => setOnly(!only)}>
          {only ? "显示全部日期" : "只看待核查日期"}
        </Button>
      </Flex>
      <Typography.Text type="secondary">
        无记录可能是未上榜或未采集。机构金额按披露侧统计，单位元。可用数按单日股票去重。
      </Typography.Text>
      <Grid
        rows={rows.filter(
          (r) =>
            !only ||
            !r.events ||
            r.incomplete ||
            r.conflicts ||
            r.orphan ||
            r.bars < r.usable,
        )}
        fields={{
          day: "交易日",
          events: "上榜记录",
          rows: "席位行",
          usable: "可用股",
          bars: "有行情",
          sell: "净卖股",
          institution: "机构参与股",
          instBuy: "机构买入",
          instSell: "机构卖出",
          incomplete: "缺侧",
          conflicts: "冲突",
          orphan: "孤立行",
          interval: "区间席位",
        }}
      />
      <Input.Search
        placeholder="搜索历史营业部"
        style={{ maxWidth: 300 }}
        allowClear
        onChange={(e) => setKeyword(e.target.value)}
      />
      <Grid
        rows={(d.branches ?? []).filter(
          (r) =>
            String(r.name).includes(keyword) ||
            String(r.code).includes(keyword),
        )}
        fields={{
          name: "营业部",
          code: "代码",
          first: "首次披露",
          last: "末次披露",
          n: "股票日",
          buy: "买入额",
          sell: "卖出额",
          both: "双向次数",
        }}
      />
    </Space>
  );
}

/** 展示报告内已冻结的因子数据；旧版本可按交易日另行回放。 */
export function FactorLab({ snapshot: d }: { snapshot: LabSnapshot }) {
  const [group, setGroup] = useState("");
  const [keyword, setKeyword] = useState(()=>{const id=sessionStorage.getItem("gl.factor");sessionStorage.removeItem("gl.factor");return id??""});
  const [symbol, setSymbol] = useState<string>();
  const [state, setState] = useState("");
  const lab = d.lab;
  if (!lab)
    return (
      <Alert
        type="info"
        message="早期报告没有因子快照，可使用选择日期回放查看新版分析。"
      />
    );
  const groups = Array.from(
    new Map(lab.factors.map((r) => [r.group, r.category])),
    ([value, label]) => ({ value, label: value + " · " + label }),
  );
  const options = [
    ...groups,
    ...lab.factors.map((r) => ({ label: r.id + " · " + r.name, value: r.id })),
  ];
  const rows = d.observations ?? [];
  const sample = rows.find((r) => r.symbol === symbol) ?? rows[0];
  const filtered = lab.factors
    .map((r, i) => ({ ...r, value: sample?.values[i] }))
    .filter(
      (r) =>
        (!group || group === r.group) &&
        (!state || state === r.state) &&
        (r.id + r.name).includes(keyword),
    );
  const alerts = lab.factors.filter((r) =>
    ["衰减", "方向反转"].includes(r.state),
  );
  const cards = [
    ["候选因子", lab.factors.length],
    ["已结算样本", lab.size],
    ["本次入模", lab.factors.filter((r) => r.used).length],
    ["衰减或反转", alerts.length],
  ] as const;
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Row gutter={[12, 12]}>
        {cards.map(([title, value]) => (
          <Col xs={12} md={6} key={title}>
            <Card size="small">
              <Statistic title={title} value={value} />
            </Card>
          </Col>
        ))}
      </Row>
      <Tabs
        items={[
          {
            key: "factors",
            label: "因子库",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Flex wrap gap={8}>
                  <Select
                    aria-label="因子组"
                    value={group}
                    onChange={setGroup}
                    options={[{ label: "全部分组", value: "" }, ...groups]}
                    style={{ width: 160 }}
                  />
                  <Select
                    aria-label="监控状态"
                    value={state}
                    onChange={setState}
                    options={[
                      "",
                      ...new Set(lab.factors.map((x) => x.state)),
                    ].map((value) => ({ label: value || "全部状态", value }))}
                    style={{ width: 145 }}
                  />
                  <Input.Search
                    allowClear
                    value={keyword} placeholder="编号或名称"
                    style={{ width: 185 }}
                    onChange={(e) => setKeyword(e.target.value.toUpperCase())}
                  />
                  <Select
                    aria-label="查看股票因子值"
                    showSearch
                    placeholder="当日无有效样本"
                    style={{ width: 223 }}
                    options={rows.map((x) => ({
                      label:
                        x.symbol + (x.eligible ? " · 净买可选" : " · 仅研究"),
                      value: x.symbol,
                    }))}
                    value={sample?.symbol}
                    onChange={setSymbol}
                  />
                </Flex>
                <Typography.Text type="secondary">
                  展开查看分组。市场情绪按日期计算，其余按每日截面计算。贡献为
                  LightGBM 校准段平均绝对 SHAP 值。
                </Typography.Text>
                <Grid
                  rows={filtered}
                  fields={{
                    id: "编号",
                    name: "因子",
                    value: "当日原值",
                    coverage: "覆盖率%",
                    state: "状态",
                    used: "入模",
                    ic: "IC",
                    rank: "Rank IC",
                    icir: "ICIR",
                    spread: "高低差（%）",
                    importance: "贡献",
                  }}
                  expand={(item) => (
                    <>
                      <div>
                        {item.category} · {item.method} · {show(item.n)} 条 ·{" "}
                        {show(item.days)} 个有效日 · 训练期状态{" "}
                        {item.training ?? "未训练"} · 平均绝对贡献{" "}
                        {item.importance?.toFixed(6) ?? "—"}
                      </div>
                      <Progress
                        percent={Math.round((item.coverage ?? 0) * 100)}
                        style={{ maxWidth: 320 }}
                      />
                      <Distribution item={item} />
                    </>
                  )}
                />
              </Space>
            ),
          },
          {
            key: "monitor",
            label: "失效监控",
            children: (
              <>
                <p>
                  最近 20 个有效日与此前比较，至少需要 40
                  个有效日。此处包含全部已结算数据，实际入模筛选只使用训练段。
                </p>
                <Grid
                  rows={[
                    ...alerts,
                    ...lab.factors.filter((x) => !alerts.includes(x)),
                  ]}
                  fields={{
                    id: "编号",
                    name: "因子",
                    state: "状态",
                    prior: "此前 Rank IC",
                    recent: "近期 Rank IC",
                    coverage: "覆盖率%",
                    used: "入模",
                  }}
                />
              </>
            ),
          },
          {
            key: "corr",
            label: "因子相关性",
            children: (
              <>
                <p>至少 20 个配对样本，展示绝对相关系数达到 0.8 的组合。</p>
                <Grid
                  rows={lab.pairs}
                  fields={{
                    left: "因子一",
                    right: "因子二",
                    corr: "Pearson 相关",
                  }}
                />
              </>
            ),
          },
          {
            key: "train",
            label: "训练与消融",
            children: <Experiments snapshot={d} options={options} />,
          },
          { key: "history", label: "历史覆盖", children: <History d={d} /> },
        ]}
      />
    </Space>
  );
}
